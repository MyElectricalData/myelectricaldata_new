import secrets
import bcrypt
from datetime import datetime, timedelta, UTC
from typing import Optional, Any, cast
from jose import JWTError, jwt
from ..config import settings


# bcrypt ignores what follows; bcrypt >= 5 raises ValueError beyond it instead of truncating
PASSWORD_MAX_BYTES = 72


def secrets_match(expected: str, received: str) -> bool:
    """Compare two secrets in constant time, whatever characters the client sent.

    MED-287: compare_digest raises TypeError on a non-ASCII str, hence the bytes. The received value is
    not cleaned: a badly pasted secret stays refused. surrogatepass: a lone surrogate must not raise.
    """
    return secrets.compare_digest(expected.encode("utf-8", "surrogatepass"), received.encode("utf-8", "surrogatepass"))


def is_searchable_text(value: str) -> bool:
    """False when PostgreSQL would reject the value (NUL, lone surrogate): it cannot match any row.

    MED-287: check it before the query, whose error would carry the received value into the logs.
    """
    return "\0" not in value and not has_lone_surrogate(value)


def has_lone_surrogate(value: str) -> bool:
    """True when the value cannot be encoded in UTF-8 (JSON accepts an isolated \\ud800)"""
    return any("\ud800" <= char <= "\udfff" for char in value)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against a hash.

    Truncated here only: accounts created with bcrypt < 5 and a longer password can still log in (MED-287).
    """
    received = plain_password.encode("utf-8", "surrogatepass")[:PASSWORD_MAX_BYTES]
    return bcrypt.checkpw(received, hashed_password.encode('utf-8'))


def get_password_hash(password: str) -> str:
    """Hash a password, never truncated: callers refuse more than PASSWORD_MAX_BYTES beforehand"""
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """Create JWT access token"""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return cast(str, encoded_jwt)


def decode_access_token(token: str) -> dict[Any, Any] | None:
    """Decode JWT access token"""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return cast(dict[Any, Any], payload)
    except JWTError:
        return None


def generate_client_id() -> str:
    """Generate a unique client_id"""
    return f"cli_{secrets.token_urlsafe(32)}"


def generate_client_secret() -> str:
    """Generate a secure client_secret"""
    return secrets.token_urlsafe(64)


def generate_api_key() -> str:
    """Generate API key for authentication"""
    return secrets.token_urlsafe(48)
