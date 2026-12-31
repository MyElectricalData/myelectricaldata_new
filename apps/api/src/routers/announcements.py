"""Messages d'information de la passerelle : diffusion et administration (MED-317, mode serveur)."""

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..middleware import get_current_user, require_admin
from ..models import Announcement, User
from ..models.database import get_db
from ..schemas import APIResponse
from ..schemas.announcements import BEFORE_VERSION_PATTERN, VERSION_MAX, AnnouncementWrite
from ..services import announcements as service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Announcements"])

# Modifier l'un d'eux change ce que l'utilisateur lit : un message déjà fermé doit revenir
CONTENT_FIELDS = ("title", "body", "severity", "link")
ANNOUNCEMENT_ID = Path(..., ge=1, le=2**31 - 1)


@router.get("/announcements/client", response_model=APIResponse)
async def list_for_client(
    user_agent: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Messages destinés au client installé qui appelle, d'après la version de son User-Agent.

    Sans authentification : un client aux identifiants cassés doit aussi recevoir l'information.
    """
    version = service.client_version_from_ua(user_agent)
    return APIResponse(success=True, data={"announcements": await service.visible_announcements(db, version)})


@router.get("/announcements", response_model=APIResponse)
async def list_for_site(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Messages destinés au compte connecté sur le site, d'après la dernière version vue de son client."""
    version = await service.recent_client_version(db, current_user.id)
    return APIResponse(
        success=True,
        data={"announcements": await service.visible_announcements(db, version), "client_version": version},
    )


def _serialize(row: Announcement) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "body": row.body,
        "severity": row.severity,
        "link": row.link,
        "before_version": row.before_version,
        "starts_at": row.starts_at.isoformat() if row.starts_at else None,
        "ends_at": row.ends_at.isoformat() if row.ends_at else None,
        "active": row.active,
        "revision": row.revision,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


async def _get_or_404(db: AsyncSession, announcement_id: int) -> Announcement:
    row = await db.get(Announcement, announcement_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message introuvable")
    return row


@router.get("/admin/announcements", response_model=APIResponse)
async def list_all(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Tous les messages, inactifs, passés et à venir compris."""
    rows = (await db.scalars(select(Announcement).order_by(Announcement.id.desc()))).all()
    return APIResponse(success=True, data={"announcements": [_serialize(row) for row in rows]})


@router.get("/admin/announcements/audience", response_model=APIResponse)
async def audience(
    before_version: Optional[str] = Query(None, max_length=VERSION_MAX, pattern=rf"^$|{BEFORE_VERSION_PATTERN}"),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Nombre de comptes visés, à vérifier avant de publier."""
    return APIResponse(success=True, data={"accounts": await service.count_targeted_accounts(db, before_version)})


@router.post("/admin/announcements", response_model=APIResponse, status_code=status.HTTP_201_CREATED)
async def create(
    body: AnnouncementWrite,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    row = Announcement(**body.model_dump())
    db.add(row)
    await db.commit()
    await service.invalidate_cache()
    await db.refresh(row)
    logger.info("[ANNOUNCEMENTS] Message %s créé (actif : %s, avant : %s)", row.id, row.active, row.before_version)
    return APIResponse(success=True, data=_serialize(row))


@router.put("/admin/announcements/{announcement_id}", response_model=APIResponse)
async def replace(
    body: AnnouncementWrite,
    announcement_id: int = ANNOUNCEMENT_ID,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Remplace le message ; la révision n'augmente que si le contenu affiché change."""
    row = await _get_or_404(db, announcement_id)
    values = body.model_dump()
    if any(getattr(row, field) != values[field] for field in CONTENT_FIELDS):
        # Calculée par la base : deux écritures simultanées ne donnent pas le même numéro à deux contenus
        row.revision = Announcement.revision + 1
    for field, value in values.items():
        setattr(row, field, value)
    await db.commit()
    await service.invalidate_cache()
    # updated_at est calculé par la base : sans relecture, y accéder lèverait MissingGreenlet
    await db.refresh(row)
    logger.info("[ANNOUNCEMENTS] Message %s modifié (révision %s, actif : %s)", row.id, row.revision, row.active)
    return APIResponse(success=True, data=_serialize(row))


@router.delete("/admin/announcements/{announcement_id}", response_model=APIResponse)
async def delete(
    announcement_id: int = ANNOUNCEMENT_ID,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    await db.delete(await _get_or_404(db, announcement_id))
    await db.commit()
    await service.invalidate_cache()
    logger.info("[ANNOUNCEMENTS] Message %s supprimé", announcement_id)
    return APIResponse(success=True, data={"id": announcement_id})
