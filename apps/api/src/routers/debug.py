"""Rapport de debug du client (MED-251) : GET /debug/report.

Monté en CLIENT_MODE seulement (main.py) : en mode serveur, la route exposerait les logs de la passerelle.
Le rapport est masqué ici, AVANT de quitter le client : il est fait pour une issue GitHub publique.
"""

import logging
import os
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import APP_VERSION, settings
from ..logging_config import LOG_FILE as _APP_LOG_FILE
from ..models.client_mode import ExportConfig, SyncStatus
from ..models.database import get_db
from ..schemas import APIResponse
from ..services.debug_report import build_report, export_summary, known_secrets, read_log_tail, recent_problems

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/debug", tags=["Debug (Client Mode)"])

# Lu à chaque requête (remplaçable par les tests)
LOG_FILE: Path = _APP_LOG_FILE


def _environment() -> dict[str, Any]:
    return {
        "mode": "client",
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        # Type de base seulement, jamais l'URL (elle peut porter un mot de passe)
        "database": "postgresql" if "postgresql" in settings.DATABASE_URL else "sqlite",
        "timezone": os.environ.get("TZ") or time.strftime("%Z"),
        "docker": Path("/.dockerenv").exists(),
    }


async def _sync_statuses(db: AsyncSession) -> list[dict[str, Any]]:
    """Statuts de synchro groupés par PDL (même forme que GET /sync/status)."""
    rows = (await db.execute(select(SyncStatus).order_by(SyncStatus.usage_point_id))).scalars().all()
    by_pdl: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = by_pdl.setdefault(row.usage_point_id, {"usage_point_id": row.usage_point_id, "sync_types": {}})
        entry["sync_types"][f"{row.data_type}_{row.granularity.value}"] = {
            "status": row.status.value,
            "last_sync_at": row.last_sync_at.isoformat() if row.last_sync_at else None,
            "next_sync_at": row.next_sync_at.isoformat() if row.next_sync_at else None,
            "oldest_data_date": row.oldest_data_date.isoformat() if row.oldest_data_date else None,
            "newest_data_date": row.newest_data_date.isoformat() if row.newest_data_date else None,
            "total_records": row.total_records,
            "error_message": row.error_message,
        }
    return list(by_pdl.values())


@router.get("/report", response_model=APIResponse)
async def get_debug_report(db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """Rapport de debug masqué : versions, environnement, synchros, exports, dernières erreurs du log."""
    from ..scheduler import scheduler

    exports = (await db.execute(select(ExportConfig).order_by(ExportConfig.name))).scalars().all()
    # Valeurs secrètes connues : retirées même là où aucun motif ne les reconnaît (log, message d'erreur)
    secrets = known_secrets(settings.DATABASE_URL, settings.MED_CLIENT_SECRET, settings.SECRET_KEY, configs=exports)
    report = build_report(
        version=APP_VERSION,
        environment=_environment(),
        sync_statuses=await _sync_statuses(db),
        last_scheduled_sync=scheduler.last_sync_run,
        exports=export_summary(exports),
        problems=recent_problems(read_log_tail(LOG_FILE), extra_secrets=secrets),
        generated_at=datetime.now(UTC),
        extra_secrets=secrets,
    )
    logger.info("[DEBUG] Rapport de debug généré")
    return APIResponse(success=True, data=report)
