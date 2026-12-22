from fastapi import FastAPI, UploadFile, File, Depends, HTTPException, Request, BackgroundTasks
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session
from database import get_db, create_tables, ensure_user_columns, User, Document, DocumentChunk, Conversation, ProfileImageSource, Coupon, CouponUsage, Payment, UsageLog, EmailLog, SessionLocal
from auth import (hash_password, verify_password, create_token,
                  create_google_consent_token, decode_google_consent_token,
                  validate_password_strength,
                  get_current_user, verify_google_token,
                  get_or_create_google_user, normalize_email,
                  generate_otp_code, generate_magic_token,
                  hash_verification_value)
from email_service import send_verification_email, send_welcome_email, send_payment_receipt_email
from supabase_storage import (
    is_supabase_configured, ensure_buckets_exist,
    upload_profile_image, delete_profile_image,
    upload_document, get_document_url, download_document, delete_document as delete_stored_document,
    sanitize_filename
)
from slowapi import Limiter, _rate_limit_exceeded_handler
from sqlalchemy import text
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
import hmac, io, os, uuid, json, tempfile, urllib.parse
from datetime import datetime, timedelta
from PIL import Image, UnidentifiedImageError

# ── App setup ──────────────────────────────────────────────
limiter = Limiter(key_func=get_remote_address)
app     = FastAPI()
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ── Email Verification Constants ───────────────────────────
VERIFICATION_EXPIRY_MINUTES = 15
VERIFICATION_MAX_ATTEMPTS = 5
VERIFICATION_RESEND_COOLDOWN_SECONDS = 60
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
LEGAL_TERMS_VERSION = os.getenv("LEGAL_TERMS_VERSION", "2026-04-18")
LEGAL_PRIVACY_VERSION = os.getenv("LEGAL_PRIVACY_VERSION", "2026-04-18")
print("Startup: running create_tables()...", flush=True)
create_tables()
print("Startup: running ensure_user_columns()...", flush=True)
ensure_user_columns()  # Ensure new columns exist
print("Startup: running ensure_buckets_exist()...", flush=True)
ensure_buckets_exist()  # Ensure Supabase storage buckets exist
print("Startup: initialization complete.", flush=True)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "https://rag-enterprise.vercel.app",
        "https://docmind-rag.in",
        "https://www.docmind-rag.in",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Request Models ─────────────────────────────────────────
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    name: str | None = None
    accept_terms: bool = False
    accept_privacy: bool = False

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class GoogleAuthRequest(BaseModel):
    token: str | None = None
    consent_token: str | None = None
    accept_terms: bool = False
    accept_privacy: bool = False


class VerifyEmailRequest(BaseModel):
    email: EmailStr
    otp: str | None = None
    token: str | None = None


class ResendVerificationRequest(BaseModel):
    email: EmailStr

class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)

class ProfileUpdateRequest(BaseModel):
    name: str | None = None
    current_password: str | None = None
    new_password: str | None = None
    profession: str | None = None  # "law_firm", "ca_firm", "other"


class AdminCleanupRequest(BaseModel):
    mode: str = "test"  # "test", "filter", or "all"
    email_filter: str | None = None
    confirm: bool = False
    delete_upload_files: bool = True
    skip_pinecone: bool = False

class CreateOrderRequest(BaseModel):
    plan: str  # "basic" or "pro"
    billing_cycle: str = "monthly"  # "monthly" or "yearly"
    coupon_code: str | None = None  # Optional coupon code

class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str
    plan: str
    billing_cycle: str = "monthly"
    coupon_code: str | None = None

class ValidateCouponRequest(BaseModel):
    code: str
    plan: str
    billing_cycle: str

class CancelSubscriptionRequest(BaseModel):
    reason: str | None = None

# ── Plan Expiration Helper ─────────────────────────────────
def check_and_expire_plan(user: User, db: Session) -> bool:
    """Check if user's plan has expired and downgrade to free if so.
    Returns True if plan was expired."""
    if user.plan == "free":
        return False
    
    if user.plan_expires_at and user.plan_expires_at < datetime.utcnow():
        user.plan = "free"
        user.billing_cycle = None
        user.plan_started_at = None
        user.plan_expires_at = None
        user.plan_cycle_days = None
        db.commit()
        return True
    
    return False

# ── Email Verification Helpers ─────────────────────────────
def _issue_verification_challenge(user: User, db: Session) -> tuple[str, datetime]:
    """Generate and store verification codes, send email, return (email, expires_at)."""
    otp_code = generate_otp_code()
    magic_token = generate_magic_token()
    expires_at = datetime.utcnow() + timedelta(minutes=VERIFICATION_EXPIRY_MINUTES)
    
    # Store hashed values in database
    user.email_verification_code_hash = hash_verification_value(otp_code)
    user.email_verification_token_hash = hash_verification_value(magic_token)
    user.email_verification_expires_at = expires_at
    user.email_verification_sent_at = datetime.utcnow()
    user.email_verification_attempts = 0
    db.commit()
    
    # Build magic link with URL-encoded query parameters
    query_params = urllib.parse.urlencode({"email": user.email, "verify_token": magic_token})
    magic_link = f"{FRONTEND_URL}/?{query_params}"
    
    # Send email (provider errors propagate for verification flows)
    send_verification_email(
        email=user.email,
        name=user.name,
        otp_code=otp_code,
        magic_link=magic_link,
        expires_minutes=VERIFICATION_EXPIRY_MINUTES,
        user_id=user.id,
        db=db,
    )
    
    return user.email, expires_at

def _verification_pending_payload(email: str, expires_at: datetime) -> dict:
    """Return standard response for 'verification pending' state."""
    return {
        "needs_verification": True,
        "status": "verification_pending",
        "message": "Please verify your email to continue.",
        "email": email,
        "expires_at": expires_at.isoformat(),
        "expires_in_minutes": VERIFICATION_EXPIRY_MINUTES,
        "resend_after_seconds": VERIFICATION_RESEND_COOLDOWN_SECONDS
    }


def _require_legal_acceptance(accept_terms: bool, accept_privacy: bool) -> None:
    if accept_terms and accept_privacy:
        return
    raise HTTPException(
        status_code=400,
        detail="You must accept the Terms of Service and Privacy Policy to create an account."
    )


def _stamp_legal_acceptance(user: User, accepted_at: datetime | None = None) -> None:
    accepted_at = accepted_at or datetime.utcnow()
    user.terms_accepted_at = accepted_at
    user.privacy_accepted_at = accepted_at
    user.terms_version = LEGAL_TERMS_VERSION
    user.privacy_version = LEGAL_PRIVACY_VERSION


# ── Auth Endpoints ─────────────────────────────────────────
@app.post("/register")
@limiter.limit("5/minute")
def register(request: Request, req: RegisterRequest, db: Session = Depends(get_db)):
    email = normalize_email(req.email)
    validate_password_strength(req.password)
    _require_legal_acceptance(req.accept_terms, req.accept_privacy)

    existing_user = db.query(User).filter(User.email == email).first()
    if existing_user:
        if not existing_user.is_active:
            raise HTTPException(status_code=403, detail="Account is disabled")
        # If user exists but not verified, allow re-registration (update password, resend verification)
        if not existing_user.email_verified:
            sent_at = existing_user.email_verification_sent_at
            if sent_at:
                elapsed = (datetime.utcnow() - sent_at).total_seconds()
                if elapsed < VERIFICATION_RESEND_COOLDOWN_SECONDS:
                    retry_after = int(VERIFICATION_RESEND_COOLDOWN_SECONDS - elapsed)
                    raise HTTPException(
                        status_code=429,
                        detail={
                            "message": "Please wait before requesting another verification email.",
                            "retry_after_seconds": retry_after,
                        },
                    )
            existing_user.hashed_password = hash_password(req.password)
            if req.name:
                existing_user.name = req.name
            _stamp_legal_acceptance(existing_user)
            try:
                issued_email, expires_at = _issue_verification_challenge(existing_user, db)
            except RuntimeError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            return _verification_pending_payload(issued_email, expires_at)
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        id              = str(uuid.uuid4()),
        email           = email,
        name            = req.name,
        hashed_password = hash_password(req.password),
        email_verified  = False,
    )
    _stamp_legal_acceptance(user)
    db.add(user)
    db.commit()
    db.refresh(user)

    try:
        issued_email, expires_at = _issue_verification_challenge(user, db)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return _verification_pending_payload(issued_email, expires_at)

@app.post("/login")
@limiter.limit("10/minute")
def login(request: Request, req: LoginRequest, db: Session = Depends(get_db)):
    email = normalize_email(req.email)
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(req.password, user.hashed_password or ""):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    if not user.email_verified:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "EMAIL_NOT_VERIFIED",
                "message": "Email is not verified. Complete verification first.",
                "email": user.email,
            }
        )
    
    # Check and expire plan if needed
    check_and_expire_plan(user, db)
    
    user.last_login = datetime.utcnow()
    db.commit()
    token = create_token(user.id, user.email, user.token_version or 0)
    return {"token": token, "user": {"email": user.email, "name": user.name, "picture": user.picture}}


@app.post("/verify-email")
@limiter.limit("10/15minute")
def verify_email(request: Request, req: VerifyEmailRequest, db: Session = Depends(get_db)):
    email = normalize_email(req.email)
    if not req.otp and not req.token:
        raise HTTPException(status_code=400, detail="Provide either OTP or magic link token.")

    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=404, detail="Account not found")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    if user.email_verified:
        raise HTTPException(status_code=400, detail="Email is already verified")

    # Check expiry
    if not user.email_verification_expires_at or user.email_verification_expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Verification has expired. Request a new code.")
    
    # Check max attempts
    if (user.email_verification_attempts or 0) >= VERIFICATION_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Request a new verification email.")

    # Validate OTP or magic token
    otp_valid = False
    token_valid = False
    if req.otp and user.email_verification_code_hash:
        otp_valid = hmac.compare_digest(
            hash_verification_value(req.otp.strip()),
            user.email_verification_code_hash,
        )
    if req.token and user.email_verification_token_hash:
        token_valid = hmac.compare_digest(
            hash_verification_value(req.token.strip()),
            user.email_verification_token_hash,
        )
    valid = otp_valid or token_valid

    if not valid:
        user.email_verification_attempts = (user.email_verification_attempts or 0) + 1
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid verification code or link")

    # Success - mark as verified
    user.email_verified = True
    user.email_verification_code_hash = None
    user.email_verification_token_hash = None
    user.email_verification_expires_at = None
    user.email_verification_attempts = 0
    user.last_login = datetime.utcnow()
    db.commit()

    send_welcome_email(
        email=user.email,
        name=user.name,
        login_url=FRONTEND_URL,
        user_id=user.id,
        db=db,
    )
    
    token = create_token(user.id, user.email, user.token_version or 0)
    return {
        "token": token,
        "user": {"email": user.email, "name": user.name, "picture": user.picture}
    }


@app.post("/resend-verification")
@limiter.limit("3/15minute")
def resend_verification(request: Request, req: ResendVerificationRequest, db: Session = Depends(get_db)):
    email = normalize_email(req.email)
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=404, detail="Account not found")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    if user.email_verified:
        raise HTTPException(status_code=400, detail="Email is already verified")

    # Check cooldown
    sent_at = user.email_verification_sent_at
    if sent_at:
        elapsed = (datetime.utcnow() - sent_at).total_seconds()
        if elapsed < VERIFICATION_RESEND_COOLDOWN_SECONDS:
            retry_after = int(VERIFICATION_RESEND_COOLDOWN_SECONDS - elapsed)
            raise HTTPException(
                status_code=429,
                detail={
                    "message": "Please wait before requesting another verification email.",
                    "retry_after_seconds": retry_after,
                }
            )

    try:
        issued_email, expires_at = _issue_verification_challenge(user, db)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return _verification_pending_payload(issued_email, expires_at)

@app.post("/auth/google")
@limiter.limit("10/minute")
def google_auth(request: Request, req: GoogleAuthRequest, db: Session = Depends(get_db)):
    if req.consent_token:
        _require_legal_acceptance(req.accept_terms, req.accept_privacy)
        google_info = decode_google_consent_token(req.consent_token)
    elif req.token:
        google_info = verify_google_token(req.token)
        google_email = normalize_email(google_info["email"])
        existing_user = db.query(User).filter(User.email == google_email).first()

        if existing_user and not existing_user.is_active:
            raise HTTPException(status_code=403, detail="Account is disabled")

        if not existing_user and not (req.accept_terms and req.accept_privacy):
            return {
                "needs_consent": True,
                "status": "consent_required",
                "message": "Please accept the Terms of Service, Privacy Policy, and AI Notice to finish creating your account.",
                "consent_token": create_google_consent_token(google_info),
                "user": {
                    "email": google_email,
                    "name": google_info.get("name"),
                    "picture": google_info.get("picture"),
                },
            }
    else:
        raise HTTPException(status_code=400, detail="Google token or consent token is required.")

    user, is_new_user = get_or_create_google_user(db, google_info)

    # Capture explicit acceptance for new accounts and optional re-consent for existing users.
    if req.accept_terms and req.accept_privacy:
        _stamp_legal_acceptance(user)
        db.commit()

    if is_new_user:
        send_welcome_email(
            email=user.email,
            name=user.name,
            login_url=FRONTEND_URL,
            user_id=user.id,
            db=db,
        )

    token = create_token(user.id, user.email, user.token_version or 0)
    return {"token": token, "user": {"email": user.email, "name": user.name, "picture": user.picture}}

@app.get("/me")
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Check and expire plan if needed
    check_and_expire_plan(current_user, db)
    
    # Calculate days until expiry for warning
    days_until_expiry = None
    if current_user.plan_expires_at and current_user.plan != "free":
        delta = current_user.plan_expires_at - datetime.utcnow()
        days_until_expiry = max(0, delta.days)
    
    return {
        "email":                current_user.email,
        "name":                 current_user.name,
        "picture":              current_user.picture,
        "plan":                 current_user.plan,
        "billing_cycle":        current_user.billing_cycle,
        "plan_expires_at":      current_user.plan_expires_at.isoformat() if current_user.plan_expires_at else None,
        "plan_started_at":      current_user.plan_started_at.isoformat() if current_user.plan_started_at else None,
        "days_until_expiry":    days_until_expiry,
        "is_cancelled":         current_user.cancelled_at is not None,
        "profile_image_source": current_user.profile_image_source or ProfileImageSource.INITIAL.value,
        "has_password":         current_user.hashed_password is not None,
        "is_google_user":       current_user.google_id is not None,
        "profession":           current_user.profession,
        "terms_accepted_at":    current_user.terms_accepted_at.isoformat() if current_user.terms_accepted_at else None,
        "privacy_accepted_at":  current_user.privacy_accepted_at.isoformat() if current_user.privacy_accepted_at else None,
        "terms_version":        current_user.terms_version,
        "privacy_version":      current_user.privacy_version,
    }


@app.get("/usage")
def get_usage(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get usage statistics for the current user"""
    # Check and expire plan if needed
    check_and_expire_plan(current_user, db)
    
    from plan_limits import get_usage_summary
    return get_usage_summary(db, current_user.id, current_user.plan)

async def _read_upload_limited(file: UploadFile, max_bytes: int) -> tuple[bytes, bool]:
    """Read an upload in 1MB chunks, stopping immediately if max_bytes is exceeded."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            return b"", True
        chunks.append(chunk)
    return b"".join(chunks), False


# ── Profile Photo Endpoints ────────────────────────────────
@app.post("/profile/photo")
@limiter.limit("5/minute")
async def upload_profile_photo(
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload a profile photo to Supabase Storage"""
    # Check if Supabase is configured
    if not is_supabase_configured():
        raise HTTPException(500, "Image upload service not configured. Please contact support.")

    # Validate file type
    allowed_types = ["image/jpeg", "image/png", "image/gif", "image/webp"]
    if file.content_type not in allowed_types:
        raise HTTPException(400, "Only JPEG, PNG, GIF, and WebP images are allowed.")

    # Stream file content with 5MB cap before full buffering
    max_photo_bytes = 5 * 1024 * 1024
    contents, exceeded = await _read_upload_limited(file, max_photo_bytes)
    if exceeded:
        raise HTTPException(400, "Image too large. Maximum size is 5MB.")
    if not contents:
        raise HTTPException(400, "Empty image file.")

    # Verify real image format via Pillow magic/structure inspection
    try:
        img = Image.open(io.BytesIO(contents))
        img.verify()
        if (img.format or "").upper() not in {"JPEG", "PNG", "GIF", "WEBP"}:
            raise HTTPException(400, "Unsupported image format.")
    except HTTPException:
        raise
    except (UnidentifiedImageError, Exception):
        raise HTTPException(400, "Invalid or corrupted image file.")

    try:
        result = await run_in_threadpool(upload_profile_image, contents, current_user.id, file.filename)

        # Update user record
        current_user.picture = result["url"]
        current_user.profile_image_source = ProfileImageSource.UPLOAD.value
        db.commit()

        return {
            "message": "Profile photo updated successfully",
            "picture": result["url"]
        }
    except Exception:
        raise HTTPException(500, "Failed to upload profile photo. Please try again.")

@app.delete("/profile/photo")
def delete_profile_photo(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete profile photo and revert to initial"""
    # Try to delete from Supabase if it was uploaded
    if current_user.profile_image_source == ProfileImageSource.UPLOAD.value:
        if is_supabase_configured():
            delete_profile_image(current_user.id)
    
    # Revert to initial
    current_user.picture = None
    current_user.profile_image_source = ProfileImageSource.INITIAL.value
    
    db.commit()
    
    return {
        "message": "Profile photo removed",
        "profile_image_source": current_user.profile_image_source
    }

# ── Profile Details Endpoint ───────────────────────────────
@app.put("/profile/details")
@limiter.limit("5/minute")
def update_profile_details(
    request: Request,
    req: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update profile details (name, password, profession). Email cannot be changed."""
    
    # Update name if provided
    if req.name is not None:
        if len(req.name.strip()) < 1:
            raise HTTPException(400, "Name cannot be empty")
        if len(req.name) > 100:
            raise HTTPException(400, "Name is too long (max 100 characters)")
        current_user.name = req.name.strip()
    
    # Update profession if provided
    if req.profession is not None:
        valid_professions = ["law_firm", "ca_firm", "other"]
        if req.profession not in valid_professions:
            raise HTTPException(400, f"Invalid profession. Choose from: {', '.join(valid_professions)}")
        current_user.profession = req.profession
    
    # Handle password change
    new_token = None
    if req.new_password:
        # For Google-only users who haven't set a password yet, allow setting without current_password
        if current_user.hashed_password:
            # User has an existing password - require current password
            if not req.current_password:
                raise HTTPException(400, "Current password is required to change password")
            if not verify_password(req.current_password, current_user.hashed_password):
                raise HTTPException(401, "Current password is incorrect")
        
        # Validate new password strength
        validate_password_strength(req.new_password)
        
        current_user.hashed_password = hash_password(req.new_password)
        current_user.token_version = (current_user.token_version or 0) + 1
        new_token = create_token(current_user.id, current_user.email, current_user.token_version)
    
    db.commit()
    
    response_payload = {
        "message": "Profile updated successfully",
        "name": current_user.name,
        "profession": current_user.profession,
        "has_password": current_user.hashed_password is not None,
    }
    if new_token:
        response_payload["token"] = new_token
    return response_payload

# ── Admin Helper Functions ─────────────────────────────────
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "")

def _verify_admin_token(request: Request):
    """Verify admin authorization header"""
    auth_header = request.headers.get("Authorization", "")
    expected = f"Bearer {ADMIN_SECRET}"
    if not ADMIN_SECRET or not hmac.compare_digest(auth_header, expected):
        raise HTTPException(403, "Admin access denied")

def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

def _list_cleanup_targets(db: Session, mode: str, email_filter: str | None):
    """List users, documents, and conversations matching cleanup criteria"""
    if mode not in {"test", "filter", "all"}:
        raise HTTPException(400, "Invalid cleanup mode. Use 'test', 'filter', or 'all'.")
    query = db.query(User)
    
    if mode == "test":
        query = query.filter(User.email.like("%test%"))
    elif mode == "filter":
        if not (email_filter and email_filter.strip()):
            raise HTTPException(400, "email_filter is required when mode is 'filter'.")
        escaped = _escape_like(email_filter.strip())
        query = query.filter(User.email.like(f"%{escaped}%", escape="\\"))
    
    users = query.all()
    user_ids = [u.id for u in users]
    
    docs = db.query(Document).filter(Document.user_id.in_(user_ids)).all() if user_ids else []
    convs = db.query(Conversation).filter(Conversation.user_id.in_(user_ids)).all() if user_ids else []
    
    return users, docs, convs

def _execute_cleanup(db: Session, users: list, docs: list, convs: list, delete_files: bool, skip_pinecone: bool):
    """Execute the actual cleanup across vector store, storage, and database"""
    from ingest import delete_namespace

    result = {"users_deleted": 0, "documents_deleted": 0, "conversations_deleted": 0}
    user_ids = [u.id for u in users]
    doc_ids = [d.id for d in docs]

    if not skip_pinecone:
        for doc in docs:
            delete_namespace(doc.id)

    for doc in docs:
        if delete_files:
            try:
                delete_stored_document(doc.user_id, doc.file_path)
            except Exception:
                pass
        db.delete(doc)
        result["documents_deleted"] += 1

    for conv in convs:
        db.delete(conv)
        result["conversations_deleted"] += 1

    if doc_ids:
        db.query(DocumentChunk).filter(DocumentChunk.document_id.in_(doc_ids)).delete(synchronize_session=False)

    if user_ids:
        db.query(DocumentChunk).filter(DocumentChunk.user_id.in_(user_ids)).delete(synchronize_session=False)
        db.query(UsageLog).filter(UsageLog.user_id.in_(user_ids)).delete(synchronize_session=False)
        db.query(CouponUsage).filter(CouponUsage.user_id.in_(user_ids)).delete(synchronize_session=False)
        db.query(Payment).filter(Payment.user_id.in_(user_ids)).delete(synchronize_session=False)
        db.query(EmailLog).filter(EmailLog.user_id.in_(user_ids)).delete(synchronize_session=False)
        for uid in user_ids:
            if delete_files:
                try:
                    delete_profile_image(uid)
                except Exception:
                    pass

    for user in users:
        db.delete(user)
        result["users_deleted"] += 1

    db.commit()
    return result

# ── Admin Endpoints ────────────────────────────────────────
@app.post("/admin/cleanup-data")
@limiter.limit("1/minute")
def admin_cleanup_data(request: Request, req: AdminCleanupRequest, db: Session = Depends(get_db)):
    _verify_admin_token(request)

    users, docs, convs = _list_cleanup_targets(db, req.mode, req.email_filter)

    result = {
        "mode": "DRY-RUN" if not req.confirm else "APPLIED",
        "preview": {
            "users_found": len(users),
            "documents_found": len(docs),
            "conversations_found": len(convs),
        }
    }

    if req.confirm:
        cleanup_result = _execute_cleanup(db, users, docs, convs, req.delete_upload_files, req.skip_pinecone)
        result["result"] = cleanup_result
    else:
        result["message"] = "This is a dry-run preview. Re-submit with confirm=true to execute."

    return result

# ── Background ingestion task ──────────────────────────────
def _run_ingest(temp_file_path: str, document_id: str, user_id: str, filename: str) -> None:
    db = SessionLocal()
    try:
        from ingest import delete_namespace, ingest_pdf

        ingest_pdf(
            temp_file_path,
            namespace=document_id,
            db=db,
            user_id=user_id,
            document_id=document_id,
            source_filename=filename,
        )
        doc = db.query(Document).filter(Document.id == document_id).first()
        if not doc:
            # Document was deleted mid-ingestion; remove newly created vectors/chunks.
            delete_namespace(document_id)
            db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).delete(synchronize_session=False)
            db.commit()
            return

        chunk_count = db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).count()
        doc.chunk_count = chunk_count
        doc.status = "ready"
        db.commit()
    except Exception as exc:
        print(f"Background ingestion failed for {document_id}: {exc}", flush=True)
        try:
            db.rollback()
            doc = db.query(Document).filter(Document.id == document_id).first()
            stored_path = doc.file_path if doc else None
            if doc:
                was_active = doc.is_active
                doc.status = "failed"
                doc.is_active = False
                if was_active:
                    fallback_doc = (
                        db.query(Document)
                        .filter(
                            Document.user_id == user_id,
                            Document.id != document_id,
                            Document.status == "ready",
                        )
                        .order_by(Document.uploaded_at.desc())
                        .first()
                    )
                    if fallback_doc:
                        fallback_doc.is_active = True

            # Refund the upload credit when ingestion fails.
            upload_logs = (
                db.query(UsageLog)
                .filter(UsageLog.user_id == user_id, UsageLog.action == "upload")
                .order_by(UsageLog.created_at.desc())
                .limit(20)
                .all()
            )
            for log_row in upload_logs:
                if log_row.extra_data and document_id in log_row.extra_data:
                    db.delete(log_row)
                    break

            db.commit()

            if stored_path:
                try:
                    delete_stored_document(user_id, stored_path)
                except Exception:
                    pass
        except Exception as inner_exc:
            print(f"Background ingestion failure cleanup error for {document_id}: {inner_exc}", flush=True)
            db.rollback()
    finally:
        db.close()
        if os.path.exists(temp_file_path):
            os.remove(temp_file_path)

# ── Upload ─────────────────────────────────────────────────
@app.post("/upload")
@limiter.limit("10/day")
async def upload_pdf(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Check if Supabase is configured
    if not is_supabase_configured():
        raise HTTPException(500, "Storage service not configured. Please contact support.")

    # ═══ PLAN ENFORCEMENT ═══════════════════════════════════
    from plan_limits import check_document_limit, get_plan_limits, log_usage

    locked_user = db.query(User).filter(User.id == current_user.id).with_for_update().first()
    active_user = locked_user or current_user
    doc_limit = check_document_limit(db, active_user.id, active_user.plan)
    if not doc_limit["can_upload"]:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "Document limit reached",
                "message": f"Your {active_user.plan.title()} plan allows {doc_limit['max_allowed']} document uploads. You have used {doc_limit['current_count']} upload credits.",
                "upgrade_required": True,
                "current_plan": active_user.plan
            }
        )

    # Validation 1 — file type
    if file.content_type != "application/pdf":
        raise HTTPException(400, "Only PDF files are allowed. Please upload a .pdf file.")

    # Validation 2 — file size (stream-capped to prevent OOM DoS)
    plan_limits = get_plan_limits(active_user.plan)
    max_mb = plan_limits["max_file_size_mb"]
    max_bytes = max_mb * 1024 * 1024
    contents, exceeded = await _read_upload_limited(file, max_bytes)
    if exceeded:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "File size limit exceeded",
                "message": f"Your {active_user.plan.title()} plan allows files up to {max_mb}MB.",
                "upgrade_required": True,
                "current_plan": active_user.plan
            }
        )
    if not contents:
        raise HTTPException(400, "Empty PDF file.")

    # Validation 3 — magic bytes (real PDF check)
    if not contents.startswith(b"%PDF"):
        raise HTTPException(400, "Invalid PDF file. File appears to be corrupted or not a real PDF.")

    safe_filename = sanitize_filename(file.filename, fallback="document.pdf")
    doc_id = str(uuid.uuid4())

    # Upload to Supabase Storage
    try:
        storage_result = await run_in_threadpool(upload_document, contents, active_user.id, doc_id, safe_filename)
        stored_filename = storage_result["stored_filename"]
    except Exception:
        raise HTTPException(500, "Failed to upload document. Please try again.")

    # Write to temp file — path is passed to the background task, which cleans it up
    temp_file_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(contents)
            temp_file_path = tmp.name

        # Deactivate all previous documents for this user
        db.query(Document).filter(Document.user_id == active_user.id).update({"is_active": False})

        # Create document record with status=pending — background task will flip it to ready/failed
        doc = Document(
            id          = doc_id,
            user_id     = active_user.id,
            filename    = safe_filename,
            file_path   = stored_filename,
            file_size   = str(len(contents)),
            chunk_count = 0,
            is_active   = True,
            status      = "pending"
        )
        db.add(doc)
        db.commit()

        # Consume one document credit; refunded if background ingestion fails.
        log_usage(db, active_user.id, "upload", {"document_id": doc_id, "filename": safe_filename})

        # Kick off ingestion — runs after this response is sent
        background_tasks.add_task(_run_ingest, temp_file_path, doc_id, active_user.id, safe_filename)
    except Exception:
        if temp_file_path and os.path.exists(temp_file_path):
            os.remove(temp_file_path)
        raise

    return {
        "message":     "Upload received, indexing in background",
        "filename":    safe_filename,
        "document_id": doc_id,
        "file_path":   stored_filename,
        "status":      "pending"
    }

# ── Serve Document Files ───────────────────────────────────
@app.get("/files/{document_id}")
def get_document_file(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get a signed URL for a document or redirect to it"""
    doc = db.query(Document).filter(Document.id == document_id).first()

    if not doc:
        raise HTTPException(404, "Document not found")

    if doc.user_id != current_user.id:
        raise HTTPException(403, "Access denied")

    url = get_document_url(current_user.id, doc.file_path, expires_in=3600)

    if not url:
        raise HTTPException(500, "Could not generate document URL")

    return {"url": url, "filename": doc.filename}

@app.get("/files/{document_id}/download")
@limiter.limit("30/minute")
def download_document_file(
    request: Request,
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Download a document file directly"""
    doc = db.query(Document).filter(Document.id == document_id).first()

    if not doc:
        raise HTTPException(404, "Document not found")

    if doc.user_id != current_user.id:
        raise HTTPException(403, "Access denied")

    contents = download_document(current_user.id, doc.file_path)

    if not contents:
        raise HTTPException(500, "Could not download document")

    safe_name = sanitize_filename(doc.filename, fallback="document.pdf")
    encoded_name = urllib.parse.quote(safe_name)
    return Response(
        content=contents,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=\"{safe_name}\"; filename*=UTF-8''{encoded_name}",
            "X-Content-Type-Options": "nosniff",
        },
    )

# ── Query ──────────────────────────────────────────────────
@app.post("/query")
@limiter.limit("20/day")
def query(
    request: Request,
    req: QueryRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # ═══ PLAN ENFORCEMENT ═══════════════════════════════════
    from plan_limits import check_question_limit, log_usage

    locked_user = db.query(User).filter(User.id == current_user.id).with_for_update().first()
    active_user = locked_user or current_user
    question_limit = check_question_limit(db, active_user.id, active_user.plan)
    if not question_limit["can_ask"]:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "Question limit reached",
                "message": f"Your {active_user.plan.title()} plan allows {question_limit['max_allowed']} questions per month. You've used {question_limit['current_count']}.",
                "upgrade_required": True,
                "current_plan": active_user.plan,
                "questions_used": question_limit["current_count"],
                "questions_limit": question_limit["max_allowed"]
            }
        )

    active_doc = db.query(Document).filter(
        Document.user_id   == active_user.id,
        Document.is_active == True
    ).first()

    if not active_doc:
        raise HTTPException(400, "No document uploaded. Please upload a PDF first.")
    if active_doc.status == "pending":
        raise HTTPException(409, "Document is still indexing. Please wait a moment and try again.")
    if active_doc.status == "failed":
        raise HTTPException(400, "Document indexing failed. Please delete and re-upload this document.")

    from rag import query_with_sources

    result = query_with_sources(
        question    = req.question,
        namespace   = active_doc.id,
        db          = db,
        user_id     = active_user.id,
        document_id = active_doc.id
    )

    # Log usage for plan tracking
    log_usage(db, active_user.id, "question", {"document_id": active_doc.id, "question": req.question[:100]})

    return {
        "answer":  result["answer"],
        "sources": result["sources"]
    }

# ── History ────────────────────────────────────────────────
@app.get("/history")
def get_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    active_doc = db.query(Document).filter(
        Document.user_id   == current_user.id,
        Document.is_active == True
    ).first()

    if not active_doc:
        return {"messages": [], "document": None}

    record = db.query(Conversation).filter(
        Conversation.user_id     == current_user.id,
        Conversation.document_id == active_doc.id
    ).first()

    messages = []
    if record:
        messages = json.loads(record.messages)

    return {
        "messages": messages,
        "document": {
            "id":          active_doc.id,
            "filename":    active_doc.filename,
            "file_path":   active_doc.file_path,
            "uploaded_at": active_doc.uploaded_at.isoformat(),
            "file_size":   active_doc.file_size,
            "status":      active_doc.status or "ready",
        }
    }

# ── Documents list ─────────────────────────────────────────
@app.get("/documents")
def get_documents(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    docs = db.query(Document).filter(
        Document.user_id == current_user.id
    ).order_by(Document.uploaded_at.desc()).all()

    return {
        "documents": [
            {
                "id":          d.id,
                "filename":    d.filename,
                "file_path":   d.file_path,
                "uploaded_at": d.uploaded_at.isoformat(),
                "file_size":   d.file_size,
                "is_active":   d.is_active,
                "status":      d.status or "ready"
            }
            for d in docs
        ]
    }

# ── Document status (for background indexing polling) ──────
@app.get("/documents/{document_id}/status")
def get_document_status(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    doc = db.query(Document).filter(
        Document.id == document_id,
        Document.user_id == current_user.id
    ).first()
    if not doc:
        raise HTTPException(404, "Document not found")
    return {"document_id": document_id, "status": doc.status or "ready"}

# ── Switch active document ─────────────────────────────────
@app.post("/documents/{document_id}/activate")
def activate_document(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    doc = db.query(Document).filter(
        Document.id      == document_id,
        Document.user_id == current_user.id
    ).first()

    if not doc:
        raise HTTPException(404, "Document not found.")

    all_docs = db.query(Document).filter(
        Document.user_id == current_user.id
    ).all()
    for d in all_docs:
        d.is_active = (d.id == document_id)
    db.commit()

    record = db.query(Conversation).filter(
        Conversation.user_id     == current_user.id,
        Conversation.document_id == document_id
    ).first()

    messages = []
    if record:
        messages = json.loads(record.messages)

    return {
        "messages": messages,
        "document": {
            "id":          doc.id,
            "filename":    doc.filename,
            "file_path":   doc.file_path,
            "uploaded_at": doc.uploaded_at.isoformat(),
            "file_size":   doc.file_size,
            "status":      doc.status or "ready",
        }
    }

# ── Delete document ────────────────────────────────────────
@app.delete("/documents/{document_id}")
def delete_document(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    doc = db.query(Document).filter(
        Document.id      == document_id,
        Document.user_id == current_user.id
    ).first()

    if not doc:
        raise HTTPException(404, "Document not found.")

    was_active  = doc.is_active
    stored_name = doc.file_path

    # Delete Pinecone vectors for this document
    from ingest import delete_namespace
    if not delete_namespace(document_id):
        raise HTTPException(500, "Could not delete Pinecone vectors for this document. Please retry.")

    # Delete document from Supabase Storage (or local fallback if present).
    try:
        delete_stored_document(current_user.id, stored_name)
    except Exception:
        pass

    # Legacy local-disk cleanup (for any old pre-Supabase files).
    try:
        safe_leaf = os.path.basename(stored_name or "")
        disk_path = os.path.join("uploads", safe_leaf) if safe_leaf else ""
        if disk_path and os.path.exists(disk_path):
            os.remove(disk_path)
    except Exception:
        pass

    # Delete stored chunks used by BM25 hybrid retrieval.
    db.query(DocumentChunk).filter(
        DocumentChunk.document_id == document_id,
        DocumentChunk.user_id == current_user.id,
    ).delete(synchronize_session=False)

    # Delete conversation scoped to tenant
    db.query(Conversation).filter(
        Conversation.document_id == document_id,
        Conversation.user_id == current_user.id,
    ).delete(synchronize_session=False)

    # Delete document record
    db.delete(doc)
    db.commit()

    # If deleted doc was active, activate most recent remaining one
    if was_active:
        latest = db.query(Document).filter(
            Document.user_id == current_user.id
        ).order_by(Document.uploaded_at.desc()).first()
        if latest:
            latest.is_active = True
            db.commit()

            # Return new active doc's history
            record = db.query(Conversation).filter(
                Conversation.user_id     == current_user.id,
                Conversation.document_id == latest.id
            ).first()
            messages = json.loads(record.messages) if record else []
            return {
                "message": f"'{doc.filename}' deleted.",
                "new_active": {
                    "id":          latest.id,
                    "filename":    latest.filename,
                    "file_path":   latest.file_path,
                    "uploaded_at": latest.uploaded_at.isoformat(),
                    "file_size":   latest.file_size,
                    "status":      latest.status or "ready",
                },
                "messages": messages
            }

    return {"message": f"'{doc.filename}' deleted.", "new_active": None, "messages": []}

# ── Payment Endpoints ──────────────────────────────────────
from payment import (
    create_order, verify_payment_signature, verify_webhook_signature,
    fetch_razorpay_payment, is_razorpay_configured,
    get_plan_level, PLAN_PRICES, calculate_proration
)

def _validate_paid_plan_and_cycle(plan: str, billing_cycle: str) -> None:
    if plan not in ["basic", "pro"]:
        raise HTTPException(400, "Invalid plan. Choose 'basic' or 'pro'.")

    if billing_cycle not in ["monthly", "yearly"]:
        raise HTTPException(400, "Invalid billing cycle. Choose 'monthly' or 'yearly'.")


def _validate_plan_transition(current_user: User, plan: str, billing_cycle: str) -> None:
    current_plan_level = get_plan_level(current_user.plan)
    new_plan_level = get_plan_level(plan)
    current_billing_cycle = current_user.billing_cycle or "monthly"

    is_same_plan = plan == current_user.plan
    is_same_cycle = billing_cycle == current_billing_cycle
    is_lower_tier = new_plan_level < current_plan_level

    if is_same_plan and is_same_cycle:
        raise HTTPException(400, "You're already on this plan with this billing cycle.")

    if is_same_plan and current_billing_cycle == "yearly" and billing_cycle == "monthly":
        raise HTTPException(400, "Cannot switch from yearly to monthly billing. Your yearly plan is a better value!")

    if is_lower_tier and billing_cycle == "monthly":
        raise HTTPException(400, "Cannot downgrade to a lower tier monthly plan.")

    if is_lower_tier and current_billing_cycle == "yearly":
        raise HTTPException(400, "Cannot switch to a lower tier when you're already on yearly billing. Your current plan offers more value!")


def _get_actual_amount_paid(db: Session, current_user: User) -> float | None:
    if current_user.plan == "free" or not current_user.plan_started_at:
        return None

    current_billing_cycle = current_user.billing_cycle or "monthly"
    latest_payment = db.query(Payment).filter(
        Payment.user_id == current_user.id,
        Payment.plan == current_user.plan,
        Payment.billing_cycle == current_billing_cycle,
        Payment.status == "success"
    ).order_by(Payment.completed_at.desc()).first()

    if latest_payment:
        if latest_payment.net_paid_ex_gst is not None:
            return latest_payment.net_paid_ex_gst
        return max(0.0, round(latest_payment.amount - (latest_payment.gst_amount or 0.0), 2))

    return None


def _calculate_upgrade_breakdown(db: Session, current_user: User, plan: str, billing_cycle: str) -> dict:
    actual_amount_paid = _get_actual_amount_paid(db, current_user)
    return calculate_proration(
        current_plan=current_user.plan,
        current_billing_cycle=current_user.billing_cycle or "monthly",
        plan_started_at=current_user.plan_started_at,
        plan_expires_at=current_user.plan_expires_at,
        new_plan=plan,
        new_billing_cycle=billing_cycle,
        actual_amount_paid=actual_amount_paid,
        current_cycle_days=current_user.plan_cycle_days,
    )


def _calculate_coupon_discount(coupon: Coupon, subtotal: float) -> float:
    if subtotal <= 0:
        return 0.0

    if coupon.discount_type == "percentage":
        pct = min(max(float(coupon.discount_value or 0), 0.0), 100.0)
        return round(subtotal * (pct / 100), 2)

    return round(min(max(float(coupon.discount_value or 0), 0.0), subtotal), 2)


def _validate_coupon_for_subtotal(
    db: Session,
    current_user: User,
    code: str | None,
    plan: str,
    subtotal: float,
    *,
    require_code: bool = False
) -> tuple[Coupon | None, str | None, float]:
    normalized_code = (code or "").strip().upper()

    if not normalized_code:
        if require_code:
            raise HTTPException(400, "Uh oh... we couldn't find that coupon code. Please check and try again!")
        return None, None, 0.0

    coupon = db.query(Coupon).filter(Coupon.id == normalized_code).first()
    if not coupon:
        raise HTTPException(400, "Uh oh... we couldn't find that coupon code. Please check and try again!")

    if not coupon.is_active:
        raise HTTPException(400, "Uh oh... this coupon is no longer active. Try another one!")

    now = datetime.utcnow()
    if coupon.valid_from and coupon.valid_from > now:
        raise HTTPException(400, "Hmm... this coupon isn't active yet. Come back soon!")

    if coupon.valid_until and coupon.valid_until < now:
        raise HTTPException(400, "Uh oh... seems like this coupon has expired. Try another one!")

    if coupon.max_uses is not None and (coupon.used_count or 0) >= coupon.max_uses:
        raise HTTPException(400, "Oh no! This coupon has been fully redeemed. Try another one!")

    if coupon.per_user_limit is not None and coupon.per_user_limit > 0:
        user_usage_count = db.query(CouponUsage).filter(
            CouponUsage.coupon_id == normalized_code,
            CouponUsage.user_id == current_user.id
        ).count()

        if user_usage_count >= coupon.per_user_limit:
            raise HTTPException(400, "You've already used this coupon! Each coupon can only be used once.")

    if coupon.applicable_plans:
        try:
            applicable = json.loads(coupon.applicable_plans)
            if isinstance(applicable, list) and plan not in applicable:
                plan_name = plan.capitalize()
                raise HTTPException(400, f"Oops! This coupon doesn't work for the {plan_name} plan. Try it with another plan!")
        except json.JSONDecodeError as exc:
            raise HTTPException(500, "Coupon configuration error. Please contact support.") from exc

    if coupon.min_amount and subtotal < coupon.min_amount:
        raise HTTPException(400, f"This coupon requires a minimum order of ₹{int(coupon.min_amount)}. Try a yearly plan!")

    discount = _calculate_coupon_discount(coupon, subtotal)
    return coupon, normalized_code, discount

@app.get("/payment/calculate-upgrade")
def calculate_upgrade_price(
    plan: str,
    billing_cycle: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Calculate prorated price with GST breakdown for plan changes.
    
    IMPORTANT: Credit is calculated based on what user ACTUALLY PAID, not base plan price.
    This prevents exploit where users use coupons and get credit for full price.
    """
    _validate_paid_plan_and_cycle(plan, billing_cycle)
    _validate_plan_transition(current_user, plan, billing_cycle)
    breakdown = _calculate_upgrade_breakdown(db, current_user, plan, billing_cycle)
    
    return {
        **breakdown,
        "current_plan": {
            "plan": current_user.plan,
            "billing_cycle": current_user.billing_cycle,
            "started_at": current_user.plan_started_at.isoformat() if current_user.plan_started_at else None,
            "expires_at": current_user.plan_expires_at.isoformat() if current_user.plan_expires_at else None
        },
        "new_plan": {
            "plan": plan,
            "billing_cycle": billing_cycle
        }
    }

@app.post("/payment/create-order")
@limiter.limit("5/minute")
def create_payment_order(
    request: Request,
    req: CreateOrderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a Razorpay order for subscription with proration"""
    if not is_razorpay_configured():
        raise HTTPException(500, "Payment service not configured. Please contact support.")

    _validate_paid_plan_and_cycle(req.plan, req.billing_cycle)
    _validate_plan_transition(current_user, req.plan, req.billing_cycle)
    
    try:
        breakdown = _calculate_upgrade_breakdown(db, current_user, req.plan, req.billing_cycle)

        _, normalized_coupon_code, coupon_discount = _validate_coupon_for_subtotal(
            db=db,
            current_user=current_user,
            code=req.coupon_code,
            plan=req.plan,
            subtotal=breakdown["subtotal"]
        )

        adjusted_subtotal = round(max(0, breakdown["subtotal"] - coupon_discount), 2)
        adjusted_gst = round(adjusted_subtotal * (breakdown["gst_rate"] / 100), 2)
        adjusted_total = round(adjusted_subtotal + adjusted_gst, 2)

        amount_paise = int(round(adjusted_total * 100))

        # Minimum amount check (Razorpay minimum is ₹1)
        if amount_paise < 100:
            amount_paise = 100
        charged_total = round(amount_paise / 100, 2)

        order_data = create_order(req.plan, req.billing_cycle, current_user.email, amount_paise)

        # Persist server-side order intent so /payment/verify cannot be tampered with
        pending_payment = db.query(Payment).filter(
            Payment.razorpay_order_id == order_data["order_id"]
        ).first()
        if pending_payment and pending_payment.user_id != current_user.id:
            raise HTTPException(409, "Order conflict. Please retry checkout.")
        if not pending_payment:
            pending_payment = Payment(
                id=str(uuid.uuid4()),
                user_id=current_user.id,
                razorpay_order_id=order_data["order_id"],
                plan=req.plan,
                billing_cycle=req.billing_cycle,
                amount=charged_total,
                base_amount=breakdown["base_price"],
                discount_amount=round(breakdown["credit"] + coupon_discount, 2),
                gst_amount=adjusted_gst,
                net_paid_ex_gst=adjusted_subtotal,
                expected_amount_paise=amount_paise,
                coupon_code=normalized_coupon_code,
                status="pending",
            )
            db.add(pending_payment)
        else:
            pending_payment.plan = req.plan
            pending_payment.billing_cycle = req.billing_cycle
            pending_payment.amount = charged_total
            pending_payment.base_amount = breakdown["base_price"]
            pending_payment.discount_amount = round(breakdown["credit"] + coupon_discount, 2)
            pending_payment.gst_amount = adjusted_gst
            pending_payment.net_paid_ex_gst = adjusted_subtotal
            pending_payment.expected_amount_paise = amount_paise
            pending_payment.coupon_code = normalized_coupon_code
            pending_payment.status = "pending"
        db.commit()

        # Include breakdown in response with coupon info
        order_data["breakdown"] = {
            **breakdown,
            "coupon_code": normalized_coupon_code,
            "coupon_discount": coupon_discount,
            "adjusted_subtotal": adjusted_subtotal,
            "adjusted_gst": adjusted_gst,
            "adjusted_total": charged_total,
        }

        return order_data
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(500, "Failed to create payment order. Please try again.")


def _finalize_successful_payment(
    *,
    db: Session,
    user: User,
    payment: Payment,
    razorpay_payment_id: str,
    payment_method: str | None = None,
) -> dict:
    """Apply plan upgrade and atomic coupon consumption for a verified Payment row."""
    now = datetime.utcnow()
    plan = payment.plan
    billing_cycle = payment.billing_cycle

    breakdown = _calculate_upgrade_breakdown(db, user, plan, billing_cycle)
    if payment.coupon_code:
        coupon = db.query(Coupon).filter(Coupon.id == payment.coupon_code).with_for_update().first()
        if not coupon or not coupon.is_active:
            raise HTTPException(400, "Coupon is no longer valid.")
        if coupon.per_user_limit is not None and coupon.per_user_limit > 0:
            used_by_user = db.query(CouponUsage).filter(
                CouponUsage.coupon_id == coupon.id,
                CouponUsage.user_id == user.id,
            ).count()
            if used_by_user >= coupon.per_user_limit:
                raise HTTPException(400, "You've already used this coupon! Each coupon can only be used once.")
        updated = db.execute(
            text(
                "UPDATE coupons SET used_count = COALESCE(used_count, 0) + 1 "
                "WHERE id = :cid AND (max_uses IS NULL OR COALESCE(used_count, 0) < max_uses)"
            ),
            {"cid": coupon.id},
        )
        if updated.rowcount == 0:
            raise HTTPException(400, "Oh no! This coupon has been fully redeemed. Try another one!")
        db.add(CouponUsage(coupon_id=coupon.id, user_id=user.id))

    payment.razorpay_payment_id = razorpay_payment_id
    payment.status = "success"
    payment.completed_at = now
    if payment_method:
        payment.payment_method = payment_method

    user.plan = plan
    user.billing_cycle = billing_cycle
    user.plan_started_at = now
    expires_raw = breakdown["new_plan_expires_at"].replace("Z", "+00:00")
    user.plan_expires_at = datetime.fromisoformat(expires_raw)
    user.plan_cycle_days = breakdown["new_plan_days"]
    user.cancelled_at = None
    db.commit()

    send_payment_receipt_email(
        email=user.email,
        name=user.name,
        plan=payment.plan,
        billing_cycle=payment.billing_cycle,
        amount=payment.amount,
        base_amount=payment.base_amount,
        discount_amount=payment.discount_amount,
        gst_amount=payment.gst_amount,
        payment_id=payment.id,
        razorpay_payment_id=payment.razorpay_payment_id,
        invoice_date=payment.completed_at.isoformat() if payment.completed_at else now.isoformat(),
        user_id=user.id,
        db=db,
    )

    return {
        "success": True,
        "message": f"Successfully upgraded to {plan.capitalize()} plan ({billing_cycle})",
        "plan": plan,
        "billing_cycle": billing_cycle,
        "expires_at": user.plan_expires_at.isoformat(),
        "payment_id": payment.id,
    }


@app.post("/payment/verify")
@limiter.limit("10/minute")
def verify_payment(
    request: Request,
    req: VerifyPaymentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Verify Razorpay payment against persisted server-side order and upgrade user plan"""
    if not is_razorpay_configured():
        raise HTTPException(500, "Payment service not configured.")

    # Verify HMAC signature first
    is_valid = verify_payment_signature(
        req.razorpay_order_id,
        req.razorpay_payment_id,
        req.razorpay_signature
    )
    if not is_valid:
        raise HTTPException(400, "Payment verification failed. Invalid signature.")

    existing_payment = db.query(Payment).filter(
        Payment.razorpay_payment_id == req.razorpay_payment_id,
        Payment.status == "success"
    ).order_by(Payment.completed_at.desc()).first()

    if existing_payment:
        if existing_payment.user_id != current_user.id:
            raise HTTPException(400, "Payment verification failed. Payment belongs to a different account.")
        if existing_payment.razorpay_order_id != req.razorpay_order_id:
            raise HTTPException(400, "Payment verification failed. Order mismatch.")
        return {
            "success": True,
            "message": "Payment already verified for this transaction.",
            "plan": existing_payment.plan,
            "billing_cycle": existing_payment.billing_cycle,
            "expires_at": current_user.plan_expires_at.isoformat() if current_user.plan_expires_at else None,
            "payment_id": existing_payment.id,
            "idempotent": True
        }

    pending_payment = db.query(Payment).filter(
        Payment.razorpay_order_id == req.razorpay_order_id
    ).with_for_update().first()

    if not pending_payment:
        raise HTTPException(404, "Payment order not found. Please initiate checkout again.")
    if pending_payment.user_id != current_user.id:
        raise HTTPException(403, "Payment verification failed. Order belongs to a different account.")
    if pending_payment.status == "success":
        return {
            "success": True,
            "message": "Payment already verified for this transaction.",
            "plan": pending_payment.plan,
            "billing_cycle": pending_payment.billing_cycle,
            "expires_at": current_user.plan_expires_at.isoformat() if current_user.plan_expires_at else None,
            "payment_id": pending_payment.id,
            "idempotent": True,
        }

    if req.plan != pending_payment.plan or req.billing_cycle != pending_payment.billing_cycle:
        raise HTTPException(400, "Payment verification failed. Order plan mismatch.")

    # When live Razorpay credentials are active, verify captured status & exact amount via API.
    rp_payment = fetch_razorpay_payment(req.razorpay_payment_id)
    payment_method = None
    if rp_payment is not None:
        if rp_payment.get("order_id") != req.razorpay_order_id:
            raise HTTPException(400, "Payment verification failed. Razorpay order mismatch.")
        if rp_payment.get("currency") != "INR":
            raise HTTPException(400, "Payment verification failed. Invalid currency.")
        if rp_payment.get("status") not in {"captured", "authorized"}:
            raise HTTPException(400, "Payment has not been completed.")
        if pending_payment.expected_amount_paise is not None and int(rp_payment.get("amount", 0)) != pending_payment.expected_amount_paise:
            raise HTTPException(400, "Payment verification failed. Paid amount mismatch.")
        payment_method = rp_payment.get("method")

    _validate_paid_plan_and_cycle(pending_payment.plan, pending_payment.billing_cycle)
    _validate_plan_transition(current_user, pending_payment.plan, pending_payment.billing_cycle)

    return _finalize_successful_payment(
        db=db,
        user=current_user,
        payment=pending_payment,
        razorpay_payment_id=req.razorpay_payment_id,
        payment_method=payment_method,
    )


@app.post("/payment/webhook")
async def razorpay_webhook(request: Request, db: Session = Depends(get_db)):
    """Handle asynchronous Razorpay webhooks (capture, failure, refund)."""
    raw_body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not verify_webhook_signature(raw_body, signature):
        raise HTTPException(400, "Invalid webhook signature.")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "Invalid webhook payload.") from exc

    event_name = event.get("event")
    payment_entity = (event.get("payload") or {}).get("payment", {}).get("entity") or {}
    order_id = payment_entity.get("order_id")
    payment_id = payment_entity.get("id")

    if event_name == "payment.captured" and order_id and payment_id:
        pending_payment = db.query(Payment).filter(
            Payment.razorpay_order_id == order_id
        ).with_for_update().first()
        if pending_payment and pending_payment.status != "success":
            if pending_payment.expected_amount_paise is not None and int(payment_entity.get("amount", 0)) != pending_payment.expected_amount_paise:
                return {"received": True, "ignored": "amount_mismatch"}
            user = db.query(User).filter(User.id == pending_payment.user_id).with_for_update().first()
            if user:
                _finalize_successful_payment(
                    db=db,
                    user=user,
                    payment=pending_payment,
                    razorpay_payment_id=payment_id,
                    payment_method=payment_entity.get("method"),
                )
    elif event_name == "payment.failed" and order_id:
        pending_payment = db.query(Payment).filter(
            Payment.razorpay_order_id == order_id,
            Payment.status == "pending",
        ).with_for_update().first()
        if pending_payment:
            pending_payment.status = "failed"
            if payment_id:
                pending_payment.razorpay_payment_id = payment_id
            db.commit()
    elif event_name in {"refund.created", "payment.refunded"}:
        refund_entity = (event.get("payload") or {}).get("refund", {}).get("entity") or {}
        target_payment_id = refund_entity.get("payment_id") or payment_id
        if target_payment_id:
            paid_row = db.query(Payment).filter(
                Payment.razorpay_payment_id == target_payment_id,
                Payment.status == "success",
            ).with_for_update().first()
            if paid_row:
                paid_row.status = "refunded"
                user = db.query(User).filter(User.id == paid_row.user_id).with_for_update().first()
                if user and user.plan == paid_row.plan:
                    user.plan = "free"
                    user.billing_cycle = None
                    user.plan_started_at = None
                    user.plan_expires_at = None
                    user.plan_cycle_days = None
                db.commit()

    return {"received": True}

@app.get("/payment/prices")
def get_prices():
    """Get current plan prices"""
    return {
        "basic": {
            "monthly": PLAN_PRICES["basic"]["monthly"] / 100,
            "yearly": PLAN_PRICES["basic"]["yearly"] / 100,
        },
        "pro": {
            "monthly": PLAN_PRICES["pro"]["monthly"] / 100,
            "yearly": PLAN_PRICES["pro"]["yearly"] / 100,
        }
    }

# ── Coupon Endpoints ──────────────────────────────────────
@app.post("/coupon/validate")
@limiter.limit("20/minute")
def validate_coupon(
    request: Request,
    req: ValidateCouponRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Validate a coupon code and return discount details"""
    _validate_paid_plan_and_cycle(req.plan, req.billing_cycle)
    _validate_plan_transition(current_user, req.plan, req.billing_cycle)

    breakdown = _calculate_upgrade_breakdown(db, current_user, req.plan, req.billing_cycle)
    coupon, code, discount = _validate_coupon_for_subtotal(
        db=db,
        current_user=current_user,
        code=req.code,
        plan=req.plan,
        subtotal=breakdown["subtotal"],
        require_code=True
    )
    
    return {
        "valid": True,
        "code": code,
        "discount_type": coupon.discount_type if coupon else None,
        "discount_value": coupon.discount_value if coupon else 0,
        "discount_amount": discount,
        "message": f"🎉 Coupon applied! You save ₹{discount:.0f}"
    }

@app.post("/subscription/cancel")
def cancel_subscription(
    req: CancelSubscriptionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Cancel current subscription - will remain active until expiry"""
    if current_user.plan == "free":
        raise HTTPException(400, "You don't have an active subscription to cancel")
    
    if current_user.cancelled_at:
        raise HTTPException(400, "Your subscription is already cancelled")
    
    current_user.cancelled_at = datetime.utcnow()
    db.commit()
    
    return {
        "success": True,
        "message": "Your subscription has been cancelled",
        "active_until": current_user.plan_expires_at.isoformat() if current_user.plan_expires_at else None,
        "note": "You'll retain access to premium features until your current billing period ends"
    }

@app.get("/billing/history")
def get_billing_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get user's billing/payment history"""
    payments = db.query(Payment).filter(
        Payment.user_id == current_user.id,
        Payment.status == "success"
    ).order_by(Payment.created_at.desc()).limit(20).all()
    
    return {
        "payments": [
            {
                "id": p.id,
                "date": p.created_at.isoformat(),
                "plan": p.plan,
                "billing_cycle": p.billing_cycle,
                "amount": p.amount,
                "base_amount": p.base_amount,
                "discount": p.discount_amount,
                "gst": p.gst_amount,
                "coupon": p.coupon_code,
                "status": p.status,
                "payment_method": p.payment_method,
                "razorpay_payment_id": p.razorpay_payment_id
            }
            for p in payments
        ],
        "current_plan": {
            "plan": current_user.plan,
            "billing_cycle": current_user.billing_cycle,
            "started_at": current_user.plan_started_at.isoformat() if current_user.plan_started_at else None,
            "expires_at": current_user.plan_expires_at.isoformat() if current_user.plan_expires_at else None,
            "cancelled": current_user.cancelled_at is not None
        }
    }

# ── Analytics ─────────────────────────────────────────────
@app.get("/analytics")
def get_analytics(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Usage analytics for the current user.
    """
    from sqlalchemy import func

    now = datetime.utcnow()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    thirty_days_ago = now - timedelta(days=30)

    # ── Monthly totals ───────────────────────────────────────
    monthly_queries = db.query(UsageLog).filter(
        UsageLog.user_id == current_user.id,
        UsageLog.action == "question",
        UsageLog.created_at >= month_start,
    ).count()

    monthly_uploads = db.query(UsageLog).filter(
        UsageLog.user_id == current_user.id,
        UsageLog.action == "upload",
        UsageLog.created_at >= month_start,
    ).count()

    # ── All-time totals ──────────────────────────────────────
    total_queries = db.query(UsageLog).filter(
        UsageLog.user_id == current_user.id,
        UsageLog.action == "question",
    ).count()

    total_documents = db.query(Document).filter(
        Document.user_id == current_user.id,
    ).count()

    # ── Daily query trend (last 30 days) ─────────────────────
    daily_rows = (
        db.query(
            func.date(UsageLog.created_at).label("day"),
            func.count(UsageLog.id).label("count"),
        )
        .filter(
            UsageLog.user_id == current_user.id,
            UsageLog.action == "question",
            UsageLog.created_at >= thirty_days_ago,
        )
        .group_by(func.date(UsageLog.created_at))
        .order_by(func.date(UsageLog.created_at))
        .all()
    )
    daily_trend = [{"date": str(row.day), "queries": row.count} for row in daily_rows]

    # ── Top documents by query count ─────────────────────────
    question_logs = (
        db.query(UsageLog.extra_data)
        .filter(
            UsageLog.user_id == current_user.id,
            UsageLog.action == "question",
        )
        .all()
    )

    doc_counts: dict[str, int] = {}
    for (extra_raw,) in question_logs:
        if not extra_raw:
            continue
        try:
            data = json.loads(extra_raw)
        except (json.JSONDecodeError, TypeError):
            continue
        doc_id = data.get("document_id")
        if doc_id:
            doc_counts[doc_id] = doc_counts.get(doc_id, 0) + 1

    sorted_doc_ids = sorted(doc_counts, key=doc_counts.get, reverse=True)[:5]
    docs_by_id = {}
    if sorted_doc_ids:
        docs = (
            db.query(Document)
            .filter(Document.user_id == current_user.id, Document.id.in_(sorted_doc_ids))
            .all()
        )
        docs_by_id = {d.id: d.filename for d in docs}

    top_documents = [
        {
            "document_id": doc_id,
            "filename": docs_by_id.get(doc_id, "Unknown"),
            "query_count": doc_counts[doc_id],
        }
        for doc_id in sorted_doc_ids
    ]

    return {
        "monthly": {
            "queries": monthly_queries,
            "uploads": monthly_uploads,
            "month": month_start.strftime("%B %Y"),
        },
        "all_time": {
            "queries": total_queries,
            "documents": total_documents,
        },
        "daily_trend": daily_trend,
        "top_documents": top_documents,
    }


# ── Health ─────────────────────────────────────────────────
@app.get("/health")
def health():
    return {"status": "ok"}
