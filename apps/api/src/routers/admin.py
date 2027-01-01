from fastapi import APIRouter, Body, Depends, Request, HTTPException, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, func, and_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from datetime import datetime, timedelta, UTC
import logging
import json
import asyncio
import secrets
from typing import Annotated, Optional, List, Any
from ..models import User, PDL, EnergyProvider, EnergyOffer, Role, UserClientVersion
from ..models.database import get_db
from ..middleware import require_admin, require_admin_flag, require_permission
from ..schemas import AdminUserCreate, APIResponse, ErrorDetail
from ..services import rate_limiter, cache_service, email_service
from ..services.auth_cache import invalidate_user_auth
from ..services.cache import SCAN_COUNT
from ..services.price_update_service import INTERNAL_ERROR, PriceUpdateService
from ..services.ecowatt_forecast_cache import invalidate_forecast_cache
from ..services.offer_list_cache import invalidate_offers_cache
from ..services.password_link import send_password_link
from ..utils import generate_client_id, generate_client_secret, get_password_hash, is_searchable_text
from ..config import settings
from ..config.version import APP_VERSION
from ..services.client_version_history import RETENTION_DAYS as CLIENT_HISTORY_DAYS, history as client_versions_history
from ..services.client_versions import is_ambiguous, is_comparable, is_up_to_date, version_sort_key
from ..logging_config import LOG_LEVELS, log_list_key
from ..adapters.enedis_format import as_point, contract_v5_to_2026, extract_points
import redis.asyncio as redis

logger = logging.getLogger(__name__)

# Mutex pour bloquer les synchronisations simultanées de fournisseurs
_scraper_lock = asyncio.Lock()
_scraper_status: dict = {
    "running": False,
    "provider": None,
    "started_at": None,
    "current_step": None,
    "steps": [],
    "progress": 0
}

# Cache pour les offres scrapées (évite de re-scraper entre preview et refresh)
# TTL de 5 minutes - les offres scrapées sont réutilisées si le refresh est fait rapidement
SCRAPED_OFFERS_CACHE_TTL = 300  # 5 minutes


async def _get_redis_client() -> redis.Redis:  # type: ignore[return-value]
    """Get Redis client"""
    return await redis.from_url(settings.REDIS_URL, encoding="utf-8", decode_responses=True)  # type: ignore[no-any-return]


def _scraped_offers_key(provider: str) -> str:
    # Numéro de la forme de l'entrée : un pod d'une autre version ne doit ni la lire ni la fournir (MED-282, MED-283)
    return f"scraped_offers:v4:{provider}"


async def _cache_scraped_offers(provider: str, reading: dict[str, Any]) -> None:
    """Cache la lecture des tarifs (offres et éléments non lus) pour éviter un double scraping"""
    try:
        client = await _get_redis_client()
        await client.setex(_scraped_offers_key(provider), SCRAPED_OFFERS_CACHE_TTL, json.dumps(reading))
        await client.close()
        logger.info(f"Cached {len(reading['offers'])} scraped offers for {provider} (TTL: {SCRAPED_OFFERS_CACHE_TTL}s)")
    except Exception as e:
        logger.error(f"Failed to cache offers for {provider}: {e}")


async def _get_cached_offers(provider: str) -> dict[str, Any] | None:
    """Récupère la lecture des tarifs du cache si disponible"""
    try:
        client = await _get_redis_client()
        cached = await client.get(_scraped_offers_key(provider))
        await client.close()
        if cached:
            reading: dict[str, Any] = json.loads(cached)
            logger.info(f"Found {len(reading['offers'])} cached offers for {provider}")
            return reading
    except Exception as e:
        logger.error(f"Failed to get cached offers for {provider}: {e}")
    return None


async def _clear_cached_offers(provider: str) -> None:
    """Supprime les offres scrapées du cache après utilisation"""
    try:
        client = await _get_redis_client()
        await client.delete(_scraped_offers_key(provider))
        await client.close()
        logger.info(f"Cleared cached offers for {provider}")
    except Exception as e:
        logger.error(f"Failed to clear cached offers for {provider}: {e}")


def _update_scraper_progress(step: str, progress: int) -> None:
    """Update scraper progress status"""
    global _scraper_status
    _scraper_status["current_step"] = step
    _scraper_status["progress"] = progress
    if step not in _scraper_status["steps"]:
        _scraper_status["steps"].append(step)

router = APIRouter(prefix="/admin", tags=["Admin"])


def _utc_iso(value: datetime) -> str:
    """ISO 8601 en UTC ; SQLite relit des dates naïves (prises pour de l'UTC)."""
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)).isoformat()


async def _client_versions_stats(db: AsyncSession, days: Optional[int] = None) -> dict[str, Any]:
    """MED-249: répartition famille / version des clients vus, avec le repère « à jour » (APP_VERSION).

    `days` : seulement les lignes vues dans les `days` derniers jours (comptes dormants exclus) ; None = toutes.
    """
    query = select(UserClientVersion.family, UserClientVersion.version, func.count())
    if days is not None:
        query = query.where(UserClientVersion.last_seen >= datetime.now(UTC) - timedelta(days=days))
    rows = (await db.execute(query.group_by(UserClientVersion.family, UserClientVersion.version))).all()
    families: dict[str, list[tuple[str, int]]] = {}
    for family, version, count in rows:
        families.setdefault(family, []).append((version, count))
    result: list[dict[str, Any]] = []
    for family, versions in families.items():
        versions.sort(key=lambda v: version_sort_key(v[0]), reverse=True)  # la plus récente d'abord
        result.append({
            "family": family,
            "users": sum(count for _, count in versions),
            "versions": [
                {
                    "version": version,
                    "users": count,
                    "up_to_date": is_up_to_date(family, version, APP_VERSION),
                    "ambiguous": is_ambiguous(family, version),
                    "comparable": is_comparable(family),
                }
                for version, count in versions
            ],
        })
    result.sort(key=lambda f: (-int(f["users"]), str(f["family"])))
    return {"latest": APP_VERSION, "days": days, "families": result}


@router.get("/users", response_model=APIResponse)
async def list_users(
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """List all users with their statistics (requires users permission)"""

    # Get all users with their role
    result = await db.execute(
        select(User).options(selectinload(User.role)).order_by(User.created_at.desc())
    )
    users = result.scalars().all()

    # MED-249: clients seen per user, one query for the whole list
    clients_by_user: dict[str, list[dict[str, Any]]] = {}
    for row in (
        await db.execute(select(UserClientVersion).order_by(UserClientVersion.last_seen.desc(), UserClientVersion.family))
    ).scalars():
        clients_by_user.setdefault(row.user_id, []).append({
            "family": row.family,
            "version": row.version,
            "last_seen": _utc_iso(row.last_seen),
            "up_to_date": is_up_to_date(row.family, row.version, APP_VERSION),
            "ambiguous": is_ambiguous(row.family, row.version),
            "comparable": is_comparable(row.family),
        })

    users_data = []
    for user in users:
        # Get PDL count
        pdl_result = await db.execute(
            select(func.count()).select_from(PDL).where(PDL.user_id == user.id)
        )
        pdl_count = pdl_result.scalar()

        # Get usage stats
        usage_stats = await rate_limiter.get_usage_stats(user.id)

        users_data.append({
            "id": user.id,
            "email": user.email,
            "client_id": user.client_id,
            "is_active": user.is_active,
            "email_verified": user.email_verified,
            "debug_mode": user.debug_mode,
            "admin_data_sharing": user.admin_data_sharing,
            "admin_data_sharing_enabled_at": user.admin_data_sharing_enabled_at.isoformat() if user.admin_data_sharing_enabled_at else None,
            "created_at": user.created_at.isoformat(),
            "pdl_count": pdl_count,
            "usage_stats": usage_stats,
            "clients": clients_by_user.get(user.id, []),
            "role": {
                "id": user.role.id if user.role else None,
                "name": user.role.name if user.role else "visitor",
                "display_name": user.role.display_name if user.role else "Visiteur",
            } if user.role else {"id": None, "name": "visitor", "display_name": "Visiteur"}
        })

    return APIResponse(success=True, data={"users": users_data, "total": len(users_data)})


@router.post("/users/{user_id}/reset-quota", response_model=APIResponse)
async def reset_user_quota(
    user_id: str = Path(..., description="User ID (UUID)", openapi_examples={"user_uuid": {"summary": "User UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Reset a user's daily quota (admin only)"""

    # Check if user exists
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(success=False, error=ErrorDetail(code="USER_NOT_FOUND", message="User not found"))

    # Reset quota by deleting Redis keys
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    cached_key = f"rate_limit:{user_id}:cached:{today}"
    no_cache_key = f"rate_limit:{user_id}:no_cache:{today}"
    # Marqueurs du premier refus journalisé (MED-43) : après un reset, le prochain refus est de nouveau journalisé
    warned_keys = [f"rate_limit_warned:{user_id}:{cache_type}:{today}" for cache_type in ("cached", "no_cache")]

    if cache_service.redis_client:
        await cache_service.redis_client.delete(cached_key, no_cache_key, *warned_keys)

    return APIResponse(
        success=True,
        data={"message": f"Quota reset for user {user.email}", "user_id": user_id}
    )


@router.delete("/users/{user_id}/clear-cache", response_model=APIResponse)
async def clear_user_cache(
    user_id: str = Path(..., description="User ID (UUID)", openapi_examples={"user_uuid": {"summary": "User UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Clear ALL cached data for a user: consumption, production, daily, reading types (admin only)"""

    # Check if user exists
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(success=False, error=ErrorDetail(code="USER_NOT_FOUND", message="User not found"))

    # Get all PDLs for this user
    pdl_result = await db.execute(select(PDL).where(PDL.user_id == user_id))
    pdls = pdl_result.scalars().all()

    deleted_count = 0
    if cache_service.redis_client:
        # ALL cache types of every PDL, in ONE pass over the keyspace (MED-182)
        patterns = [
            pattern
            for pdl in pdls
            for pattern in (
                f"consumption:detail:{pdl.usage_point_id}:*",
                f"consumption:detail:daily:{pdl.usage_point_id}:*",
                f"consumption:daily:{pdl.usage_point_id}:*",
                f"consumption:reading_type:{pdl.usage_point_id}",
                f"consumption:max_power:{pdl.usage_point_id}:*",
                f"consumption:max_power_unit:{pdl.usage_point_id}",
                f"production:detail:{pdl.usage_point_id}:*",
                f"production:detail:daily:{pdl.usage_point_id}:*",
                f"production:daily:{pdl.usage_point_id}:*",
                f"production:reading_type:{pdl.usage_point_id}",
            )
        ]
        deleted_count = await cache_service.delete_patterns(patterns)

    return APIResponse(
        success=True,
        data={
            "message": f"Cache global vidé pour {user.email}",
            "user_id": user_id,
            "pdl_count": len(pdls),
            "deleted_keys": deleted_count
        }
    )


@router.delete("/users/{user_id}/clear-blacklist", response_model=APIResponse)
async def clear_user_blacklist(
    user_id: str = Path(..., description="User ID (UUID)", openapi_examples={"user_uuid": {"summary": "User UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Clear all blacklisted dates for a user (admin only)"""

    # Check if user exists
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(success=False, error=ErrorDetail(code="USER_NOT_FOUND", message="User not found"))

    # Get all PDLs for this user
    pdl_result = await db.execute(select(PDL).where(PDL.user_id == user_id))
    pdls = pdl_result.scalars().all()

    deleted_count = 0
    if cache_service.redis_client:
        # Blacklist and fail counters of every PDL, in ONE pass over the keyspace (MED-182)
        patterns = [
            f"enedis:{kind}:{pdl.usage_point_id}:*"
            for pdl in pdls
            for kind in ("blacklist", "fail")
        ]
        deleted_count = await cache_service.delete_patterns(patterns)

    return APIResponse(
        success=True,
        data={
            "message": f"Blacklist vidée pour {user.email}",
            "user_id": user_id,
            "pdl_count": len(pdls),
            "deleted_keys": deleted_count
        }
    )


@router.delete("/cache/consumption/clear-all", response_model=APIResponse)
async def clear_all_consumption_cache(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Clear ALL cached consumption data for all PDLs (admin only)"""

    # Get all PDLs
    pdl_result = await db.execute(select(PDL))
    pdls = pdl_result.scalars().all()

    deleted_count = 0
    if cache_service.redis_client:
        # Delete all consumption cache keys
        patterns = [
            "consumption:detail:*",
            "consumption:daily:*",
            "consumption:yearly:*",
            "consumption:max_power:*",
            "consumption:max_power_unit:*"
        ]

        # ONE pass over the keyspace for all patterns (MED-182)
        deleted_count = await cache_service.delete_patterns(patterns)
        logger.info(f"[CACHE] Deleted {deleted_count} keys matching {len(patterns)} patterns")

    return APIResponse(
        success=True,
        data={
            "message": "All consumption cache cleared",
            "total_pdls": len(pdls),
            "deleted_keys": deleted_count
        }
    )


@router.delete("/cache/production/clear-all", response_model=APIResponse)
async def clear_all_production_cache(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Clear ALL cached production data for all PDLs (admin only)"""

    # Get all PDLs
    pdl_result = await db.execute(select(PDL))
    pdls = pdl_result.scalars().all()

    deleted_count = 0
    if cache_service.redis_client:
        # Delete all production cache keys
        patterns = [
            "production:detail:*",
            "production:daily:*",
            "production:yearly:*"
        ]

        # ONE pass over the keyspace for all patterns (MED-182)
        deleted_count = await cache_service.delete_patterns(patterns)
        logger.info(f"[CACHE] Deleted {deleted_count} keys matching {len(patterns)} patterns")

    return APIResponse(
        success=True,
        data={
            "message": "All production cache cleared",
            "total_pdls": len(pdls),
            "deleted_keys": deleted_count
        }
    )


@router.delete("/cache/clear-all", response_model=APIResponse)
async def clear_all_cache(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Clear ALL cached data (consumption + production) for all PDLs (admin only)"""

    # Get all PDLs
    pdl_result = await db.execute(select(PDL))
    pdls = pdl_result.scalars().all()

    deleted_count = 0
    if cache_service.redis_client:
        # Delete all cache keys (consumption + production)
        patterns = [
            "consumption:detail:*",
            "consumption:daily:*",
            "consumption:yearly:*",
            "consumption:max_power:*",
            "consumption:max_power_unit:*",
            "production:detail:*",
            "production:daily:*",
            "production:yearly:*"
        ]

        # ONE pass over the keyspace for all patterns (MED-182)
        deleted_count = await cache_service.delete_patterns(patterns)
        logger.info(f"[CACHE] Deleted {deleted_count} keys matching {len(patterns)} patterns")

    return APIResponse(
        success=True,
        data={
            "message": "All cache cleared (consumption + production)",
            "total_pdls": len(pdls),
            "deleted_keys": deleted_count
        }
    )


@router.get("/users/stats", response_model=APIResponse)
async def get_user_stats(
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Get user statistics (requires users permission)"""

    # Total users
    total_result = await db.execute(select(func.count()).select_from(User))
    total_users = total_result.scalar()

    # Active users
    active_result = await db.execute(
        select(func.count()).select_from(User).where(User.is_active.is_(True))
    )
    active_users = active_result.scalar()

    # Verified users
    verified_result = await db.execute(
        select(func.count()).select_from(User).where(User.email_verified.is_(True))
    )
    verified_users = verified_result.scalar()

    # Admin count (users with admin role)
    from ..models import Role
    admin_result = await db.execute(
        select(func.count()).select_from(User).join(Role).where(Role.name == 'admin')
    )
    admin_count = admin_result.scalar()

    # Users created this month
    from datetime import datetime, UTC
    now = datetime.now(UTC)
    first_day = datetime(now.year, now.month, 1, tzinfo=UTC)
    month_result = await db.execute(
        select(func.count()).select_from(User).where(User.created_at >= first_day)
    )
    users_this_month = month_result.scalar()

    return APIResponse(
        success=True,
        data={
            "total_users": total_users,
            "active_users": active_users,
            "verified_users": verified_users,
            "admin_count": admin_count,
            "users_this_month": users_this_month
        }
    )


def _user_exists() -> APIResponse:
    return APIResponse(success=False, error=ErrorDetail(code="USER_EXISTS", message="User already exists"))


def _role_not_found() -> APIResponse:
    return APIResponse(success=False, error=ErrorDetail(code="ROLE_NOT_FOUND", message="Role not found"))


async def _email_taken(db: AsyncSession, email: str) -> bool:
    return await db.scalar(select(User.id).where(User.email == email)) is not None


async def _send_link_by_admin(db: AsyncSession, user: User, log_prefix: str) -> bool:
    """Envoyer au propriétaire du compte le lien pour choisir son mot de passe (MED-336)"""
    sent = await send_password_link(db, user, email_service.send_password_choice_email)
    if sent:
        logger.info(f"{log_prefix} Password link sent to user {user.id}")
    else:
        logger.warning(f"{log_prefix} Password link failed for user {user.id}")
    return sent


@router.post("/users", response_model=APIResponse)
async def create_user(
    user_data: AdminUserCreate,
    current_user: User = Depends(require_permission('users.edit')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Create a new user (requires users.edit permission).

    The owner chooses the password through the emailed link. `email_sent` is false when the email did not
    leave: the account exists, and POST /admin/users/{user_id}/reset-password sends a new link.
    """
    if await _email_taken(db, user_data.email):
        return _user_exists()

    role = None
    if user_data.role_id:
        if is_searchable_text(user_data.role_id):
            role = (await db.execute(select(Role).where(Role.id == user_data.role_id))).scalar_one_or_none()
        if role is None:
            return _role_not_found()

    new_user = User(
        email=user_data.email,
        # Vrai hash d'un secret jeté : personne ne le connaît, et /login sait le comparer (MED-336)
        hashed_password=get_password_hash(secrets.token_urlsafe(32)),
        client_id=generate_client_id(),
        client_secret=generate_client_secret(),
        # Seul le lien reçu à cette adresse ouvre le compte : il vaut vérification
        is_active=True,
        email_verified=True,
        role_id=role.id if role else None,
        is_admin=role is not None and role.name == "admin",  # aligné sur le rôle, comme roles.py
    )
    db.add(new_user)
    try:
        await db.commit()
    except IntegrityError:
        # Course : adresse prise, ou rôle supprimé, entre le contrôle et l'écriture
        await db.rollback()
        return _user_exists() if await _email_taken(db, user_data.email) else _role_not_found()

    email_sent = await _send_link_by_admin(db, new_user, "[ADMIN CREATE USER]")
    return APIResponse(
        success=True,
        data={"message": "User created", "user_id": new_user.id, "email_sent": email_sent}
    )


@router.post("/users/{user_id}/toggle-status", response_model=APIResponse)
async def toggle_user_status(
    user_id: str = Path(..., description="User ID (UUID)"),
    current_user: User = Depends(require_permission('users.edit')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Toggle user active status (requires users.edit permission)"""

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(success=False, error=ErrorDetail(code="USER_NOT_FOUND", message="User not found"))

    # Toggle status
    user.is_active = not user.is_active
    await db.commit()
    # MED-216 : le secret cesse tout de suite d'authentifier, dans tous les process et pods
    await invalidate_user_auth(user_id)

    return APIResponse(
        success=True,
        data={
            "message": f"User {'activated' if user.is_active else 'deactivated'}",
            "user_id": user_id,
            "is_active": user.is_active
        }
    )


@router.delete("/users/{user_id}", response_model=APIResponse)
async def delete_user(
    user_id: str = Path(..., description="User ID (UUID)"),
    current_user: User = Depends(require_permission('users.delete')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Delete a user (requires users.delete permission)"""

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(success=False, error=ErrorDetail(code="USER_NOT_FOUND", message="User not found"))

    # Prevent deleting yourself
    if user.id == current_user.id:
        return APIResponse(success=False, error=ErrorDetail(code="CANNOT_DELETE_SELF", message="Cannot delete your own account"))

    # Delete user (cascades will handle PDLs, etc.)
    await db.delete(user)
    await db.commit()
    # MED-216 : le secret cesse tout de suite d'authentifier, dans tous les process et pods
    await invalidate_user_auth(user_id)

    return APIResponse(
        success=True,
        data={
            "message": f"User deleted: {user.email}",
            "user_id": user_id
        }
    )


@router.post("/users/{user_id}/reset-password", response_model=APIResponse)
async def reset_user_password(
    user_id: str = Path(..., description="User ID (UUID)"),
    current_user: User = Depends(require_permission('users.edit')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Email the user a link to choose a new password (requires users.edit permission).

    The current password stays valid until the owner uses the link.
    """

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(success=False, error=ErrorDetail(code="USER_NOT_FOUND", message="User not found"))

    email_sent = await _send_link_by_admin(db, user, "[ADMIN RESET PASSWORD]")
    return APIResponse(
        success=True,
        data={
            "message": "Password link sent" if email_sent else "Password link not sent",
            "user_id": user_id,
            "email_sent": email_sent
        }
    )


@router.post("/users/{user_id}/toggle-debug", response_model=APIResponse)
async def toggle_user_debug_mode(
    user_id: str = Path(..., description="User ID (UUID)", openapi_examples={"user_uuid": {"summary": "User UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Toggle debug mode for a user (admin only)"""

    # Check if user exists
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(success=False, error=ErrorDetail(code="USER_NOT_FOUND", message="User not found"))

    # Toggle debug mode
    user.debug_mode = not user.debug_mode
    await db.commit()
    await invalidate_user_auth(user_id)

    return APIResponse(
        success=True,
        data={
            "message": f"Debug mode {'activated' if user.debug_mode else 'deactivated'} for user {user.email}",
            "user_id": user_id,
            "debug_mode": user.debug_mode
        }
    )


@router.get("/client-versions/history", response_model=APIResponse)
async def get_client_versions_history(
    current_user: User = Depends(require_permission('admin_dashboard')),
    db: AsyncSession = Depends(get_db, scope="function"),
    family: str = Query(..., min_length=1, max_length=64),
    days: Annotated[int, Query(ge=1, le=CLIENT_HISTORY_DAYS)] = 30,
) -> APIResponse:
    """MED-249: nombre de comptes vus par jour et par version, pour une famille d'outil (onglet Statistiques)."""
    return APIResponse(success=True, data=await client_versions_history(db, family, days))


@router.get("/stats", response_model=APIResponse)
async def get_global_stats(
    current_user: User = Depends(require_permission('admin_dashboard')),
    db: AsyncSession = Depends(get_db, scope="function"),
    # MED-249: fenêtre de la répartition des clients (onglet Statistiques) ; absent = tous les clients vus
    client_days: Annotated[Optional[int], Query(ge=1, le=365)] = None,
) -> APIResponse:
    """Get global platform statistics (requires admin_dashboard permission)"""

    # Total users
    user_count_result = await db.execute(select(func.count()).select_from(User))
    total_users = user_count_result.scalar()

    # Active users (email verified)
    active_users_result = await db.execute(
        select(func.count()).select_from(User).where(User.email_verified.is_(True))
    )
    active_users = active_users_result.scalar()

    # Total PDLs
    pdl_count_result = await db.execute(select(func.count()).select_from(PDL))
    total_pdls = pdl_count_result.scalar()

    # Define all API endpoints
    all_endpoints = [
        "/ping",
        "/",
        "/accounts/signup",
        "/accounts/login",
        "/accounts/verify-email",
        "/accounts/resend-verification",
        "/accounts/forgot-password",
        "/accounts/reset-password",
        "/accounts/token",
        "/accounts/me",
        "/accounts/update-password",
        "/accounts/regenerate-secret",
        "/pdl/",
        "/pdl/{pdl_id}",
        "/pdl/{pdl_id}/name",
        "/pdl/{pdl_id}/subscribed-power",
        "/pdl/{pdl_id}/offpeak-hours",
        "/oauth/authorize",
        "/oauth/verify-state",
        "/consumption/detail",
        "/consumption/daily",
        "/consumption/max-power",
        "/production/detail",
        "/production/daily",
        "/addresses",
        "/contract",
        "/admin/users",
        "/admin/users/{user_id}/reset-quota",
        "/admin/users/{user_id}/clear-cache",
        "/admin/stats",
        "/admin/tempo",
        "/admin/tempo/refresh",
        "/admin/contributions",
        "/admin/contributions/{contribution_id}",
        "/admin/contributions/{contribution_id}/approve",
        "/admin/contributions/{contribution_id}/reject",
        "/admin/energy-offers",
        "/admin/energy-offers/{offer_id}",
        "/admin/roles",
        "/admin/roles/{role_id}",
        "/admin/users/{user_id}/role",
        "/energy-offers/",
        "/energy-offers/{offer_id}",
        "/energy-offers/contribute",
        "/tempo/calendar",
        "/tempo/current",
        "/tempo/next",
        "/roles/",
    ]

    # Calculate total API calls today
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    total_cached_calls = 0
    total_no_cache_calls = 0
    endpoint_stats = {}
    user_stats = {}  # Track calls per user

    # Initialize all endpoints with 0
    for endpoint in all_endpoints:
        endpoint_stats[endpoint] = {"cached": 0, "no_cache": 0, "total": 0}

    if cache_service.redis_client:
        # Get all rate limit keys for today
        pattern = f"rate_limit:*:*:*:{today}"
        # Pages of SCAN_COUNT keys and one MGET per page, not one GET per key (MED-182)
        rate_keys: list[Any] = []
        async for key in cache_service.redis_client.scan_iter(match=pattern, count=SCAN_COUNT):
            rate_keys.append(key)
        values: list[Any] = []
        for start in range(0, len(rate_keys), SCAN_COUNT):
            values.extend(await cache_service.redis_client.mget(rate_keys[start:start + SCAN_COUNT]))
        for key, value in zip(rate_keys, values):
            if value:
                count = int(value)
                # Extract from key: rate_limit:user_id:endpoint:cache_type:date
                key_str = key.decode('utf-8') if isinstance(key, bytes) else key
                parts = key_str.split(':')
                if len(parts) >= 5:
                    user_id = parts[1]
                    endpoint = parts[2]
                    cache_type = parts[3]  # "cached" or "no_cache"

                    # Track per-endpoint stats
                    if endpoint not in endpoint_stats:
                        endpoint_stats[endpoint] = {"cached": 0, "no_cache": 0, "total": 0}

                    if cache_type == "cached":
                        total_cached_calls += count
                        endpoint_stats[endpoint]["cached"] += count
                    else:
                        total_no_cache_calls += count
                        endpoint_stats[endpoint]["no_cache"] += count

                    endpoint_stats[endpoint]["total"] += count

                    # Track per-user stats
                    if user_id not in user_stats:
                        user_stats[user_id] = {"cached": 0, "no_cache": 0, "total": 0}

                    if cache_type == "cached":
                        user_stats[user_id]["cached"] += count
                    else:
                        user_stats[user_id]["no_cache"] += count

                    user_stats[user_id]["total"] += count

    # Get top 20 users by total calls
    top_users = []
    if user_stats:
        # Get user details from DB
        sorted_user_ids = sorted(user_stats.items(), key=lambda x: x[1]["total"], reverse=True)[:20]

        for user_id, stats in sorted_user_ids:
            user_result = await db.execute(
                select(User).options(selectinload(User.role)).where(User.id == user_id)
            )
            user = user_result.scalar_one_or_none()

            if user:
                top_users.append({
                    "user_id": user.id,
                    "email": user.email,
                    "role": {
                        "name": user.role.name if user.role else "visitor",
                        "display_name": user.role.display_name if user.role else "Visiteur"
                    },
                    "cached_calls": stats["cached"],
                    "no_cache_calls": stats["no_cache"],
                    "total_calls": stats["total"]
                })

    return APIResponse(
        success=True,
        data={
            "total_users": total_users,
            "active_users": active_users,
            "total_pdls": total_pdls,
            "today_api_calls": {
                "cached": total_cached_calls,
                "no_cache": total_no_cache_calls,
                "total": total_cached_calls + total_no_cache_calls
            },
            "endpoint_stats": endpoint_stats,
            "top_users": top_users,
            "client_versions": await _client_versions_stats(db, client_days),
            "date": today
        }
    )


@router.post("/cache/ecowatt/refresh", response_model=APIResponse)
async def refresh_ecowatt_cache(
    request: Request,
    current_user: User = Depends(require_admin_flag),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Refresh EcoWatt cache with latest data from RTE
    """
    # Check rate limit
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, current_count, limit = await rate_limiter.increment_and_check(
        current_user.id, False, current_user.is_admin, endpoint_path
    )
    if not is_allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded: {current_count}/{limit} requests today"
        )

    # Import here to avoid circular import
    from ..services.rte import rte_service

    try:
        # Update EcoWatt cache
        updated_count = await rte_service.update_ecowatt_cache(db)
        await invalidate_forecast_cache()

        return APIResponse(
            success=True,
            data={"count": updated_count, "message": f"Cache EcoWatt mis à jour avec {updated_count} signaux"}
        )
    except Exception as e:
        logger.error(f"Error refreshing EcoWatt cache: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs", response_model=APIResponse)
async def get_logs(
    level: Optional[str] = Query(None, description="Filter by log level (info, warning, error, critical, debug)"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of logs to retrieve"),
    offset: int = Query(0, ge=0, description="Number of logs to skip"),
    current_user: User = Depends(require_permission('logs'))
) -> APIResponse:
    """Get application logs from Redis (requires logs permission)"""

    if not cache_service.redis_client:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="REDIS_NOT_AVAILABLE", message="Redis is not available")
        )

    try:
        levels = [level.lower()] if level else list(LOG_LEVELS)

        # One capped list per level, newest first: the top offset+limit of the merge
        # can only come from the top offset+limit of each list (no SCAN of the keyspace)
        pipe = cache_service.redis_client.pipeline(transaction=False)
        for lvl in levels:
            pipe.lrange(log_list_key(lvl), 0, offset + limit - 1)
            pipe.llen(log_list_key(lvl))
        results = await pipe.execute()

        entries: list[tuple[datetime, dict]] = []
        total = 0
        for i, lvl in enumerate(levels):
            raw_entries, length = results[2 * i], results[2 * i + 1]
            total += int(length or 0)
            for raw in raw_entries:
                try:
                    log_entry = json.loads(raw)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    logger.warning(f"Failed to decode log entry of level {lvl}")
                    continue
                entries.append((_log_sort_key(log_entry), log_entry))

        # Merge levels by timestamp, newest first (stable: same-instant lines keep their list order)
        entries.sort(key=lambda item: item[0], reverse=True)
        logs = [log_entry for _, log_entry in entries[offset:offset + limit]]

        return APIResponse(
            success=True,
            data={
                "logs": logs,
                "total": total,
                "count": len(logs),
                "offset": offset,
                "limit": limit
            }
        )

    except Exception as e:
        logger.error(f"Error retrieving logs from Redis: {e}")
        return APIResponse(
            success=False,
            error=ErrorDetail(code="LOG_RETRIEVAL_ERROR", message=str(e))
        )


def _log_sort_key(log_entry: dict) -> datetime:
    """Timestamp of a log entry (offsets differ across DST changes, so compare datetimes, not strings)."""
    try:
        dt = datetime.fromisoformat(log_entry["timestamp"])
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except (KeyError, TypeError, ValueError):
        return datetime.min.replace(tzinfo=UTC)


@router.delete("/logs/clear", response_model=APIResponse)
async def clear_logs(
    level: Optional[str] = Query(None, description="Clear logs of specific level only (info, warning, error, critical, debug)"),
    current_user: User = Depends(require_permission('logs.delete'))
) -> APIResponse:
    """Clear application logs from Redis (requires logs.delete permission)"""

    if not cache_service.redis_client:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="REDIS_NOT_AVAILABLE", message="Redis is not available")
        )

    try:
        levels = [level.lower()] if level else list(LOG_LEVELS)

        # Level lists only: no SCAN. The one-key-per-line entries written before MED-89 expired
        # within 24 h and a read-only count on prod (2026-12-10) found none left (MED-182).
        keys = [log_list_key(lvl) for lvl in levels]

        deleted_count = int(await cache_service.redis_client.delete(*keys))

        return APIResponse(
            success=True,
            data={
                "message": f"Logs cleared{' for level ' + level if level else ''}",
                "deleted_count": deleted_count
            }
        )

    except Exception as e:
        logger.error(f"Error clearing logs from Redis: {e}")
        return APIResponse(
            success=False,
            error=ErrorDetail(code="LOG_CLEAR_ERROR", message=str(e))
        )


# Energy Provider Offers Management

@router.get("/offers/sync-status", response_model=APIResponse)
async def get_sync_status(
    current_user: User = Depends(require_permission('offers')),
) -> APIResponse:
    """
    Get the current synchronization status for energy provider offers

    Returns whether a sync is running, which provider is being synced, and when it started.
    Requires 'offers' permission.

    Returns:
        APIResponse with sync status information
    """
    return APIResponse(
        success=True,
        data={
            "sync_in_progress": _scraper_lock.locked(),
            "provider": _scraper_status["provider"],
            "started_at": _scraper_status["started_at"],
            "current_step": _scraper_status["current_step"],
            "steps": _scraper_status["steps"],
            "progress": _scraper_status["progress"]
        }
    )


def _preview_payload(preview: dict[str, Any]) -> dict[str, Any]:
    """Aperçu d'un fournisseur tel que rendu par l'API ; un échec garde les mêmes clés, avec `error`."""
    summary = preview.get("summary", {})
    payload = {
        "fingerprint": preview.get("fingerprint"),
        "offers_to_create": preview.get("offers_to_create", []),
        "offers_to_update": preview.get("offers_to_update", []),
        "offers_to_deactivate": preview.get("offers_to_deactivate", []),
        "offers_untracked": preview.get("offers_untracked", []),
        "conflicts": preview.get("conflicts", []),
        "unread": preview.get("unread", []),
        "summary": {
            "total_offers": summary.get("total_scraped", 0),
            **{
                name: summary.get(name, 0)
                for name in ("new", "updated", "deactivated", "untracked", "unchanged", "conflicts")
            },
        },
    }
    if not preview.get("success"):
        payload["error"] = preview.get("error", "Unknown error")
    return payload


class OffersRefreshRequest(BaseModel):
    """Aperçu validé par l'admin et ses choix ; sans choix, rien n'est créé ni fermé hors des remplacements annoncés."""

    fingerprint: Optional[str] = Field(None, description="Empreinte rendue par l'aperçu (obligatoire pour appliquer)")
    create: List[str] = Field(default_factory=list, description="Clés des nouvelles offres à créer")
    close: List[str] = Field(default_factory=list, description="Identifiants des offres absentes du site à fermer")


@router.get("/offers/preview", response_model=APIResponse)
async def preview_offers_update(
    provider: Optional[str] = Query(None, description="Provider name (EDF, TotalEnergies, Alterna...). If not specified, all providers will be previewed."),
    current_user: User = Depends(require_permission('offers')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Preview energy provider offers update WITHOUT saving to database (DRY RUN)

    This endpoint scrapes the latest tariffs from provider websites and compares them
    with current database offers: price changes, new offers and offers missing from the website
    (both only applied if the admin selects them), and conflicts that are never applied.
    Requires 'offers' permission.

    Args:
        provider: Optional provider name to preview. If None, all providers are previewed.

    Returns:
        APIResponse with preview comparison between current and scraped offers
    """
    global _scraper_status

    # Vérifier si une synchronisation est déjà en cours
    if _scraper_lock.locked():
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="SYNC_IN_PROGRESS",
                message=f"Une synchronisation est déjà en cours pour le fournisseur '{_scraper_status['provider']}' depuis {_scraper_status['started_at']}"
            )
        )

    async with _scraper_lock:
        try:
            _scraper_status = {
                "running": True,
                "provider": provider or "all",
                "started_at": datetime.now(UTC).isoformat(),
                "current_step": "Initialisation",
                "steps": ["Initialisation"],
                "progress": 5
            }

            service = PriceUpdateService(db)

            if provider:
                # Preview single provider
                if provider not in PriceUpdateService.SCRAPERS:
                    return APIResponse(
                        success=False,
                        error=ErrorDetail(
                            code="INVALID_PROVIDER",
                            message=f"Unknown provider: {provider}. Available: {', '.join(PriceUpdateService.SCRAPERS.keys())}"
                        )
                    )

                _update_scraper_progress(f"Téléchargement des tarifs {provider}", 20)
                preview_result = await service.preview_provider_update(provider)
                _update_scraper_progress("Analyse des changements", 80)

                if not preview_result.get("success"):
                    return APIResponse(
                        success=False,
                        error=ErrorDetail(
                            code="PREVIEW_FAILED",
                            message=preview_result.get("error", "Unknown error")  # type: ignore
                        )
                    )

                # Cache scraped offers for later refresh (avoids re-scraping)
                await _cache_scraped_offers(provider, preview_result["reading"])

                return APIResponse(
                    success=True,
                    data={
                        "preview": {provider: _preview_payload(preview_result)},
                        "timestamp": datetime.now(UTC).isoformat()
                    }
                )
            else:
                # Preview all providers
                preview_results = {}
                providers_list = list(PriceUpdateService.SCRAPERS.keys())
                total_providers = len(providers_list)

                for idx, provider_name in enumerate(providers_list):
                    progress = 10 + int((idx / total_providers) * 80)
                    _update_scraper_progress(f"Téléchargement {provider_name} ({idx + 1}/{total_providers})", progress)
                    preview_results[provider_name] = _preview_payload(await service.preview_provider_update(provider_name))

                return APIResponse(
                    success=True,
                    data={
                        "preview": preview_results,
                        "timestamp": datetime.now(UTC).isoformat()
                    }
                )

        except Exception as e:
            logger.error(f"Error previewing offers: {e}", exc_info=True)
            return APIResponse(
                success=False,
                error=ErrorDetail(
                    code="PREVIEW_ERROR",
                    message=INTERNAL_ERROR
                )
            )
        finally:
            _scraper_status = {"running": False, "provider": None, "started_at": None, "current_step": None, "steps": [], "progress": 0}


@router.post("/offers/apply", response_model=APIResponse)
async def apply_offers_preview(
    provider: Optional[str] = Query(None, description="Provider name (EDF, TotalEnergies, Alterna...). Required: providers are updated one at a time."),
    request: Optional[OffersRefreshRequest] = Body(None),
    current_user: User = Depends(require_permission('offers')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Apply the previewed update of one energy provider

    Only the plan shown by `GET /admin/offers/preview` is applied: price changes, plus the new offers
    and the closures the admin selected. Refused without any write, with an error code:
    PREVIEW_REQUIRED (no fingerprint or no provider), PREVIEW_STALE (catalog or prices changed since
    the preview), READ_FAILED (nothing could be read), INVALID_CHOICE (choice outside the preview).

    Not named /offers/refresh on purpose: that former route closed every offer and ignored the body, so
    a pod still running it (rollout, rollback) must answer 404 to the current screen.
    Requires 'offers' permission.

    Args:
        provider: Provider name to update
        request: Fingerprint of the preview and selected offers

    Returns:
        APIResponse with update results
    """
    global _scraper_status

    if not provider:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="PREVIEW_REQUIRED",
                message="Choisissez un fournisseur et prévisualisez ses changements avant de les appliquer."
            )
        )
    choices = request or OffersRefreshRequest(fingerprint=None)

    # Vérifier si une synchronisation est déjà en cours
    if _scraper_lock.locked():
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="SYNC_IN_PROGRESS",
                message=f"Une synchronisation est déjà en cours pour le fournisseur '{_scraper_status['provider']}' depuis {_scraper_status['started_at']}"
            )
        )

    async with _scraper_lock:
        try:
            _scraper_status = {
                "running": True,
                "provider": provider,
                "started_at": datetime.now(UTC).isoformat(),
                "current_step": "Initialisation",
                "steps": ["Initialisation"],
                "progress": 5
            }

            service = PriceUpdateService(db)

            if provider not in PriceUpdateService.SCRAPERS:
                return APIResponse(
                    success=False,
                    error=ErrorDetail(
                        code="INVALID_PROVIDER",
                        message=f"Unknown provider: {provider}. Available: {', '.join(PriceUpdateService.SCRAPERS.keys())}"
                    )
                )

            # Reading kept by the preview (avoids re-scraping)
            cached_reading = await _get_cached_offers(provider)

            if cached_reading:
                # Continue from where preview left off (80%)
                # Preview: 0% → 20% (download) → 80% (analysis done)
                # Refresh with cache: 80% → 90% (DB update) → 100% (done)
                _update_scraper_progress(f"Utilisation des données en cache pour {provider}", 82)
            else:
                _update_scraper_progress(f"Téléchargement des tarifs {provider}", 20)

            result = await service.update_provider(
                provider,
                fingerprint=choices.fingerprint,
                create=choices.create,
                close=choices.close,
                cached=cached_reading,
            )

            if not result.get("success"):
                return APIResponse(
                    success=False,
                    error=ErrorDetail(
                        code=result.get("code", "UPDATE_FAILED"),
                        message=result.get("error", "Unknown error")
                    )
                )

            if cached_reading:
                await _clear_cached_offers(provider)

            _update_scraper_progress("Terminé", 100)
            return APIResponse(
                success=True,
                data={
                    "message": f"Successfully updated {provider}" + (" (from cache)" if cached_reading else ""),
                    "result": result,
                    "used_cache": cached_reading is not None
                }
            )

        except Exception as e:
            logger.error(f"Error refreshing offers: {e}", exc_info=True)
            return APIResponse(
                success=False,
                error=ErrorDetail(
                    code="REFRESH_ERROR",
                    message=INTERNAL_ERROR
                )
            )
        finally:
            _scraper_status = {"running": False, "provider": None, "started_at": None, "current_step": None, "steps": [], "progress": 0}


@router.delete("/offers/purge", response_model=APIResponse)
async def purge_provider_offers(
    provider: str = Query(..., description="Provider name to purge (EDF, TotalEnergies, Alterna...)"),
    current_user: User = Depends(require_permission('offers.delete')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Delete all offers for a specific provider (requires offers.delete permission)

    Args:
        provider: Provider name whose offers should be deleted

    Returns:
        APIResponse with count of deleted offers
    """
    try:
        # Get provider
        provider_result = await db.execute(
            select(EnergyProvider).where(EnergyProvider.name == provider)
        )
        provider_obj = provider_result.scalar_one_or_none()

        if not provider_obj:
            return APIResponse(
                success=False,
                error=ErrorDetail(code="PROVIDER_NOT_FOUND", message=f"Provider not found: {provider}")
            )

        # Count offers to be deleted
        count_result = await db.execute(
            select(func.count()).select_from(EnergyOffer).where(
                EnergyOffer.provider_id == provider_obj.id
            )
        )
        offers_count = count_result.scalar()

        if offers_count == 0:
            return APIResponse(
                success=True,
                data={
                    "message": f"No offers found for {provider}",
                    "deleted_count": 0
                }
            )

        # Delete all offers for this provider
        delete_result = await db.execute(
            select(EnergyOffer).where(EnergyOffer.provider_id == provider_obj.id)
        )
        offers_to_delete = delete_result.scalars().all()

        for offer in offers_to_delete:
            await db.delete(offer)

        await db.commit()
        await invalidate_offers_cache()

        logger.info(f"[ADMIN] User {current_user.id} purged {offers_count} offers from provider {provider}")

        return APIResponse(
            success=True,
            data={
                "message": f"Successfully deleted all offers from {provider}",
                "deleted_count": offers_count
            }
        )

    except Exception as e:
        await db.rollback()
        logger.error(f"Error purging provider offers: {e}", exc_info=True)
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="PURGE_ERROR",
                message=str(e)
            )
        )


@router.get("/offers", response_model=APIResponse)
async def list_offers(
    provider: Optional[str] = Query(None, description="Filter by provider name"),
    active_only: bool = Query(True, description="Show only active offers"),
    current_user: User = Depends(require_permission('offers')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    List all energy offers

    Args:
        provider: Optional provider name filter
        active_only: If True, only return active offers

    Returns:
        APIResponse with list of offers
    """
    try:
        query = select(EnergyOffer)

        if provider:
            # Get provider ID
            provider_result = await db.execute(
                select(EnergyProvider).where(EnergyProvider.name == provider)
            )
            provider_obj = provider_result.scalar_one_or_none()

            if not provider_obj:
                return APIResponse(
                    success=False,
                    error=ErrorDetail(code="PROVIDER_NOT_FOUND", message=f"Provider not found: {provider}")
                )

            query = query.where(EnergyOffer.provider_id == provider_obj.id)

        if active_only:
            query = query.where(EnergyOffer.is_active.is_(True))

        query = query.order_by(EnergyOffer.name)

        result = await db.execute(query)
        offers = result.scalars().all()

        # Get provider names
        provider_ids = {offer.provider_id for offer in offers}
        provider_result = await db.execute(
            select(EnergyProvider).where(EnergyProvider.id.in_(provider_ids))
        )
        providers = {p.id: p.name for p in provider_result.scalars().all()}

        offers_data = []
        for offer in offers:
            offers_data.append({
                "id": offer.id,
                "provider": providers.get(offer.provider_id),
                "name": offer.name,
                "offer_type": offer.offer_type,
                "description": offer.description,
                "subscription_price": offer.subscription_price,
                "base_price": offer.base_price,
                "hc_price": offer.hc_price,
                "hp_price": offer.hp_price,
                "power_kva": offer.power_kva,
                "is_active": offer.is_active,
                "price_updated_at": offer.price_updated_at.isoformat() if offer.price_updated_at else None,
                "valid_from": offer.valid_from.isoformat() if offer.valid_from else None,
                "valid_to": offer.valid_to.isoformat() if offer.valid_to else None,
            })

        return APIResponse(
            success=True,
            data={
                "offers": offers_data,
                "total": len(offers_data)
            }
        )

    except Exception as e:
        logger.error(f"Error listing offers: {e}", exc_info=True)
        return APIResponse(
            success=False,
            error=ErrorDetail(code="LIST_ERROR", message=str(e))
        )


@router.get("/scrapers", response_model=APIResponse)
async def list_available_scrapers(
    current_user: User = Depends(require_permission('offers'))
) -> APIResponse:
    """
    List all available scrapers (providers with scraping support)

    Returns:
        APIResponse with list of scraper names
    """
    try:
        scraper_names = list(PriceUpdateService.SCRAPERS.keys())

        return APIResponse(
            success=True,
            data={
                "scrapers": scraper_names,
                "total": len(scraper_names)
            }
        )

    except Exception as e:
        logger.error(f"Error listing scrapers: {e}", exc_info=True)
        return APIResponse(
            success=False,
            error=ErrorDetail(code="LIST_ERROR", message=str(e))
        )


@router.get("/providers", response_model=APIResponse)
async def list_providers(
    current_user: User = Depends(require_permission('offers')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    List all energy providers

    Automatically creates missing providers from scrapers with default values.

    Returns:
        APIResponse with list of providers
    """
    try:
        # First, ensure all scrapers have corresponding providers in DB
        service = PriceUpdateService(db)
        existing_result = await db.execute(select(EnergyProvider.name))
        existing_names = {row[0] for row in existing_result.fetchall()}

        # Create missing providers and update existing ones with defaults
        for scraper_name in PriceUpdateService.SCRAPERS.keys():
            if scraper_name not in existing_names:
                logger.info(f"Auto-creating missing provider: {scraper_name}")
            # Call for ALL scrapers to also complete existing providers without website
            await service._get_or_create_provider(scraper_name)

        await db.commit()

        # Now fetch all providers
        result = await db.execute(
            select(EnergyProvider).order_by(EnergyProvider.name)
        )
        providers = result.scalars().all()

        providers_data = []

        for provider in providers:
            # Count active offers
            offers_result = await db.execute(
                select(func.count()).select_from(EnergyOffer).where(
                    and_(
                        EnergyOffer.provider_id == provider.id,
                        EnergyOffer.is_active == True  # noqa: E712
                    )
                )
            )
            offers_count = offers_result.scalar()

            # Check if this provider has a scraper
            has_scraper = provider.name in PriceUpdateService.SCRAPERS

            # Get default URLs if provider has none
            scraper_urls = provider.scraper_urls
            if not scraper_urls and has_scraper:
                scraper_urls = PriceUpdateService.get_default_scraper_urls(provider.name)

            providers_data.append({
                "id": provider.id,
                "name": provider.name,
                "logo_url": provider.logo_url,
                "website": provider.website,
                "is_active": provider.is_active,
                "active_offers_count": offers_count,
                "has_scraper": has_scraper,
                "scraper_urls": scraper_urls,
                "created_at": provider.created_at.isoformat(),
                "updated_at": provider.updated_at.isoformat(),
            })

        # Sort by name
        providers_data.sort(key=lambda x: x.get("name", ""))  # type: ignore

        return APIResponse(
            success=True,
            data={
                "providers": providers_data,
                "total": len(providers_data)
            }
        )

    except Exception as e:
        logger.error(f"Error listing providers: {e}", exc_info=True)
        return APIResponse(
            success=False,
            error=ErrorDetail(code="LIST_ERROR", message=str(e))
        )


# Admin Data Sharing - PDL Access Endpoints

@router.get("/users/{user_id}/shared-pdls", response_model=APIResponse)
async def get_user_shared_pdls(
    user_id: str = Path(..., description="User ID (UUID)"),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Get PDLs for a user who has enabled data sharing (admin only).

    This endpoint allows administrators to view the PDLs of users who have
    explicitly enabled data sharing for debugging purposes.

    Returns:
        APIResponse with list of user's PDLs if sharing is enabled
    """
    # Get user
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="USER_NOT_FOUND", message="User not found")
        )

    if not user.admin_data_sharing:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="SHARING_DISABLED",
                message="User has not enabled data sharing with administrators"
            )
        )

    # Get PDLs
    pdl_result = await db.execute(
        select(PDL).where(PDL.user_id == user_id).order_by(PDL.created_at)
    )
    pdls = pdl_result.scalars().all()

    pdls_data = []
    for pdl in pdls:
        pdls_data.append({
            "id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "name": pdl.name,
            "has_consumption": pdl.has_consumption,
            "has_production": pdl.has_production,
            "is_active": pdl.is_active,
            "subscribed_power": pdl.subscribed_power,
            "pricing_option": pdl.pricing_option,
            "oldest_available_data_date": pdl.oldest_available_data_date.isoformat() if pdl.oldest_available_data_date else None,
            "activation_date": pdl.activation_date.isoformat() if pdl.activation_date else None,
            "created_at": pdl.created_at.isoformat(),
        })

    logger.info(f"[ADMIN_ACCESS] Admin {current_user.id} accessed PDL list for user {user.id}")

    return APIResponse(
        success=True,
        data={
            "pdls": pdls_data,
            "total": len(pdls_data),
            "user_email": user.email,
            "sharing_enabled_at": user.admin_data_sharing_enabled_at.isoformat() if user.admin_data_sharing_enabled_at else None
        }
    )


@router.get("/users/{user_id}/shared-cache/{pdl_id}", response_model=APIResponse)
async def get_user_shared_cache_data(
    user_id: str = Path(..., description="User ID (UUID)"),
    pdl_id: str = Path(..., description="PDL ID (UUID)"),
    data_type: str = Query("consumption", description="Type of data: consumption, production, contract"),
    start_date: Optional[str] = Query(None, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, description="End date (YYYY-MM-DD)"),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Get cached data for a user's PDL (admin only, requires data sharing enabled).

    This endpoint allows administrators to view the cached consumption/production
    data for users who have enabled data sharing. The data is decrypted using
    the user's client_secret.

    Args:
        user_id: UUID of the user
        pdl_id: UUID of the PDL
        data_type: Type of data to retrieve (consumption, production, contract)
        start_date: Start date for date range queries
        end_date: End date for date range queries

    Returns:
        APIResponse with cached data if available
    """
    from datetime import timedelta

    # Get user with client_secret for decryption
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="USER_NOT_FOUND", message="User not found")
        )

    if not user.admin_data_sharing:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="SHARING_DISABLED",
                message="User has not enabled data sharing with administrators"
            )
        )

    # Verify PDL belongs to user
    pdl_result = await db.execute(
        select(PDL).where(PDL.id == pdl_id, PDL.user_id == user_id)
    )
    pdl = pdl_result.scalar_one_or_none()

    if not pdl:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="PDL_NOT_FOUND",
                message="PDL not found or does not belong to user"
            )
        )

    # Validate data_type
    if data_type not in ["consumption", "production", "contract"]:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="INVALID_DATA_TYPE",
                message="data_type must be: consumption, production, or contract"
            )
        )

    # Retrieve cached data using user's client_secret for decryption
    cached_data: list[dict[str, Any]] = []
    cache_entries_count = 0

    if data_type in ["consumption", "production"]:
        # Get daily data from cache
        if start_date and end_date:
            try:
                current = datetime.strptime(start_date, "%Y-%m-%d")
                end = datetime.strptime(end_date, "%Y-%m-%d")

                while current <= end:
                    date_str = current.strftime("%Y-%m-%d")
                    cache_key = f"{data_type}:daily:{pdl.usage_point_id}:{date_str}"
                    data = await cache_service.get(cache_key, user.client_secret)
                    if data:
                        cached_data.append({"date": date_str, "data": as_point(data)})
                        cache_entries_count += 1
                    current += timedelta(days=1)
            except ValueError:
                return APIResponse(
                    success=False,
                    error=ErrorDetail(
                        code="INVALID_DATE_FORMAT",
                        message="Dates must be in YYYY-MM-DD format"
                    )
                )
        else:
            # Return last 7 days by default
            today = datetime.now(UTC)
            for i in range(7):
                date_obj = today - timedelta(days=i)
                date_str = date_obj.strftime("%Y-%m-%d")
                cache_key = f"{data_type}:daily:{pdl.usage_point_id}:{date_str}"
                data = await cache_service.get(cache_key, user.client_secret)
                if data:
                    cached_data.append({"date": date_str, "data": as_point(data)})
                    cache_entries_count += 1

    elif data_type == "contract":
        # Même clé que routers/enedis.py (make_cache_key), l'ancienne "contract:{pdl}" n'était jamais écrite
        cache_key = cache_service.make_cache_key(pdl.usage_point_id, "contract")
        data = await cache_service.get(cache_key, user.client_secret)
        if data:
            data = contract_v5_to_2026(data)
        if data:
            cached_data.append({"type": "contract", "data": data})
            cache_entries_count = 1

    logger.info(
        f"[ADMIN_ACCESS] Admin {current_user.id} accessed {data_type} cache "
        f"for user {user.id}, PDL {pdl.usage_point_id}"
    )

    return APIResponse(
        success=True,
        data={
            "pdl_id": pdl_id,
            "usage_point_id": pdl.usage_point_id,
            "data_type": data_type,
            "cached_data": cached_data,
            "cache_entries": cache_entries_count,
            "date_range": {
                "start": start_date,
                "end": end_date
            } if start_date and end_date else None
        }
    )


@router.get("/users/{user_id}/cache-stats", response_model=APIResponse)
async def get_user_cache_stats(
    user_id: str = Path(..., description="User ID (UUID)"),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Get cache statistics for a user's PDLs (admin only, requires data sharing enabled).

    This endpoint provides an overview of cached data for each of the user's PDLs,
    including counts of consumption and production cache entries.

    Returns:
        APIResponse with cache statistics per PDL
    """
    # Get user
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="USER_NOT_FOUND", message="User not found")
        )

    if not user.admin_data_sharing:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="SHARING_DISABLED",
                message="User has not enabled data sharing with administrators"
            )
        )

    # Get PDLs
    pdl_result = await db.execute(select(PDL).where(PDL.user_id == user_id))
    pdls = pdl_result.scalars().all()

    # Count cache entries of every PDL in ONE pass over the keyspace (MED-182)
    counts: dict[tuple[str, str], int] = {}
    if cache_service.redis_client and pdls:
        counts = await cache_service.count_patterns({
            (pdl.usage_point_id, key_type): f"{genre}:{type_}:{pdl.usage_point_id}:*"
            for pdl in pdls
            for key_type, genre, type_ in (
                ("consumption_daily", "consumption", "daily"),
                ("consumption_detail", "consumption", "detail"),
                ("production_daily", "production", "daily"),
                ("production_detail", "production", "detail"),
            )
        })

    stats = []
    for pdl in pdls:
        pdl_stats = {
            "pdl_id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "name": pdl.name,
            **{
                key_type: counts.get((pdl.usage_point_id, key_type), 0)
                for key_type in ("consumption_daily", "consumption_detail", "production_daily", "production_detail")
            },
        }

        stats.append(pdl_stats)

    logger.info(f"[ADMIN_ACCESS] Admin {current_user.id} accessed cache stats for user {user.id}")

    return APIResponse(
        success=True,
        data={
            "cache_stats": stats,
            "user_email": user.email,
            "pdl_count": len(pdls)
        }
    )


@router.post("/users/{user_id}/fetch-enedis/{pdl_id}", response_model=APIResponse)
async def admin_fetch_enedis_data(
    user_id: str = Path(..., description="User ID (UUID)"),
    pdl_id: str = Path(..., description="PDL ID (UUID)"),
    data_type: str = Query("consumption", description="Type of data: consumption or production"),
    start_date: str = Query(..., description="Start date (YYYY-MM-DD)"),
    end_date: str = Query(..., description="End date (YYYY-MM-DD)"),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Fetch fresh data from Enedis API for a user who has enabled data sharing (admin only).

    This endpoint allows administrators to fetch consumption/production data from Enedis
    on behalf of a user who has explicitly enabled data sharing. The data is fetched
    using the global API token and cached with the user's client_secret.

    Args:
        user_id: UUID of the user
        pdl_id: UUID of the PDL
        data_type: Type of data to fetch (consumption or production)
        start_date: Start date (YYYY-MM-DD)
        end_date: End date (YYYY-MM-DD)

    Returns:
        APIResponse with fetched data from Enedis
    """
    from datetime import timedelta
    from ..adapters import enedis_adapter
    from ..models import Token

    # Get user with client_secret for cache encryption
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="USER_NOT_FOUND", message="User not found")
        )

    if not user.admin_data_sharing:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="SHARING_DISABLED",
                message="User has not enabled data sharing with administrators"
            )
        )

    # Verify PDL belongs to user
    pdl_result = await db.execute(
        select(PDL).where(PDL.id == pdl_id, PDL.user_id == user_id)
    )
    pdl = pdl_result.scalar_one_or_none()

    if not pdl:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="PDL_NOT_FOUND",
                message="PDL not found or does not belong to user"
            )
        )

    # Validate data_type
    if data_type not in ["consumption", "production"]:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="INVALID_DATA_TYPE",
                message="data_type must be: consumption or production"
            )
        )

    # Validate dates
    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        if start_dt > end_dt:
            return APIResponse(
                success=False,
                error=ErrorDetail(
                    code="INVALID_DATE_RANGE",
                    message="Start date must be before end date"
                )
            )
    except ValueError:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="INVALID_DATE_FORMAT",
                message="Dates must be in YYYY-MM-DD format"
            )
        )

    # Get global API token
    token_result = await db.execute(
        select(Token).where(Token.user_id.is_(None), Token.usage_point_id == "__global__").limit(1)
    )
    token = token_result.scalar_one_or_none()

    if not token:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="NO_API_TOKEN",
                message="No global API token available. Please configure Enedis API credentials."
            )
        )

    # Check if token is expired and refresh if needed
    now_utc = datetime.now(UTC)
    token_expires = token.expires_at.replace(tzinfo=UTC) if token.expires_at.tzinfo is None else token.expires_at

    if token_expires <= now_utc:
        try:
            token_data = await enedis_adapter.get_client_credentials_token()
            expires_in = token_data.get("expires_in", 3600)
            token.access_token = token_data["access_token"]
            token.expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
            await db.commit()
            await db.refresh(token)
        except Exception as e:
            logger.error(f"[ADMIN_FETCH] Failed to refresh token: {e}")
            return APIResponse(
                success=False,
                error=ErrorDetail(
                    code="TOKEN_REFRESH_FAILED",
                    message=f"Failed to refresh API token: {str(e)}"
                )
            )

    # Fetch data from Enedis
    try:
        if data_type == "consumption":
            enedis_data = await enedis_adapter.get_consumption_daily(
                access_token=token.access_token,
                usage_point_id=pdl.usage_point_id,
                start=start_date,
                end=end_date
            )
        else:  # production
            enedis_data = await enedis_adapter.get_production_daily(
                access_token=token.access_token,
                usage_point_id=pdl.usage_point_id,
                start=start_date,
                end=end_date
            )

        # Cache the data with user's client_secret
        readings = extract_points(enedis_data)
        if readings:
            cached_count = 0

            for reading in readings:
                if reading.get("d"):
                    date_str = reading["d"][:10]
                    cache_key = f"{data_type}:daily:{pdl.usage_point_id}:{date_str}"
                    await cache_service.set(cache_key, reading, user.client_secret)
                    cached_count += 1

            logger.info(
                f"[ADMIN_FETCH] Admin {current_user.id} fetched {data_type} data "
                f"for user {user.id}, PDL {pdl.usage_point_id} ({start_date} to {end_date}). "
                f"Cached {cached_count} days."
            )

        return APIResponse(
            success=True,
            data={
                "pdl_id": pdl_id,
                "usage_point_id": pdl.usage_point_id,
                "data_type": data_type,
                "date_range": {
                    "start": start_date,
                    "end": end_date
                },
                "enedis_data": enedis_data,
                "cached_days": cached_count if 'cached_count' in dir() else 0
            }
        )

    except Exception as e:
        logger.error(f"[ADMIN_FETCH] Error fetching Enedis data: {e}", exc_info=True)
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="ENEDIS_API_ERROR",
                message=f"Failed to fetch data from Enedis: {str(e)}"
            )
        )


@router.get("/shared-pdls", response_model=APIResponse)
async def get_all_shared_pdls(
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Get all PDLs from users who have enabled data sharing (admin only).

    This endpoint returns all PDLs from all users who have enabled admin data sharing.
    Used by the admin PDL selector to allow admins to view the app as any shared user.

    Returns:
        APIResponse with list of all shared PDLs grouped by owner
    """
    # Get all users with data sharing enabled
    result = await db.execute(
        select(User)
        .where(User.admin_data_sharing == True)  # noqa: E712
        .order_by(User.email)
    )
    users_with_sharing = result.scalars().all()

    shared_pdls = []
    for user in users_with_sharing:
        # Get PDLs for this user
        pdl_result = await db.execute(
            select(PDL)
            .where(PDL.user_id == user.id)
            .order_by(PDL.created_at)
        )
        pdls = pdl_result.scalars().all()

        for pdl in pdls:
            shared_pdls.append({
                "id": pdl.id,
                "usage_point_id": pdl.usage_point_id,
                "name": pdl.name,
                "has_consumption": pdl.has_consumption,
                "has_production": pdl.has_production,
                "is_active": pdl.is_active,
                "subscribed_power": pdl.subscribed_power,
                "pricing_option": pdl.pricing_option,
                "offpeak_hours": pdl.offpeak_hours,
                "selected_offer_id": pdl.selected_offer_id,
                "linked_production_pdl_id": pdl.linked_production_pdl_id,
                "oldest_available_data_date": pdl.oldest_available_data_date.isoformat() if pdl.oldest_available_data_date else None,
                "activation_date": pdl.activation_date.isoformat() if pdl.activation_date else None,
                "created_at": pdl.created_at.isoformat(),
                # Owner information for impersonation
                "owner_id": str(user.id),
                "owner_email": user.email,
                "owner_sharing_enabled_at": user.admin_data_sharing_enabled_at.isoformat() if user.admin_data_sharing_enabled_at else None,
            })

    logger.info(
        f"[ADMIN_ACCESS] Admin {current_user.id} accessed all shared PDLs "
        f"({len(shared_pdls)} PDLs from {len(users_with_sharing)} users)"
    )

    return APIResponse(
        success=True,
        data={
            "pdls": shared_pdls,
            "total": len(shared_pdls),
            "users_count": len(users_with_sharing),
        }
    )
