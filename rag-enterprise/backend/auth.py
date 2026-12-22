from jose import JWTError, jwt         # JWT = JSON Web Token (a signed proof of identity)
from passlib.context import CryptContext  # handles password hashing
from datetime import datetime, timedelta
from fastapi import HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from sqlalchemy.orm import Session
from database import get_db, User
import os, uuid
import re
import hashlib
import secrets
from passlib.exc import UnknownHashError

# ── PASSWORD HASHING ───────────────────────────────────────
# Argon2 is a modern password hashing algorithm.
# Keep bcrypt as fallback so existing hashes remain valid.
pwd_context = CryptContext(schemes=["argon2", "bcrypt"], deprecated="auto")

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def verify_password(plain: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    try:
        return pwd_context.verify(plain, hashed)
    except (UnknownHashError, ValueError, TypeError):
        return False

def validate_password_strength(password: str) -> None:
    if len(password) < 8:
        raise HTTPException(
            status_code=400,
            detail="Password must be at least 8 characters long."
        )
    if not re.search(r"[A-Za-z]", password):
        raise HTTPException(
            status_code=400,
            detail="Password must include at least one letter."
        )
    if not re.search(r"\d", password):
        raise HTTPException(
            status_code=400,
            detail="Password must include at least one number."
        )
    if not re.search(r"[^A-Za-z0-9]", password):
        raise HTTPException(
            status_code=400,
            detail="Password must include at least one special character."
        )

# ── JWT TOKENS ─────────────────────────────────────────────
# JWT = three base64 parts separated by dots
# Header.Payload.Signature
# Payload contains user info, Signature proves nobody tampered with it
JWT_SECRET = (os.getenv("JWT_SECRET") or "").strip()
if not JWT_SECRET or JWT_SECRET == "change-this-in-production":
    raise RuntimeError("JWT_SECRET environment variable must be set to a strong non-default secret")
JWT_ALGORITHM = "HS256"       # HMAC SHA-256 — the signing algorithm
JWT_EXPIRY    = 60 * 24 * 7  # 7 days in minutes
GOOGLE_CONSENT_TOKEN_PURPOSE = "google_legal_consent"
GOOGLE_CONSENT_EXPIRY_MINUTES = 10


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_verification_value(value: str) -> str:
    return hashlib.sha256(f"verify:{value}:{JWT_SECRET}".encode("utf-8")).hexdigest()


def generate_otp_code() -> str:
    return f"{secrets.randbelow(1000000):06d}"


def generate_magic_token() -> str:
    return secrets.token_urlsafe(32)

def create_token(user_id: str, email: str, token_version: int = 0) -> str:
    payload = {
        "sub": user_id,        # "sub" = subject = who this token is for
        "email": email,
        "tv": token_version,
        "exp": datetime.utcnow() + timedelta(minutes=JWT_EXPIRY)  # expiry time
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_google_consent_token(google_info: dict) -> str:
    """Issue a short-lived token holding verified Google profile claims until legal consent is accepted."""
    payload = {
        "purpose": GOOGLE_CONSENT_TOKEN_PURPOSE,
        "sub": google_info.get("sub"),
        "email": normalize_email(google_info["email"]),
        "name": google_info.get("name"),
        "picture": google_info.get("picture"),
        "exp": datetime.utcnow() + timedelta(minutes=GOOGLE_CONSENT_EXPIRY_MINUTES),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_google_consent_token(consent_token: str) -> dict:
    """Verify and unpack a pending Google legal-consent token."""
    try:
        payload = jwt.decode(consent_token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "CONSENT_TOKEN_EXPIRED",
                "message": "Your Google sign-in session expired. Please continue with Google again.",
            },
        )

    if payload.get("purpose") != GOOGLE_CONSENT_TOKEN_PURPOSE or not payload.get("email"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "CONSENT_TOKEN_INVALID",
                "message": "Invalid Google consent session. Please continue with Google again.",
            },
        )

    return {
        "sub": payload.get("sub"),
        "email": normalize_email(payload["email"]),
        "name": payload.get("name"),
        "picture": payload.get("picture"),
    }


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token"
        )

# ── AUTH DEPENDENCY ────────────────────────────────────────
# This is what protects your endpoints
# Add `current_user = Depends(get_current_user)` to any route
# FastAPI will automatically reject requests without a valid token
bearer = HTTPBearer()

def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
    db: Session = Depends(get_db)
) -> User:
    token   = credentials.credentials     # extract token from "Bearer <token>"
    payload = decode_token(token)
    if payload.get("purpose"):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user    = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    if (user.token_version or 0) != (payload.get("tv") or 0):
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    if user.plan != "free" and user.plan_expires_at and user.plan_expires_at < datetime.utcnow():
        user.plan = "free"
        user.billing_cycle = None
        user.plan_started_at = None
        user.plan_expires_at = None
        user.plan_cycle_days = None
        db.commit()
    return user

# ── GOOGLE OAUTH VERIFICATION ──────────────────────────────
def verify_google_token(id_token_str: str) -> dict:
    # Google gives the frontend a token after user signs in
    # We verify it's actually from Google (not forged)
    client_id = (os.getenv("GOOGLE_CLIENT_ID") or "").strip()
    if not client_id:
        raise HTTPException(status_code=500, detail="Google authentication is not configured")
    try:
        info = id_token.verify_oauth2_token(
            id_token_str,
            google_requests.Request(),
            client_id,
        )
        if not info.get("email") or info.get("email_verified") is not True:
            raise HTTPException(status_code=401, detail="Google email is not verified")
        return info  # contains: email, name, picture, sub (google user id)
    except HTTPException:
        raise
    except Exception as e:
        print(f"GOOGLE TOKEN VERIFY FAILED: {e}")
        raise HTTPException(status_code=401, detail="Invalid Google token")

# ── USER HELPERS ───────────────────────────────────────────
def get_or_create_google_user(db: Session, google_info: dict) -> tuple[User, bool]:
    from database import ProfileImageSource
    
    # Check if user already exists
    email = normalize_email(google_info["email"])
    google_sub = google_info.get("sub")
    user = db.query(User).filter(User.email == email).first()
    if user:
        if not user.is_active:
            raise HTTPException(status_code=403, detail="Account is disabled")
        if user.google_id and google_sub and user.google_id != google_sub:
            raise HTTPException(status_code=401, detail="Google account mismatch")
        if not user.google_id and google_sub:
            user.google_id = google_sub

        # Clear any unverified password/challenge created prior to Google verification
        # to prevent account pre-hijacking via /register.
        if not user.email_verified:
            user.hashed_password = None
            user.email_verification_code_hash = None
            user.email_verification_token_hash = None
            user.email_verification_expires_at = None
            user.email_verification_attempts = 0

        # Update Google picture if user doesn't have a custom uploaded one
        if user.profile_image_source != ProfileImageSource.UPLOAD.value:
            google_picture = google_info.get("picture")
            if google_picture:
                user.picture = google_picture
                user.profile_image_source = ProfileImageSource.GOOGLE.value
        # Google users are always verified (Google verified their email)
        user.email_verified = True
        user.last_login = datetime.utcnow()
        db.commit()
        return user, False
    # Create new user from Google data
    google_picture = google_info.get("picture")
    user = User(
        id                   = str(uuid.uuid4()),
        email                = email,
        name                 = google_info.get("name"),
        picture              = google_picture,
        google_id            = google_info.get("sub"),
        profile_image_source = ProfileImageSource.GOOGLE.value if google_picture else ProfileImageSource.INITIAL.value,
        email_verified       = True,  # Google users are pre-verified
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, True
