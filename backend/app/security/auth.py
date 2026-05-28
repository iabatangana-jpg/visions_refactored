"""
Visions Talents — Security Module
===================================
Handles: JWT auth, password hashing, rate limiting,
input sanitisation, CSRF protection, account lockout.

All security-sensitive operations go through this module.
Nothing else should import passlib, jose, or handle tokens directly.
"""

import os
import re
import time
import hashlib
import secrets
import logging
from datetime import datetime, timedelta
from typing import Optional, Dict
from collections import defaultdict

import bcrypt as _bcrypt_lib
from jose import JWTError, jwt
from fastapi import HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer

logger = logging.getLogger(__name__)


# ── Configuration (from environment — never hardcoded) ────────────────────────

SECRET_KEY            = os.environ["SECRET_KEY"]          # Raises if missing — intentional
ALGORITHM             = "HS256"
ACCESS_TOKEN_EXPIRE   = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
REFRESH_TOKEN_EXPIRE  = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS",   "30"))

MAX_LOGIN_ATTEMPTS    = int(os.getenv("MAX_LOGIN_ATTEMPTS",     "5"))
LOCKOUT_DURATION_SECS = int(os.getenv("LOCKOUT_DURATION_SECS",  "900"))   # 15 minutes
RATE_LIMIT_WINDOW     = int(os.getenv("RATE_LIMIT_WINDOW_SECS", "60"))
RATE_LIMIT_MAX        = int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "30"))   # per window


# ── Password hashing ──────────────────────────────────────────────────────────

def hash_password(plain: str) -> str:
    """Hash a plaintext password using bcrypt. Returns bcrypt hash."""
    salt = _bcrypt_lib.gensalt(rounds=12)
    return _bcrypt_lib.hashpw(plain.encode('utf-8'), salt).decode('utf-8')

def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    try:
        return _bcrypt_lib.checkpw(plain.encode('utf-8'), hashed.encode('utf-8'))
    except Exception:
        return False

def validate_password_strength(password: str) -> list[str]:
    """
    Returns a list of validation errors.
    Empty list means the password is acceptable.
    """
    errors = []
    if len(password) < 8:
        errors.append("Password must be at least 8 characters")
    if not re.search(r"[A-Z]", password):
        errors.append("Password must contain at least one uppercase letter")
    if not re.search(r"[0-9]", password):
        errors.append("Password must contain at least one number")
    if not re.search(r"[^A-Za-z0-9]", password):
        errors.append("Password must contain at least one special character")
    return errors


# ── JWT tokens ────────────────────────────────────────────────────────────────

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

def create_access_token(
    employer_id: int,
    email: str,
    role: str = "employer",
    expires_minutes: Optional[int] = None,
) -> str:
    """Create a signed JWT access token."""
    expire = datetime.utcnow() + timedelta(
        minutes=expires_minutes or ACCESS_TOKEN_EXPIRE
    )
    payload = {
        "sub":  str(employer_id),
        "email": email,
        "role": role,
        "exp":  expire,
        "iat":  datetime.utcnow(),
        "jti":  secrets.token_hex(16),     # unique token ID for revocation
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def create_refresh_token(employer_id: int) -> str:
    """Create a long-lived refresh token."""
    expire = datetime.utcnow() + timedelta(days=REFRESH_TOKEN_EXPIRE)
    payload = {
        "sub":   str(employer_id),
        "type":  "refresh",
        "exp":   expire,
        "jti":   secrets.token_hex(16),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def decode_token(token: str) -> dict:
    """
    Decode and validate a JWT token.
    Raises HTTPException 401 on any validation failure.
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        employer_id = payload.get("sub")
        if not employer_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token: missing subject",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return payload
    except JWTError as e:
        logger.warning("JWT validation failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token is invalid or has expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

def create_password_reset_token(email: str) -> str:
    """Create a 30-minute token for password reset emails."""
    expire = datetime.utcnow() + timedelta(minutes=30)
    payload = {
        "sub":   email,
        "type":  "password_reset",
        "exp":   expire,
        "jti":   secrets.token_hex(16),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def verify_password_reset_token(token: str) -> str:
    """Returns email if token is valid. Raises HTTPException otherwise."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("type") != "password_reset":
            raise HTTPException(status_code=400, detail="Invalid reset token type")
        return payload["sub"]
    except JWTError:
        raise HTTPException(status_code=400, detail="Reset link is invalid or has expired")


# ── Account lockout (in-memory, replace with Redis in production) ─────────────

_login_attempts: Dict[str, list] = defaultdict(list)
_locked_until:   Dict[str, float] = {}

def check_account_lockout(identifier: str) -> None:
    """
    Check if an account/IP is locked out.
    Raises HTTPException 429 if locked.
    identifier: email address or IP address
    """
    now = time.time()

    # Check active lockout
    locked_until = _locked_until.get(identifier)
    if locked_until and now < locked_until:
        remaining = int(locked_until - now)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Account temporarily locked. Try again in {remaining} seconds.",
            headers={"Retry-After": str(remaining)},
        )

    # Clean expired lockout
    if locked_until and now >= locked_until:
        del _locked_until[identifier]
        _login_attempts[identifier] = []

def record_failed_login(identifier: str) -> None:
    """Record a failed login attempt. Lock account if threshold exceeded."""
    now = time.time()
    window_start = now - LOCKOUT_DURATION_SECS
    attempts = [t for t in _login_attempts[identifier] if t > window_start]
    attempts.append(now)
    _login_attempts[identifier] = attempts

    if len(attempts) >= MAX_LOGIN_ATTEMPTS:
        _locked_until[identifier] = now + LOCKOUT_DURATION_SECS
        logger.warning(
            "Account locked after %d failed attempts: %s",
            len(attempts), _mask_identifier(identifier)
        )

def record_successful_login(identifier: str) -> None:
    """Clear failed login history on successful authentication."""
    _login_attempts.pop(identifier, None)
    _locked_until.pop(identifier, None)

def _mask_identifier(identifier: str) -> str:
    """Mask email/IP for safe logging."""
    if "@" in identifier:
        parts = identifier.split("@")
        return parts[0][:2] + "***@" + parts[1]
    return identifier[:3] + "***"


# ── Rate limiting (Redis-backed with in-memory fallback) ─────────────────────
# Uses Redis INCR + EXPIRE for atomic sliding window counts.
# Falls back to in-memory if Redis is unavailable (dev mode).

_rate_limit_store: Dict[str, list] = defaultdict(list)   # fallback only
_redis_client = None

def _get_redis():
    """Lazy Redis connection — returns None if unavailable."""
    global _redis_client
    if _redis_client is not None:
        return _redis_client
    try:
        import redis as redis_lib
        _redis_client = redis_lib.from_url(
            os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        _redis_client.ping()
        return _redis_client
    except Exception:
        return None

def check_rate_limit(identifier: str, endpoint: str = "") -> None:
    """
    Sliding window rate limiter — Redis-backed, in-memory fallback.
    identifier: IP address or employer_id
    Raises HTTPException 429 if limit exceeded.
    """
    key = f"rl:{identifier}:{endpoint}"
    r   = _get_redis()

    if r:
        try:
            pipe = r.pipeline()
            pipe.incr(key)
            pipe.expire(key, RATE_LIMIT_WINDOW)
            count, _ = pipe.execute()
            if count > RATE_LIMIT_MAX:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many requests. Maximum {RATE_LIMIT_MAX} per {RATE_LIMIT_WINDOW}s.",
                    headers={"Retry-After": str(RATE_LIMIT_WINDOW)},
                )
            return
        except HTTPException:
            raise
        except Exception:
            pass  # Redis unavailable — fall through to in-memory

    # In-memory fallback
    now          = time.time()
    window_start = now - RATE_LIMIT_WINDOW
    _rate_limit_store[key] = [t for t in _rate_limit_store[key] if t > window_start]
    if len(_rate_limit_store[key]) >= RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many requests. Maximum {RATE_LIMIT_MAX} per {RATE_LIMIT_WINDOW}s.",
            headers={"Retry-After": str(RATE_LIMIT_WINDOW)},
        )
    _rate_limit_store[key].append(now)


def get_client_ip(request: Request) -> str:
    """Extract real client IP, respecting X-Forwarded-For from Nginx."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ── Input sanitisation ────────────────────────────────────────────────────────

# Allowed characters for different field types
_PHONE_RE    = re.compile(r"^\+?[0-9\s\-()]{7,20}$")
_RSSB_RE     = re.compile(r"^[0-9]{7,9}[A-Z]?$")
_NID_RE      = re.compile(r"^[0-9A-Z]{10,20}$")
_NAME_RE     = re.compile(r"^[A-Za-zÀ-ÿ\s'\-\.]{1,100}$")
_EMAIL_RE    = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

def sanitise_phone(value: str) -> str:
    """Validate and normalise a phone number. Raises ValueError on failure."""
    cleaned = re.sub(r"\s", "", str(value).strip())
    if not _PHONE_RE.match(cleaned):
        raise ValueError(f"Invalid phone number format: {value[:20]}")
    return cleaned

def sanitise_rssb(value: str) -> str:
    """Validate RSSB number format."""
    cleaned = str(value).strip().upper()
    if not _RSSB_RE.match(cleaned):
        raise ValueError(f"Invalid RSSB number format. Expected 7-9 digits optionally followed by a letter.")
    return cleaned

def sanitise_nid(value: str) -> str:
    """Validate NID or passport number."""
    cleaned = str(value).strip().upper()
    if not _NID_RE.match(cleaned):
        raise ValueError(f"Invalid NID/passport format.")
    return cleaned

def sanitise_name(value: str) -> str:
    """Sanitise a person's name — letters, spaces, hyphens, apostrophes only."""
    cleaned = str(value).strip()
    if not _NAME_RE.match(cleaned):
        raise ValueError(f"Name contains invalid characters.")
    return cleaned

def sanitise_amount(value, field_name: str = "amount") -> int:
    """Validate and convert a monetary amount to integer RWF."""
    try:
        amount = int(float(str(value)))
    except (ValueError, TypeError):
        raise ValueError(f"Invalid amount for {field_name}: must be a number")
    if amount < 0:
        raise ValueError(f"{field_name} cannot be negative")
    if amount > 100_000_000:
        raise ValueError(f"{field_name} seems unreasonably large ({amount:,} RWF)")
    return amount

def sanitise_enum(value: str, allowed: list[str], field_name: str = "value") -> str:
    """Ensure a value is one of the allowed options."""
    if value not in allowed:
        raise ValueError(
            f"Invalid {field_name} '{value}'. Must be one of: {', '.join(allowed)}"
        )
    return value


# ── CSRF protection ───────────────────────────────────────────────────────────

CSRF_HEADER = "X-CSRF-Token"
CSRF_COOKIE = "csrf_token"

def generate_csrf_token() -> str:
    """Generate a cryptographically secure CSRF token."""
    return secrets.token_urlsafe(32)

def verify_csrf_token(request: Request) -> None:
    """
    Verify CSRF token for state-changing requests (POST, PUT, DELETE, PATCH).
    Token must be present in both the cookie and the request header.
    Raises HTTPException 403 if missing or mismatched.
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return  # Safe methods don't need CSRF protection

    cookie_token  = request.cookies.get(CSRF_COOKIE)
    header_token  = request.headers.get(CSRF_HEADER)

    if not cookie_token or not header_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token missing. Ensure your request includes the X-CSRF-Token header.",
        )

    # Use constant-time comparison to prevent timing attacks
    if not secrets.compare_digest(cookie_token, header_token):
        logger.warning("CSRF token mismatch from %s", get_client_ip(request))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token invalid.",
        )


# ── Security headers (apply via middleware) ───────────────────────────────────

SECURITY_HEADERS = {
    "X-Content-Type-Options":    "nosniff",
    "X-Frame-Options":           "DENY",
    "X-XSS-Protection":          "1; mode=block",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "Referrer-Policy":           "strict-origin-when-cross-origin",
    "Permissions-Policy":        "geolocation=(), microphone=(), camera=()",
    "Content-Security-Policy":   (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://fonts.gstatic.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self';"
    ),
}


# ── Sensitive data masking (for logs and API responses) ───────────────────────

def mask_tin(tin: str) -> str:
    """Return masked TIN for display: show first 3 chars only."""
    if not tin:
        return ""
    return tin[:3] + "•" * max(0, len(tin) - 3)

def mask_rssb(rssb: str) -> str:
    """Return masked RSSB number."""
    if not rssb:
        return ""
    return rssb[:2] + "•" * max(0, len(rssb) - 2)

def mask_nid(nid: str) -> str:
    """Return masked NID for display in profile views."""
    if not nid:
        return ""
    return nid[:3] + "•" * max(0, len(nid) - 6) + nid[-3:]
