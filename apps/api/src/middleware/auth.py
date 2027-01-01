from typing import Optional
from uuid import UUID

from fastapi import Security, HTTPException, status, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.security import OAuth2
from fastapi.security.oauth2 import OAuthFlowsModel
try:
    from fastapi.security.oauth2 import OAuthFlowClientCredentials  # type: ignore[attr-defined]
except ImportError:
    from fastapi.openapi.models import OAuthFlowClientCredentials  # type: ignore[assignment, attr-defined]
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import Role, User
from ..models.database import get_db
from ..services import client_versions
from ..services import auth_cache_stats
from ..services.auth_cache import auth_cache_key, current_global_epoch, get_cached_user, get_shared_user, remember_user
from ..utils import decode_access_token, is_searchable_text, secrets_match
from ..config import settings
from .access import DEMO_EMAIL, Principal, Requirement, can_access, guard
import logging

# OAuth2 Client Credentials for Swagger UI

logger = logging.getLogger(__name__)

oauth2_scheme = OAuth2(
    flows=OAuthFlowsModel(
        clientCredentials=OAuthFlowClientCredentials(
            tokenUrl="/api/accounts/token",
            scopes={}
        )
    ),
    scheme_name="OAuth2ClientCredentials",
    description="Use your client_id and client_secret to authenticate",
    auto_error=False
)

# HTTP Bearer for direct API access (fallback)
bearer_scheme = HTTPBearer(auto_error=False)


def _capture_client(request: Request, user: User) -> None:
    """MED-249: note la version du client (User-Agent), best-effort, sans SQL ni attente dans la requête."""
    try:
        if settings.CLIENT_MODE:  # base SQLite du client local : table jamais écrite (MED-194), pas de capture
            return
        client_versions.capture_client_version(request, user)
    except Exception:  # jamais d'effet sur l'authentification
        logger.debug("[AUTH] capture de version client ignorée", exc_info=True)


def _cacheable(request: Request) -> bool:
    """MED-216: the auth cache serves reads only (the gateway bursts are GETs)."""
    return request.method in ("GET", "HEAD")


def _session_is_idle(db: AsyncSession) -> bool:
    """True when the request session holds neither a transaction nor a pending write (MED-240)."""
    return not db.in_transaction() and not (db.new or db.dirty or db.deleted)


async def _release_auth_transaction(db: AsyncSession, owned: bool) -> None:
    """MED-240: end the read transaction opened by the auth lookup, returning the PG connection to the pool before
    the Valkey waits (auth cache, quota) that follow. Burst bench of 14/12: authenticated routes waited 6 to 8 s
    for a pooled connection held `idle in transaction`. Only a transaction the lookup opened itself is ended:
    `owned` is read BEFORE the SELECT, whose autoflush would hide a caller's pending write.
    expire_on_commit=False keeps the user usable."""
    if owned and db.in_transaction():
        await db.commit()


async def _active_user_by_client_secret(db: AsyncSession, token: str, use_cache: bool = True) -> Optional[User]:
    """Return the active user owning this client_secret, or None.

    MED-156: the secret used to be compared against every active user (all rows loaded on each
    API-key request), which blocked the event loop during the clients' synchronized bursts until
    the liveness probe on /ping timed out. The indexed lookup loads at most one row; the
    constant-time comparison on that row is kept as a guard (database collation, padding).

    MED-216, MED-240: GET and HEAD try the in-process cache (5 s), then the copy shared by all
    workers and pods in Valkey (services.auth_cache), both checked against the user's epoch; a hit
    skips the SQL lookup and the PostgreSQL connection, and is attached to this session without SQL.
    Writes (use_cache=False: any method but GET/HEAD) always read the row: a route that modifies the
    user from a cached copy could write back stale columns (sharing with admins, password).
    """
    if not is_searchable_text(token):  # MED-287: no generated secret holds a NUL, and PostgreSQL raises on it
        return None
    started = auth_cache_stats.start()  # MED-240 step 16: outcome counters, no Valkey access on this path
    key = auth_cache_key(token)
    cached = await get_cached_user(key) if use_cache else None
    outcome = "hit_local"
    valkey_answered = True
    if use_cache and cached is None:
        cached, valkey_answered = await get_shared_user(token)
        outcome = "hit_shared"
    if cached is not None:
        merged = await db.merge(cached, load=False)
        auth_cache_stats.record(outcome, started)
        return merged
    # Before the lookup (see remember_user); Valkey already failed on this request: no second wait, no cache
    global_epoch = await current_global_epoch() if valkey_answered else None
    owned = _session_is_idle(db)
    result = await db.execute(
        select(User).where(User.client_secret == token, User.is_active == True).limit(1)  # noqa: E712
    )
    user = result.scalars().first()
    await _release_auth_transaction(db, owned)
    if user is not None and secrets_match(user.client_secret, token):
        await remember_user(key, user, global_epoch)
        auth_cache_stats.record("sql_found", started, write=not use_cache)
        return user
    auth_cache_stats.record("sql_none", started, write=not use_cache)
    return None


async def get_current_user(
    request: Request,
    oauth_token: Optional[str] = Security(oauth2_scheme),
    bearer_token: Optional[HTTPAuthorizationCredentials] = Security(bearer_scheme),
    db: AsyncSession = Depends(get_db, scope="function")
) -> User:
    """Get current authenticated user from JWT token (cookie or header) or API key"""
    # Priority order: httpOnly cookie > Bearer header > OAuth2 token
    token = None
    # MED-249: only a token from the Authorization header is a client tool (HomeAssistant & co log in by
    # POST /accounts/token then send the JWT as Bearer); the httpOnly cookie is the web app's browser session.
    from_header = False

    # CLIENT MODE: Auto-authenticate as local user (no token required)
    if settings.CLIENT_MODE:
        from ..services.client_auth import get_or_create_local_user
        local_user = await get_or_create_local_user(db)
        logger.debug(f"[AUTH] Client mode: auto-authenticated as {local_user.id}")
        return local_user

    # 1. Try httpOnly cookie first (most secure for browser clients)
    cookie_token = request.cookies.get("access_token")
    if cookie_token:
        token = cookie_token
        logger.debug("[AUTH] Token from httpOnly cookie")

    # 2. Fallback to Bearer header (for API clients)
    if not token and bearer_token:
        token = bearer_token.credentials
        from_header = True
        logger.debug("[AUTH] Token from Bearer header")

    # 3. Fallback to OAuth2 token
    if not token and oauth_token:
        token = oauth_token
        from_header = True
        logger.debug("[AUTH] Token from OAuth2 scheme")

    if not token:
        logger.warning("[AUTH] No token provided")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    # Try JWT token first
    payload = decode_access_token(token)
    if payload:
        user_id = payload.get("sub")
        logger.debug(f"[AUTH] JWT token decoded, user_id: {user_id}")
        if user_id:
            owned = _session_is_idle(db)
            result = await db.execute(select(User).where(User.id == user_id))
            user = result.scalar_one_or_none()
            await _release_auth_transaction(db, owned)
            if user:
                logger.debug(f"[AUTH] User found: {user.id}, is_active: {user.is_active}, email_verified: {user.email_verified}")
                if user.is_active:
                    if settings.REQUIRE_EMAIL_VERIFICATION and not user.email_verified:
                        logger.debug("[AUTH] Email verification required but not verified")
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Email not verified. Please check your email for verification link.",
                        )
                    logger.debug("[AUTH] User authenticated successfully")
                    if from_header:
                        _capture_client(request, user)
                    return user
                else:
                    logger.debug("[AUTH] User is inactive")
            else:
                logger.error("[AUTH] User not found in database")

    # Try API key (client_secret)
    logger.debug("[AUTH] Trying API key authentication")
    user = await _active_user_by_client_secret(db, token, use_cache=_cacheable(request))
    if user:
        if settings.REQUIRE_EMAIL_VERIFICATION and not user.email_verified:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Email not verified. Please check your email for verification link.",
            )
        _capture_client(request, user)
        return user

    logger.error("[AUTH] Authentication failed")
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication credentials")


async def get_current_user_optional(
    request: Request,
    db: AsyncSession,
) -> Optional[User]:
    """Get current user if authenticated, return None otherwise (no exception raised).

    Used for endpoints that can work with or without authentication.
    Also checks for token in query params or cookies for OAuth callbacks.
    """
    # Try to get token from Authorization header
    auth_header = request.headers.get("Authorization")
    token = None

    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header[7:]
    # MED-249: a JWT is a client tool only when it comes from the Authorization header (not the OAuth
    # callback query param, not the browser cookie)
    from_header = bool(token)

    # Try to get token from query params (for OAuth callbacks)
    if not token:
        token = request.query_params.get("access_token")

    # Try to get token from cookies
    if not token:
        token = request.cookies.get("access_token")

    if not token:
        return None

    # Try JWT token
    payload = decode_access_token(token)
    if payload:
        user_id = payload.get("sub")
        if user_id:
            owned = _session_is_idle(db)
            result = await db.execute(select(User).where(User.id == user_id))
            user = result.scalar_one_or_none()
            await _release_auth_transaction(db, owned)
            if user and user.is_active:
                if from_header:
                    _capture_client(request, user)
                return user

    # Try API key (client_secret)
    user = await _active_user_by_client_secret(db, token, use_cache=_cacheable(request))
    if user is not None:
        _capture_client(request, user)
    return user


def is_demo_user(user: User) -> bool:
    """Check if the user is a demo account"""
    return user.email == DEMO_EMAIL


@guard(Requirement("not_demo"))
async def require_not_demo(current_user: User = Depends(get_current_user)) -> User:
    """
    Middleware that blocks demo accounts from performing write operations.
    Use this dependency on any endpoint that modifies data.
    """
    if not can_access(Principal.from_user(current_user), Requirement("not_demo")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Le compte de démonstration est en lecture seule"
        )
    return current_user


async def get_role_name(user: User, db: AsyncSession) -> str | None:
    """Nom du rôle du compte, None sans requête s'il n'en a pas.

    L'authentification ne charge pas la relation User.role : la lire ici lèverait MissingGreenlet
    (MED-307). role_id, lui, est toujours présent, copies du cache d'authentification comprises.
    """
    if not user.role_id:
        return None
    name: str | None = await db.scalar(select(Role.name).where(Role.id == user.role_id))
    return name


def _loggable_user_id(value: str) -> str:
    """Identifiant reçu d'un client, bon à journaliser : l'en-tête peut contenir n'importe quoi, dont une adresse."""
    try:
        return str(UUID(value))
    except ValueError:
        return "(malformed id)"


async def get_impersonation_context(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function")
) -> Optional[User]:
    """
    Get the user being impersonated if admin is accessing shared data.

    Returns:
        - The impersonated user (for getting their client_secret) if:
          1. Current user is admin (is_admin, role admin or ADMIN_EMAILS)
          2. X-Impersonate-User-Id header is present
          3. Target user has enabled admin_data_sharing
        - None otherwise (use current_user's client_secret)

    This is used to properly decrypt cached data that was encrypted
    with the data owner's client_secret.
    """
    impersonate_user_id = request.headers.get("X-Impersonate-User-Id")

    if not impersonate_user_id:
        return None

    # Check if current user is admin. ADMIN_EMAILS compte aussi (MED-112) : c'est lui qui ouvre
    # /admin/shared-pdls, sans quoi la liste serait lisible mais chaque appel au nom d'un
    # propriétaire retomberait silencieusement sur le compte de l'admin.
    # Le rôle vient en dernier : c'est le seul contrôle qui interroge la base.
    is_admin = (
        current_user.is_admin
        or settings.is_admin(current_user.email)
        or await get_role_name(current_user, db) == "admin"
    )
    if not is_admin:
        logger.warning(f"[IMPERSONATION] Non-admin user {current_user.id} tried to impersonate {_loggable_user_id(impersonate_user_id)}")
        return None

    # Get the target user
    result = await db.execute(select(User).where(User.id == impersonate_user_id))
    target_user = result.scalar_one_or_none()

    if not target_user:
        logger.warning(f"[IMPERSONATION] Admin {current_user.id} tried to impersonate non-existent user {_loggable_user_id(impersonate_user_id)}")
        return None

    # Check if target user has enabled data sharing
    if not target_user.admin_data_sharing:
        logger.warning(f"[IMPERSONATION] Admin {current_user.id} tried to impersonate user {target_user.id} who has not enabled data sharing")
        return None

    logger.info(f"[IMPERSONATION] Admin {current_user.id} impersonating user {target_user.id}")
    return target_user


def get_encryption_key(current_user: User, impersonated_user: Optional[User]) -> str:
    """
    Get the encryption key (client_secret) to use for cache operations.

    Uses the impersonated user's key if impersonation is active,
    otherwise uses the current user's key.
    """
    if impersonated_user:
        return impersonated_user.client_secret
    return current_user.client_secret
