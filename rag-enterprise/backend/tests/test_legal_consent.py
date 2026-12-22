from unittest.mock import patch

from database import User
import main


def test_register_requires_terms_and_privacy_acceptance(client, test_user_data):
    payload = {**test_user_data, "accept_terms": False, "accept_privacy": False}

    response = client.post("/register", json=payload)

    assert response.status_code == 400
    assert "Terms of Service" in response.json().get("detail", "")


def test_register_persists_legal_acceptance_timestamps_and_versions(client, test_user_data, db):
    response = client.post("/register", json=test_user_data)

    assert response.status_code == 200

    user = db.query(User).filter(User.email == test_user_data["email"]).first()
    assert user is not None
    assert user.terms_accepted_at is not None
    assert user.privacy_accepted_at is not None
    assert user.terms_version == main.LEGAL_TERMS_VERSION
    assert user.privacy_version == main.LEGAL_PRIVACY_VERSION


def test_google_signin_for_new_user_without_terms_returns_consent_challenge(client, db):
    google_info = {
        "email": "google-new@example.com",
        "name": "Google User",
        "sub": "google-sub-123",
        "picture": "https://example.com/pic.jpg",
    }

    with patch("main.verify_google_token", return_value=google_info):
        response = client.post(
            "/auth/google",
            json={
                "token": "fake-token",
                "accept_terms": False,
                "accept_privacy": False,
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["needs_consent"] is True
    assert data["status"] == "consent_required"
    assert data["consent_token"]
    assert data["user"]["email"] == "google-new@example.com"
    assert db.query(User).filter(User.email == "google-new@example.com").first() is None


def test_google_consent_completion_requires_legal_acceptance(client, db):
    google_info = {
        "email": "google-pending@example.com",
        "name": "Google Pending",
        "sub": "google-sub-pending",
        "picture": None,
    }

    with patch("main.verify_google_token", return_value=google_info):
        step1 = client.post(
            "/auth/google",
            json={
                "token": "fake-token",
                "accept_terms": False,
                "accept_privacy": False,
            },
        )

    consent_token = step1.json()["consent_token"]
    step2 = client.post(
        "/auth/google",
        json={
            "consent_token": consent_token,
            "accept_terms": False,
            "accept_privacy": False,
        },
    )

    assert step2.status_code == 400
    assert "Terms of Service" in step2.json().get("detail", "")
    assert db.query(User).filter(User.email == "google-pending@example.com").first() is None


def test_google_consent_completion_creates_user_and_persists_legal_acceptance(client, db):
    google_info = {
        "email": "google-flow@example.com",
        "name": "Google Flow User",
        "sub": "google-sub-flow",
        "picture": "https://example.com/flow.jpg",
    }

    with patch("main.verify_google_token", return_value=google_info):
        step1 = client.post(
            "/auth/google",
            json={
                "token": "fake-token",
                "accept_terms": False,
                "accept_privacy": False,
            },
        )

    consent_token = step1.json()["consent_token"]
    step2 = client.post(
        "/auth/google",
        json={
            "consent_token": consent_token,
            "accept_terms": True,
            "accept_privacy": True,
        },
    )

    assert step2.status_code == 200
    data = step2.json()
    assert data["token"]
    assert data["user"]["email"] == "google-flow@example.com"

    user = db.query(User).filter(User.email == "google-flow@example.com").first()
    assert user is not None
    assert user.email_verified is True
    assert user.google_id == "google-sub-flow"
    assert user.terms_accepted_at is not None
    assert user.privacy_accepted_at is not None
    assert user.terms_version == main.LEGAL_TERMS_VERSION
    assert user.privacy_version == main.LEGAL_PRIVACY_VERSION

    me_response = client.get("/me", headers={"Authorization": f"Bearer {data['token']}"})
    assert me_response.status_code == 200


def test_google_consent_token_cannot_be_used_as_bearer_token(client):
    google_info = {
        "email": "google-scope@example.com",
        "name": "Google Scope",
        "sub": "google-sub-scope",
        "picture": None,
    }

    with patch("main.verify_google_token", return_value=google_info):
        step1 = client.post(
            "/auth/google",
            json={
                "token": "fake-token",
                "accept_terms": False,
                "accept_privacy": False,
            },
        )

    consent_token = step1.json()["consent_token"]
    me_response = client.get("/me", headers={"Authorization": f"Bearer {consent_token}"})
    assert me_response.status_code == 401


def test_google_signin_for_existing_user_succeeds_without_consent_prompt(client, db):
    existing = User(
        id="existing-google-user-id",
        email="existing-google@example.com",
        name="Existing User",
        google_id="google-sub-existing",
        email_verified=True,
    )
    db.add(existing)
    db.commit()

    google_info = {
        "email": "existing-google@example.com",
        "name": "Existing User",
        "sub": "google-sub-existing",
        "picture": None,
    }

    with patch("main.verify_google_token", return_value=google_info):
        response = client.post(
            "/auth/google",
            json={
                "token": "fake-token",
                "accept_terms": False,
                "accept_privacy": False,
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data.get("needs_consent") is None
    assert data["token"]


def test_google_signup_persists_legal_acceptance_when_provided(client, db):
    google_info = {
        "email": "google-consent@example.com",
        "name": "Google Consent User",
        "sub": "google-sub-456",
        "picture": None,
    }

    with patch("main.verify_google_token", return_value=google_info):
        response = client.post(
            "/auth/google",
            json={
                "token": "fake-token",
                "accept_terms": True,
                "accept_privacy": True,
            },
        )

    assert response.status_code == 200

    user = db.query(User).filter(User.email == "google-consent@example.com").first()
    assert user is not None
    assert user.terms_accepted_at is not None
    assert user.privacy_accepted_at is not None
    assert user.terms_version == main.LEGAL_TERMS_VERSION
    assert user.privacy_version == main.LEGAL_PRIVACY_VERSION
