"""
Client Mode Accounts Router.

Provides minimal account endpoints for client mode (local installation).
Only includes endpoints that the frontend expects to exist.
"""

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.myelectricaldata import (
    AdminSharingUnreadableError,
    GatewayResponseError,
    RateLimitExceededError,
    get_med_adapter,
)

from ..models import User
from ..models.database import get_db
from ..middleware import get_current_user
from ..schemas import APIResponse
from ..services.client_auth import get_or_create_local_user
from ..services.exporters.analysis_period import AnalysisPeriod
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/accounts", tags=["Accounts (Client Mode)"])


@router.get("/me", response_model=APIResponse)
async def get_current_user_info(
    current_user: User = Depends(get_current_user),
) -> APIResponse:
    """
    Get current user information.

    In client mode, this returns the local user's information.
    """
    return APIResponse(
        success=True,
        data={
            "id": current_user.id,
            "email": current_user.email,
            "is_admin": current_user.is_admin,
            "is_active": current_user.is_active,
            "client_id": current_user.client_id,
            "email_verified": current_user.email_verified,
            "debug_mode": getattr(current_user, 'debug_mode', False),
            "admin_data_sharing": getattr(current_user, 'admin_data_sharing', False),
        },
    )


@router.post("/auto-login", response_model=APIResponse)
async def auto_login(
    response: Response,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Auto-login endpoint for client mode.

    Creates a session cookie for the local user without requiring credentials.
    This is safe because client mode runs locally and is single-user.
    """
    from datetime import timedelta
    from ..utils.auth import create_access_token

    # Get or create local user
    user = await get_or_create_local_user(db)

    # Create access token (30 days for convenience)
    token = create_access_token(
        data={"sub": user.id},
        expires_delta=timedelta(days=30)
    )

    # Set httpOnly cookie for the entire site
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        max_age=30 * 24 * 60 * 60,  # 30 days
        samesite="lax",
        secure=False,  # Client mode runs on localhost
        path="/",  # Cookie valid for all paths
    )

    logger.info(f"[CLIENT_AUTH] Auto-login successful for {user.email}")

    return APIResponse(
        success=True,
        data={
            "id": user.id,
            "email": user.email,
            "is_admin": user.is_admin,
            "message": "Auto-login successful",
        },
    )


@router.post("/logout", response_model=APIResponse)
async def logout(response: Response) -> APIResponse:
    """
    Logout endpoint - clears the session cookie.
    """
    response.delete_cookie(key="access_token")
    return APIResponse(success=True, data={"message": "Logged out"})


# --- Période d'analyse (MED-38) ---------------------------------------------------------------------------
# Choix fait dans l'interface (« Période d'analyse »), persisté pour les exports Home Assistant et MQTT.
# NULL = rien d'enregistré : les exports restent en année civile.


@router.get("/analysis-period", response_model=APIResponse)
async def get_analysis_period(current_user: User = Depends(get_current_user)) -> APIResponse:
    """Période d'analyse enregistrée, ou null (exports en année civile)."""
    return APIResponse(success=True, data={"analysis_period": current_user.analysis_period})


@router.put("/analysis-period", response_model=APIResponse)
async def put_analysis_period(
    period: AnalysisPeriod,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Enregistre la période d'analyse (normalisée : jour ramené au mois, date ignorée hors `custom`)."""
    current_user.analysis_period = period.model_dump(mode="json")
    db.add(current_user)
    await db.commit()
    logger.info("[ANALYSIS_PERIOD] Période d'analyse enregistrée : %s", current_user.analysis_period)
    return APIResponse(success=True, data={"analysis_period": current_user.analysis_period})


@router.delete("/analysis-period", response_model=APIResponse)
async def delete_analysis_period(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Oublie la préférence : les exports reviennent à l'année civile."""
    current_user.analysis_period = None
    db.add(current_user)
    await db.commit()
    return APIResponse(success=True, data={"analysis_period": None})


# --- Partage avec un administrateur (MED-251) ------------------------------------------------------------
# L'état vit sur la passerelle (compte MyElectricalData), pas dans la base locale : le client le relaie.
# 502 quand la passerelle ne dit pas l'état, jamais un faux « désactivé ».


class AdminSharingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


def _gateway_error(error: Exception) -> HTTPException:
    if isinstance(error, RateLimitExceededError):
        return HTTPException(status_code=429, detail=f"Quota de la passerelle atteint : {error}")
    logger.warning("[ADMIN_SHARING] Passerelle injoignable ou illisible : %s", error)
    return HTTPException(status_code=502, detail=f"Passerelle MyElectricalData injoignable ou illisible : {error}")


_GATEWAY_ERRORS = (AdminSharingUnreadableError, GatewayResponseError, RateLimitExceededError, httpx.HTTPError, ValueError)


@router.get("/admin-sharing", response_model=APIResponse)
async def get_admin_sharing(current_user: User = Depends(get_current_user)) -> APIResponse:
    """État du partage des données avec les administrateurs de la passerelle."""
    try:
        enabled = await get_med_adapter().get_admin_sharing()
    except _GATEWAY_ERRORS as error:
        raise _gateway_error(error) from error
    return APIResponse(success=True, data={"enabled": enabled})


@router.put("/admin-sharing", response_model=APIResponse)
async def put_admin_sharing(
    body: AdminSharingUpdate,
    current_user: User = Depends(get_current_user),
) -> APIResponse:
    """Amène le partage admin à l'état voulu et rend l'état réel de la passerelle."""
    try:
        enabled = await get_med_adapter().set_admin_sharing(body.enabled)
    except _GATEWAY_ERRORS as error:
        raise _gateway_error(error) from error
    logger.info("[ADMIN_SHARING] Partage admin demandé %s, état réel %s", body.enabled, enabled)
    return APIResponse(success=True, data={"enabled": enabled})
