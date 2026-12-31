"""Messages d'information côté client : relais de la passerelle (MED-317)."""

from fastapi import APIRouter

from ..schemas import APIResponse
from ..services.announcements_client import fetch_announcements

router = APIRouter(tags=["Announcements (Client Mode)"])


@router.get("/announcements", response_model=APIResponse)
async def list_announcements() -> APIResponse:
    """Messages à afficher en bandeau, liste vide si la passerelle ne répond pas."""
    return APIResponse(success=True, data={"announcements": await fetch_announcements()})
