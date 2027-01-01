import logging
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters import enedis_adapter
from ..config import settings
from ..middleware import get_current_user
from ..middleware.auth import get_current_user_optional
from ..models import PDL, Token, User
from ..models.database import get_db
from ..schemas import APIResponse, ErrorDetail
from ..services.cache import cache_service
from ..services.enedis_contract import apply_contract_to_pdl

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/oauth", tags=["OAuth"])

# TTL for OAuth state mapping (10 minutes)
OAUTH_STATE_TTL = 600

# Regex pattern for PDL validation: exactly 14 digits
PDL_PATTERN = re.compile(r"^\d{14}$")

# Identifiants du callback bons à journaliser : des chiffres, plusieurs PRM séparés par des points-virgules
LOGGABLE_ID_PATTERN = re.compile(r"[\d; ]+")


def loggable_id(value: str | None) -> str:
    """Identifiant reçu dans l'URL du callback, ouvert à tous : une autre saisie peut être une adresse (MED-331)."""
    if not value:
        return "absent"
    return value if LOGGABLE_ID_PATTERN.fullmatch(value) else "(malformed id)"


@router.get("/authorize", response_model=APIResponse)
async def get_authorize_url(
    current_user: User = Depends(get_current_user),
) -> APIResponse:
    """Get Enedis OAuth authorization URL - Consent is account-level, not per PDL"""
    # Generate a random state for CSRF protection
    state = str(uuid.uuid4())

    # Store the mapping state -> user_id in Redis (TTL: 10 minutes)
    if cache_service.redis_client:
        await cache_service.redis_client.set(
            f"oauth_state:{state}",
            current_user.id,
            ex=OAUTH_STATE_TTL
        )

    # Build authorization URL
    params = {
        "client_id": settings.ENEDIS_CLIENT_ID,
        "response_type": "code",
        "duration": "P36M",  # 36 months
        "redirect_uri": settings.ENEDIS_REDIRECT_URI,
        "state": state,
    }

    param_str = "&".join([f"{k}={v}" for k, v in params.items()])
    authorize_url = f"{settings.enedis_authorize_url}?{param_str}"

    return APIResponse(
        success=True,
        data={
            "authorize_url": authorize_url,
            "description": "Redirect the user to this URL to initiate Enedis consent flow. This will grant access to all your PDL.",
        },
    )


@router.get("/verify-state", response_model=APIResponse)
async def verify_oauth_state(
    state: str = Query(..., description="OAuth state to verify"),
) -> APIResponse:
    """Verify an OAuth state and return the associated user_id (for debugging)"""
    if not cache_service.redis_client:
        return APIResponse(success=False, error=ErrorDetail(code="CACHE_ERROR", message="Cache not available"))

    user_id = await cache_service.redis_client.get(f"oauth_state:{state}")
    if user_id:
        return APIResponse(success=True, data={"user_id": user_id.decode() if isinstance(user_id, bytes) else user_id, "state": state})
    return APIResponse(success=False, error=ErrorDetail(code="STATE_NOT_FOUND", message="State not found or expired"))


async def callback_allowed(user_id: str) -> bool:
    """Limite par utilisateur du callback OAuth (MED-176) : OAUTH_CALLBACK_HOURLY_LIMIT callbacks par heure.

    Chaque callback fait 2 appels Enedis hors borne de file : sans limite, un compte qui le rappelle en boucle
    remplirait la file du 5/s et brûlerait le plafond horaire commun. INCR atomique sur une clé qui porte son
    heure (un get puis setex laisserait passer une rafale concurrente ; une expiration ratée ne bloque jamais
    l'heure suivante). Sans Valkey, ou Valkey en erreur : le callback passe, comme le quota journalier.
    """
    limit = settings.OAUTH_CALLBACK_HOURLY_LIMIT
    client = cache_service.redis_client
    if not limit or client is None:
        return True
    key = f"oauth_callback:{user_id}:{datetime.now(UTC):%Y%m%d%H}"
    try:
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, 3600)
    except Exception as e:
        logger.warning(f"[OAUTH CALLBACK] Limite par utilisateur non vérifiée (Valkey) : {type(e).__name__}")
        return True
    if count > limit:
        if count == limit + 1:
            logger.warning(f"[OAUTH CALLBACK] Limite de {limit} callbacks/h atteinte pour l'utilisateur {user_id}")
        return False
    return True


async def resolve_autorisation_id(autorisation_id: str) -> list[str]:
    """PRM actifs d'un consentement Data Connect v2 (POST /subscribed_services/v1).

    Rend une liste vide si l'identifiant est invalide ou si Enedis ne renvoie aucun PRM actif.
    """
    if not autorisation_id.isdigit():
        logger.error(f"[OAUTH CALLBACK] autorisation_id invalide: {loggable_id(autorisation_id)}")
        return []
    # Consentement d'un usager (MED-176) : le jeton non plus n'est jamais refusé pour file pleine
    token_data = await enedis_adapter.get_client_credentials_token(bounded=False)
    prms = await enedis_adapter.get_usage_points_from_authorization(int(autorisation_id), token_data["access_token"])
    logger.info(f"[OAUTH CALLBACK] Autorisation {autorisation_id} -> {len(prms)} PRM")
    return prms


@router.get("/callback")
async def oauth_callback(
    request: Request,
    # Absent en Data Connect v2 : Enedis ne renvoie que autorisation_id (mesuré le 05/10/2026)
    code: str = Query(None, description="Authorization code from Enedis (v1 uniquement)"),
    state: str = Query(None, description="State parameter (ignored - user identified via JWT)"),
    usage_point_id: str = Query(None, description="Usage point ID from Enedis (14 digits, or multiple separated by semicolons)"),
    autorisation_id: str = Query(None, description="Identifiant d'autorisation Data Connect v2, échangé contre le(s) PRM"),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> RedirectResponse:
    """Handle OAuth callback from Enedis and redirect to frontend dashboard.

    The user is identified via their JWT token (from cookie or localStorage).
    The PDL(s) from Enedis are automatically added to the authenticated user's account.
    """
    # Frontend URL from settings
    frontend_url = f"{settings.FRONTEND_URL}/dashboard"

    logger.info("=" * 60)
    logger.debug("[OAUTH CALLBACK] ===== DEBUT CALLBACK ENEDIS =====")
    logger.debug(f"[OAUTH CALLBACK] Code: {'present' if code else 'absent'}")
    logger.debug(f"[OAUTH CALLBACK] State: {'present' if state else 'absent'}")
    logger.debug(f"[OAUTH CALLBACK] Usage Point ID recu: {loggable_id(usage_point_id)}")
    logger.debug(f"[OAUTH CALLBACK] Autorisation ID recue: {loggable_id(autorisation_id)}")
    logger.debug(f"[OAUTH CALLBACK] Frontend URL: {frontend_url}")
    logger.info("=" * 60)

    try:
        # Get the authenticated user from JWT token
        user = await get_current_user_optional(request, db)

        if not user:
            logger.error("[OAUTH CALLBACK] Utilisateur non authentifie - redirection vers login")
            # Redirect to login with return URL
            callback_params = {"code": code, "usage_point_id": usage_point_id, "autorisation_id": autorisation_id}
            return_url = "/oauth/callback?" + urlencode({k: v for k, v in callback_params.items() if v})
            # Encodée : sinon usage_point_id / autorisation_id deviennent des paramètres de /login
            return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?redirect={quote(return_url, safe='')}")

        user_id = user.id
        logger.info(f"[OAUTH CALLBACK] Utilisateur authentifie (ID: {user_id})")

        # Just create PDL - token will be managed globally via Client Credentials
        logger.debug("[OAUTH CALLBACK] ===== TRAITEMENT DU PDL =====")
        logger.debug("[OAUTH CALLBACK] Code ignore (token gere globalement via Client Credentials)")

        if not usage_point_id and autorisation_id:
            # Data Connect v2 : le callback porte un autorisation_id, pas le PRM
            # Seul chemin aux 2 appels Enedis hors borne de file (MED-176) : lui seul consomme la limite.
            # Un autorisation_id invalide n'appelle pas Enedis et ne la consomme pas
            if autorisation_id.isdigit() and not await callback_allowed(user_id):
                return RedirectResponse(url=f"{frontend_url}?consent_error=rate_limited")
            pdl_from_authorization = await resolve_autorisation_id(autorisation_id)
            if not pdl_from_authorization:
                logger.error(f"[OAUTH CALLBACK] Aucun PRM actif pour l'autorisation {loggable_id(autorisation_id)}")
                return RedirectResponse(url=f"{frontend_url}?consent_error=no_usage_point_for_authorization")
            usage_point_id = ";".join(pdl_from_authorization)

        if not usage_point_id:
            logger.error("[OAUTH CALLBACK] Aucun usage_point_id fourni")
            return RedirectResponse(url=f"{frontend_url}?consent_error=no_usage_point_id")

        # Split multiple PDLs separated by semicolons
        pdl_ids = [pdl.strip() for pdl in usage_point_id.split(";") if pdl.strip()]

        # Validate PDL format: must be exactly 14 digits
        for pdl_id in pdl_ids:
            if not PDL_PATTERN.match(pdl_id):
                logger.error(f"[OAUTH CALLBACK] Format PDL invalide: {loggable_id(pdl_id)} (doit etre 14 chiffres)")
                return RedirectResponse(url=f"{frontend_url}?consent_error=invalid_pdl_format&pdl={pdl_id}")

        usage_points_list = [{"usage_point_id": pdl_id} for pdl_id in pdl_ids]

        logger.debug(f"[OAUTH CALLBACK] PDL(s) a creer: {pdl_ids} (total: {len(pdl_ids)})")

        created_count = 0
        already_linked_count = 0

        # Create PDL only (token managed globally)
        logger.debug("[OAUTH CALLBACK] ===== TRAITEMENT DES PDL =====")
        for up in usage_points_list:
            pdl_usage_point_id = up.get("usage_point_id")
            logger.debug(f"[OAUTH CALLBACK] Traitement PDL: {pdl_usage_point_id}")

            if not pdl_usage_point_id:
                logger.warning(f"[OAUTH CALLBACK] PDL ignore (pas d'ID): {up}")
                continue

            # Check if PDL already exists (globally)
            result = await db.execute(select(PDL).where(PDL.usage_point_id == pdl_usage_point_id))
            existing_pdl = result.scalars().first()

            if existing_pdl and existing_pdl.user_id == user_id:
                # Déjà lié à ce compte : renouvellement du consentement, ou autorisation qui
                # renvoie aussi les PDL déjà liés (#206). On le garde et on traite les autres :
                # refuser ici faisait abandonner les nouveaux PDL de la même autorisation.
                already_linked_count += 1
                logger.info(f"[OAUTH CALLBACK] PDL {pdl_usage_point_id} deja lie a ce compte - conserve")
                continue

            if existing_pdl:
                # PDL d'un autre compte - refus via le consentement
                # Admin must use the manual "Add PDL (admin)" button instead
                logger.warning(f"[OAUTH CALLBACK] PDL {pdl_usage_point_id} existe deja (user_id: {existing_pdl.user_id}) - refuse")
                return RedirectResponse(
                    url=f"{frontend_url}?consent_error=pdl_already_exists&pdl={pdl_usage_point_id}"
                )

            # Create new PDL with race condition handling
            try:
                new_pdl = PDL(user_id=user_id, usage_point_id=pdl_usage_point_id)
                db.add(new_pdl)
                await db.flush()  # Flush to get the ID - will raise IntegrityError if duplicate
                created_count += 1
                logger.info(f"[OAUTH CALLBACK] PDL cree: {pdl_usage_point_id}")
            except Exception as e:
                # Handle race condition: another request created the PDL between our check and insert
                if "UNIQUE constraint failed" in str(e) or "duplicate key" in str(e).lower():
                    logger.warning(f"[OAUTH CALLBACK] PDL {pdl_usage_point_id} cree par requete concurrente - abandon silencieux")
                    # Don't redirect with error - let the first request handle it
                    # Just return empty response to avoid double redirect
                    from fastapi.responses import Response as FastAPIResponse
                    return FastAPIResponse(status_code=204)  # type: ignore[return-value]
                raise  # Re-raise other exceptions

            # Try to fetch contract info automatically
            try:
                from ..routers.enedis import get_valid_token

                token_result = await get_valid_token(pdl_usage_point_id, user, db)
                if isinstance(token_result, str):
                    contract_data = await enedis_adapter.get_contract(pdl_usage_point_id, token_result)
                    apply_contract_to_pdl(new_pdl, contract_data, log_prefix="[OAUTH CALLBACK]")
            except Exception as e:
                logger.warning(f"[OAUTH CALLBACK] Impossible de recuperer les infos du contrat: {e}")

        await db.commit()
        logger.info("[OAUTH CALLBACK] Commit effectue en base de donnees")

        # Redirect to frontend dashboard with success message
        logger.debug("[OAUTH CALLBACK] ===== FIN DU TRAITEMENT - SUCCES =====")
        logger.info(
            f"[OAUTH CALLBACK] Redirection vers: {frontend_url}?consent_success=true&pdl_count={len(usage_points_list)}&created_count={created_count}"
        )
        if already_linked_count:
            logger.info(f"[OAUTH CALLBACK] {already_linked_count} PDL deja lie(s) a ce compte, conserve(s)")
        logger.info("=" * 60)
        return RedirectResponse(
            url=f"{frontend_url}?consent_success=true&pdl_count={len(usage_points_list)}&created_count={created_count}"
        )

    except httpx.HTTPStatusError as e:
        # Handle HTTP errors from Enedis API
        logger.error(f"[OAUTH CALLBACK] ERREUR HTTP: {e.response.status_code}")
        logger.debug(f"[OAUTH CALLBACK] Response body: {len(e.response.content)} octets")
        error_msg = f"Enedis API error: {e.response.status_code}"
        if e.response.status_code == 500:
            error_msg = "invalid_authorization_code"
        elif e.response.status_code == 401:
            error_msg = "unauthorized_client"
        logger.error(f"[OAUTH CALLBACK] Redirection avec erreur: {error_msg}")
        logger.info("=" * 60)
        return RedirectResponse(url=f"{frontend_url}?consent_error={error_msg}")
    except Exception as e:
        # Redirect to frontend dashboard with error
        logger.error(f"[OAUTH CALLBACK] ERREUR INATTENDUE: {type(e).__name__}: {str(e)}")
        logger.error(f"[OAUTH CALLBACK] Redirection avec erreur: {str(e)}")
        logger.info("=" * 60)
        return RedirectResponse(url=f"{frontend_url}?consent_error={str(e)}")


@router.post("/refresh/{usage_point_id}", response_model=APIResponse)
async def refresh_token(
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres).", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Refresh access token for a usage point"""
    # Verify PDL ownership
    result = await db.execute(
        select(PDL).where(PDL.user_id == current_user.id, PDL.usage_point_id == usage_point_id)
    )
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="ACCESS_DENIED",
                message="Access denied: This PDL does not belong to you."
            )
        )

    # Get token
    token_result = await db.execute(
        select(Token).where(Token.user_id == current_user.id, Token.usage_point_id == usage_point_id)
    )
    token_obj: Token | None = token_result.scalar_one_or_none()

    if not token_obj or not token_obj.refresh_token:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="TOKEN_NOT_FOUND", message="No refresh token available for this usage point"),
        )

    try:
        # Refresh token
        from datetime import UTC, datetime, timedelta

        token_data = await enedis_adapter.refresh_access_token(token_obj.refresh_token)

        # Update token
        expires_in = token_data.get("expires_in", 3600)
        token_obj.access_token = token_data["access_token"]
        token_obj.refresh_token = token_data.get("refresh_token", token_obj.refresh_token)
        token_obj.expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)

        await db.commit()

        return APIResponse(
            success=True, data={"message": "Token refreshed successfully", "expires_at": token_obj.expires_at.isoformat()}
        )

    except Exception as e:
        return APIResponse(
            success=False, error=ErrorDetail(code="REFRESH_ERROR", message=f"Token refresh failed: {str(e)}")
        )
