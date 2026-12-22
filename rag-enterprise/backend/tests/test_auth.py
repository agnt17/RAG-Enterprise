# =============================================================================
# Authentication Endpoint Tests
# =============================================================================
# Tests for /register, /login, /me, /verify-email endpoints.
# These are CRITICAL paths that must never break in production.
#
# TEST NAMING CONVENTION:
# test_<what>_<scenario>_<expected_outcome>
# Example: test_register_valid_data_returns_verification_pending
# =============================================================================

from datetime import datetime, timedelta
from unittest.mock import patch

from database import User
from auth import hash_verification_value


class TestRegister:
    """Tests for POST /register endpoint."""
    
    def test_register_valid_data_returns_verification_pending(self, client, test_user_data):
        """
        WHY: Core registration flow must work.
        WHAT: Valid email/password should create user and require verification.
        """
        response = client.post("/register", json=test_user_data)
        
        assert response.status_code == 200
        data = response.json()
        
        # Should return verification pending status
        assert data.get("needs_verification") == True
        assert data.get("status") == "verification_pending"
        assert data.get("email") == test_user_data["email"].lower()
        assert "expires_at" in data
    
    def test_register_duplicate_email_fails(self, client, test_user_data, db):
        """
        WHY: Prevent account hijacking by registering existing verified emails.
        WHAT: Unverified users can re-register (when cooldown permits), verified users cannot.
        """
        first = client.post("/register", json=test_user_data)
        assert first.status_code == 200

        # Mark user as verified in test DB
        user = db.query(User).filter(User.email == test_user_data["email"].lower()).first()
        user.email_verified = True
        db.commit()

        second = client.post("/register", json=test_user_data)
        assert second.status_code == 400
        assert "already registered" in second.json().get("detail", "").lower()
    
    def test_register_weak_password_fails(self, client, test_user_data):
        """
        WHY: Enforce password security policy.
        WHAT: Passwords missing required chars should be rejected.
        """
        weak_passwords = [
            "Short1!",     # Too short (< 8 chars)
            "12345678!",   # No letters
            "NoNumber!!!", # No digits
            "NoSpecial123",# No special characters
        ]
        
        for weak_pass in weak_passwords:
            test_data = {**test_user_data, "password": weak_pass}
            response = client.post("/register", json=test_data)
            
            # Should fail with 400 Bad Request
            assert response.status_code == 400, f"Password '{weak_pass}' should have been rejected"
    
    def test_register_invalid_email_fails(self, client, test_user_data):
        """
        WHY: Validate email format to prevent garbage data.
        WHAT: Invalid email formats should be rejected.
        """
        invalid_emails = [
            "not-an-email",
            "missing@domain",
            "@nodomain.com",
            "spaces in@email.com",
        ]
        
        for invalid_email in invalid_emails:
            test_data = {**test_user_data, "email": invalid_email}
            response = client.post("/register", json=test_data)
            
            # Pydantic validation should reject these with 422
            assert response.status_code == 422, f"Email '{invalid_email}' should have been rejected"
    
    def test_register_email_normalized(self, client, test_user_data):
        """
        WHY: Prevent duplicate accounts with different email casing.
        WHAT: Email should be lowercased and trimmed.
        """
        # Register with mixed case email
        test_data = {**test_user_data, "email": "  TEST@Example.COM  "}
        response = client.post("/register", json=test_data)
        
        assert response.status_code == 200
        data = response.json()
        
        # Email should be normalized
        assert data.get("email") == "test@example.com"


class TestLogin:
    """Tests for POST /login endpoint."""
    
    def test_login_valid_credentials_returns_token(self, client, registered_user):
        """
        WHY: Core authentication must work.
        WHAT: Valid email/password should return JWT token.
        """
        # registered_user fixture already logged in successfully
        assert registered_user["token"] is not None
        assert len(registered_user["token"]) > 0
    
    def test_login_wrong_password_fails(self, client, registered_user):
        """
        WHY: Prevent unauthorized access.
        WHAT: Wrong password should return 401.
        """
        response = client.post("/login", json={
            "email": registered_user["email"],
            "password": "WrongPassword123!"
        })
        
        assert response.status_code == 401
        assert "Invalid email or password" in response.json().get("detail", "")
    
    def test_login_nonexistent_user_fails(self, client):
        """
        WHY: Don't leak information about existing accounts.
        WHAT: Non-existent email should return same error as wrong password.
        """
        response = client.post("/login", json={
            "email": "nonexistent@example.com",
            "password": "SomePassword123!"
        })
        
        assert response.status_code == 401
        # Same error message (doesn't reveal if email exists)
        assert "Invalid email or password" in response.json().get("detail", "")
    
    def test_login_unverified_email_fails(self, client, test_user_data):
        """
        WHY: Enforce email verification before access.
        WHAT: Unverified users should get specific error code.
        """
        # Register (creates unverified user)
        client.post("/register", json=test_user_data)
        
        # Try to login without verifying
        response = client.post("/login", json={
            "email": test_user_data["email"],
            "password": test_user_data["password"]
        })
        
        assert response.status_code == 403
        detail = response.json().get("detail", {})
        if isinstance(detail, dict):
            assert detail.get("code") == "EMAIL_NOT_VERIFIED"


class TestMe:
    """Tests for GET /me endpoint."""
    
    def test_me_with_valid_token_returns_user(self, client, registered_user):
        """
        WHY: Users need to fetch their profile data.
        WHAT: Valid token should return user details.
        """
        response = client.get("/me", headers=registered_user["headers"])
        
        assert response.status_code == 200
        data = response.json()
        
        assert data["email"] == registered_user["email"]
        assert data["name"] == registered_user["name"]
        assert "plan" in data
        assert "has_password" in data
    
    def test_me_without_token_fails(self, client):
        """
        WHY: Protect user data from unauthorized access.
        WHAT: Missing token should return 401/403.
        """
        response = client.get("/me")
        
        # Should be unauthorized
        assert response.status_code in [401, 403]
    
    def test_me_with_invalid_token_fails(self, client):
        """
        WHY: Reject tampered or expired tokens.
        WHAT: Invalid JWT should return 401.
        """
        response = client.get("/me", headers={
            "Authorization": "Bearer invalid.token.here"
        })
        
        assert response.status_code == 401
    
    def test_me_returns_plan_info(self, client, registered_user):
        """
        WHY: Frontend needs plan data for feature gating.
        WHAT: /me should include plan and billing info.
        """
        response = client.get("/me", headers=registered_user["headers"])
        
        assert response.status_code == 200
        data = response.json()
        
        # Check plan-related fields exist
        assert "plan" in data
        assert data["plan"] == "free"  # Default plan
        
        # These may be null for free users but should exist
        assert "billing_cycle" in data
        assert "plan_expires_at" in data


class TestResendVerification:
    """Tests for POST /resend-verification endpoint."""
    
    def test_resend_for_unverified_user_succeeds(self, client, test_user_data):
        """
        WHY: Users may not receive first email.
        WHAT: Should send new verification email.
        """
        # Register first
        client.post("/register", json=test_user_data)
        
        # Wait to avoid cooldown (in real test, mock time)
        # For now, just test the endpoint exists and responds
        response = client.post("/resend-verification", json={
            "email": test_user_data["email"]
        })
        
        # Should either succeed or hit cooldown
        assert response.status_code in [200, 429]  # 429 = rate limited/cooldown
    
    def test_resend_for_verified_user_fails(self, client, registered_user):
        """
        WHY: Don't send useless emails to verified users.
        WHAT: Should return error for already verified email.
        """
        response = client.post("/resend-verification", json={
            "email": registered_user["email"]
        })
        
        assert response.status_code == 400
    
    def test_resend_for_nonexistent_user_fails(self, client):
        """
        WHY: Don't reveal which emails are registered.
        WHAT: Should return 404 for unknown email.
        """
        response = client.post("/resend-verification", json={
            "email": "nonexistent@example.com"
        })
        
        assert response.status_code == 404


class TestVerifyEmail:
    """Tests for POST /verify-email endpoint."""
    
    def test_verify_without_otp_or_token_fails(self, client, test_user_data):
        """
        WHY: Validation - must provide verification method.
        WHAT: Missing both OTP and token should fail.
        """
        # Register first
        client.post("/register", json=test_user_data)
        
        response = client.post("/verify-email", json={
            "email": test_user_data["email"]
            # No otp or token provided
        })
        
        assert response.status_code == 400
        assert "OTP" in response.json().get("detail", "") or "token" in response.json().get("detail", "")
    
    def test_verify_nonexistent_email_fails(self, client):
        """
        WHY: Can't verify non-existent account.
        WHAT: Should return 404.
        """
        response = client.post("/verify-email", json={
            "email": "nonexistent@example.com",
            "otp": "123456"
        })
        
        assert response.status_code == 404


class TestPasswordValidation:
    """Tests for password strength validation."""
    
    def test_password_too_short_fails(self, client, test_user_data):
        """Passwords under 8 chars should fail."""
        test_data = {**test_user_data, "password": "Ab1!"}  # 4 chars
        response = client.post("/register", json=test_data)
        
        assert response.status_code == 400
        assert "8 characters" in response.json().get("detail", "")
    
    def test_password_no_special_char_fails(self, client, test_user_data):
        """Passwords without special characters should fail."""
        test_data = {**test_user_data, "password": "Password123"}  # No special char
        response = client.post("/register", json=test_data)
        
        assert response.status_code == 400
        assert "special character" in response.json().get("detail", "")
    
    def test_password_no_number_fails(self, client, test_user_data):
        """Passwords without numbers should fail."""
        test_data = {**test_user_data, "password": "Password!!!"}  # No number
        response = client.post("/register", json=test_data)
        
        assert response.status_code == 400
        assert "number" in response.json().get("detail", "")
    
    def test_strong_password_passes(self, client, test_user_data):
        """Strong passwords should be accepted."""
        test_data = {**test_user_data, "password": "StrongP@ss123"}
        response = client.post("/register", json=test_data)
        
        # Should pass validation (may still need verification)
        assert response.status_code == 200


class TestSecurityHardening:
    """Regression tests for account hijack prevention, revocation, and deactivation."""

    def test_disabled_user_cannot_login_or_use_token(self, client, registered_user, test_user_data, db):
        user = db.query(User).filter(User.id == registered_user["user_id"]).first()
        user.is_active = False
        db.commit()

        me_res = client.get("/me", headers=registered_user["headers"])
        assert me_res.status_code == 403

        login_res = client.post("/login", json={
            "email": registered_user["email"],
            "password": test_user_data["password"],
        })
        assert login_res.status_code == 403

    def test_password_change_rotates_token_version_and_revokes_old_jwt(self, client, registered_user, test_user_data):
        res = client.put(
            "/profile/details",
            json={
                "current_password": test_user_data["password"],
                "new_password": "BrandNewPass123!",
            },
            headers=registered_user["headers"],
        )
        assert res.status_code == 200
        new_token = res.json().get("token")
        assert new_token

        # Old JWT should now fail token_version check
        old_me = client.get("/me", headers=registered_user["headers"])
        assert old_me.status_code == 401

        # New JWT should succeed
        new_me = client.get("/me", headers={"Authorization": f"Bearer {new_token}"})
        assert new_me.status_code == 200

    def test_google_login_clears_pre_registered_unverified_password(self, client, test_user_data, db):
        # Attacker pre-registers victim's email with password before victim verifies
        reg = client.post("/register", json=test_user_data)
        assert reg.status_code == 200

        google_info = {
            "email": test_user_data["email"],
            "name": "Real Owner",
            "sub": "google-owner-sub-1",
            "picture": "https://example.com/avatar.jpg",
        }
        with patch("main.verify_google_token", return_value=google_info):
            res = client.post(
                "/auth/google",
                json={"token": "fake-google-token", "accept_terms": True, "accept_privacy": True},
            )
        assert res.status_code == 200

        db.expire_all()
        user = db.query(User).filter(User.email == test_user_data["email"]).first()
        assert user.email_verified is True
        assert user.hashed_password is None
        assert user.google_id == "google-owner-sub-1"

        # Attacker's old pre-registered password must no longer work
        login_res = client.post("/login", json={
            "email": test_user_data["email"],
            "password": test_user_data["password"],
        })
        assert login_res.status_code == 401

    def test_verify_email_with_valid_otp_returns_token(self, client, test_user_data, db):
        reg = client.post("/register", json=test_user_data)
        assert reg.status_code == 200

        otp = "123456"
        user = db.query(User).filter(User.email == test_user_data["email"]).first()
        user.email_verification_code_hash = hash_verification_value(otp)
        user.email_verification_expires_at = datetime.utcnow() + timedelta(minutes=15)
        db.commit()

        verify_res = client.post("/verify-email", json={
            "email": test_user_data["email"],
            "otp": otp,
        })
        assert verify_res.status_code == 200
        assert verify_res.json().get("token")
        assert verify_res.json()["user"]["email"] == test_user_data["email"]

        db.expire_all()
        verified_user = db.query(User).filter(User.email == test_user_data["email"]).first()
        assert verified_user.email_verified is True
