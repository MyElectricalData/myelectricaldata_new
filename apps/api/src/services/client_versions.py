"""Versions des clients qui appellent la passerelle (MED-249).

Chaque appel d'un outil (client_secret en Bearer, ou JWT obtenu par POST /accounts/token et envoyé dans
l'en-tête Authorization, cas de Home Assistant ; jamais le cookie du navigateur) porte un User-Agent ;
son premier jeton donne la famille de l'outil (`MyElectricalData-Client`, `HomeAssistant`,
`python-requests`…) et sa version. On garde UNE ligne par (utilisateur, famille) dans
`user_client_versions`, pour l'administration.

Chemin chaud de l'auth (MED-156, MED-240) : la capture n'émet aucune requête SQL dans la requête. Elle
parse l'en-tête, consulte un throttle en mémoire (par worker) et planifie une écriture de fond sur sa
propre session courte, jamais celle de la requête. Tout est best-effort : une panne (en-tête illisible,
base indisponible, file pleine) est avalée et ne touche jamais l'authentification.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Optional

from sqlalchemy import select

from ..models import database
from ..models.user_client_version import UserClientVersion
from .upsert import conflict_target, dialect_insert

logger = logging.getLogger(__name__)

FAMILY_MAX = 64
VERSION_MAX = 32
USER_AGENT_MAX = 256

# Une écriture par (utilisateur, famille) et par heure au plus, sauf changement de version.
RECORD_INTERVAL_SECONDS = 3600
# Borne mémoire du throttle (par worker) : au-delà, il est vidé (une écriture de plus par client, rien de grave).
THROTTLE_MAX_ENTRIES = 50_000
# Écritures de fond simultanées par worker. Après un redémarrage, le throttle est vide : la première
# rafale d'un quart d'heure voudrait une écriture par utilisateur, en même temps, sur le pool PG (MED-240).
# Au-delà, l'écriture est abandonnée et l'entrée du throttle effacée : elle sera retentée au prochain appel.
MAX_INFLIGHT_WRITES = 4
# Familles retenues par utilisateur : le premier jeton du User-Agent est libre, un compte authentifié pourrait
# sinon créer des lignes à volonté en le variant. Une famille de plus que le plafond est ignorée.
MAX_FAMILIES_PER_USER = 20

# Navigateurs : l'UA ne dit rien de l'outil (front web, pages ouvertes à la main).
BROWSER_FAMILIES = frozenset({"mozilla", "opera"})

_NUMERIC_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*")
_VERSION_PREFIX = re.compile(r"([0-9]+(?:\.[0-9]+)*)(.*)", re.DOTALL)

# myelectricaldata_new de 1.9.0 à 1.22.0 et la 2.0.0 envoient tous `MyElectricalData-Client/1.0` (codé en dur,
# mêmes appels, aucun en-tête X-MED) : indiscernables. Le client V1 (myelectricaldata_import) n'envoie pas ce User-Agent.
MED_CLIENT_FAMILY = "MyElectricalData-Client"
AMBIGUOUS_MED_VERSION = "1.0"


@dataclass(frozen=True)
class ClientInfo:
    family: str
    version: str
    user_agent: str
    ambiguous: bool


def _clean(value: str, limit: int) -> str:
    """Retire les caractères de contrôle (journal, admin) puis tronque."""
    return "".join(c for c in value if ord(c) >= 32 and ord(c) != 127)[:limit]


def is_ambiguous(family: str, version: str) -> bool:
    return family == MED_CLIENT_FAMILY and version == AMBIGUOUS_MED_VERSION


def is_comparable(family: str) -> bool:
    """Vrai si les numéros de version de la famille sont ceux de la passerelle.

    Seul `MyElectricalData-Client` suit APP_VERSION. Le User-Agent de HomeAssistant donne la version de Home
    Assistant, ceux des scripts leur propre numéro : les dire « obsolètes » face à la passerelle serait faux.
    """
    return family == MED_CLIENT_FAMILY


def _numeric_version(version: str) -> Optional[tuple[int, ...]]:
    # ASCII seulement : "²".isdigit() est vrai mais int("²") lève, et la version vient d'un en-tête libre
    if not _NUMERIC_VERSION.fullmatch(version):
        return None
    return tuple(int(p) for p in version.split("."))


def version_sort_key(version: str) -> tuple[tuple[int, ...], bool, str]:
    """Clé de tri d'une version libre (2.9 < 2.50) ; à trier en `reverse` pour avoir la plus récente d'abord.

    Un suffixe (`2.50.0rc1`, `2026.1.0b3`) passe sous la version finale. Sans numéro lisible : après toutes les
    autres, la version absente en tout dernier.
    """
    match = _VERSION_PREFIX.fullmatch(version)
    if match is None:
        return (), False, version
    return tuple(int(part) for part in match[1].split(".")), not match[2], match[2]


def is_up_to_date(family: str, version: str, latest: str) -> bool:
    """Repère « à jour » face à la version de la passerelle (`latest`).

    MyElectricalData-Client : >= (le client peut avoir un patch d'avance sur la passerelle). Autres familles :
    égalité seulement, leurs numéros (Home Assistant, scripts) ne sont pas ceux de la passerelle. `1.0` ambigu :
    jamais à jour (une version de 1.9.0 à 2.0.0, toutes antérieures à 2.0.1).
    """
    if not version or is_ambiguous(family, version):
        return False
    if version == latest:
        return True
    if family != MED_CLIENT_FAMILY:
        return False
    mine, theirs = _numeric_version(version), _numeric_version(latest)
    return mine is not None and theirs is not None and mine >= theirs


def parse_client_ua(user_agent: Optional[str]) -> Optional[ClientInfo]:
    """Famille et version du premier jeton du User-Agent ; None si absent ou navigateur."""
    if not user_agent:
        return None
    cleaned = _clean(user_agent, USER_AGENT_MAX)
    token = cleaned.strip().split(" ", 1)[0] if cleaned.strip() else ""
    if not token:
        return None
    family, _, version = token.partition("/")
    family = family[:FAMILY_MAX]
    version = version[:VERSION_MAX]
    if not family or family.lower() in BROWSER_FAMILIES:
        return None
    return ClientInfo(family=family, version=version, user_agent=cleaned, ambiguous=is_ambiguous(family, version))


# (user_id, famille) -> (version, instant du dernier enregistrement)
_throttle: dict[tuple[str, str], tuple[str, float]] = {}
# Références fortes : asyncio ne garde qu'une référence faible aux tâches créées.
_pending: set[asyncio.Task[None]] = set()


def reset_throttle() -> None:
    _throttle.clear()


def should_record(user_id: str, info: ClientInfo, now: Optional[float] = None) -> bool:
    """Vrai (et note l'instant) si cette version doit être écrite : nouvelle, changée, ou vue il y a >= 1 h."""
    now = time.monotonic() if now is None else now
    key = (user_id, info.family)
    previous = _throttle.get(key)
    if previous is not None and previous[0] == info.version and now - previous[1] < RECORD_INTERVAL_SECONDS:
        return False
    if previous is None and len(_throttle) >= THROTTLE_MAX_ENTRIES:
        _throttle.clear()
    _throttle[key] = (info.version, now)
    return True


def _forget(user_id: str, info: ClientInfo) -> None:
    _throttle.pop((user_id, info.family), None)


async def record_client_version(user_id: str, info: ClientInfo, now: Optional[datetime] = None) -> None:
    """Upsert de la ligne (utilisateur, famille) sur une session dédiée ; toute erreur est avalée."""
    try:
        seen = now or datetime.now(UTC)
        async with database.async_session_maker() as session:
            known = (
                await session.execute(
                    select(UserClientVersion.family).where(UserClientVersion.user_id == user_id).limit(MAX_FAMILIES_PER_USER)
                )
            ).scalars().all()
            if info.family not in known and len(known) >= MAX_FAMILIES_PER_USER:
                return None
            stmt = dialect_insert(session, UserClientVersion).values(
                user_id=user_id,
                family=info.family,
                version=info.version,
                user_agent=info.user_agent,
                first_seen=seen,
                last_seen=seen,
            )
            stmt = stmt.on_conflict_do_update(
                **conflict_target(session, "uq_user_client_versions", ("user_id", "family")),
                set_={
                    "version": stmt.excluded.version,
                    "user_agent": stmt.excluded.user_agent,
                    "last_seen": stmt.excluded.last_seen,
                },
            )
            await session.execute(stmt)
            await session.commit()
    except Exception as exc:  # best-effort : jamais d'effet sur l'appelant
        # Écriture ratée (pool saturé, base indisponible) : sans ceci, le throttle garderait l'instant noté par
        # should_record() et l'utilisateur ne serait retenté qu'une heure plus tard.
        _forget(user_id, info)
        logger.warning("[CLIENT_VERSIONS] écriture ignorée (%s): %s", info.family, type(exc).__name__)
    return None


async def _record_safely(user_id: str, info: ClientInfo) -> None:
    # record_client_version avale déjà ses erreurs (et oublie l'entrée du throttle) ; ce filet couvre le reste
    # (annulation exclue : CancelledError n'est pas une Exception).
    try:
        await record_client_version(user_id, info)
    except Exception as exc:
        _forget(user_id, info)
        logger.warning("[CLIENT_VERSIONS] écriture en échec (%s): %s", info.family, type(exc).__name__)


def capture_client_version(request: Any, user: Any) -> None:
    """Planifie l'enregistrement de la version du client de cette requête. Synchrone, sans SQL, jamais bloquant."""
    try:
        info = parse_client_ua(request.headers.get("user-agent"))
        if info is None:
            return None
        user_id = str(user.id)
        loop = asyncio.get_running_loop()
        if not should_record(user_id, info):
            return None
        if len(_pending) >= MAX_INFLIGHT_WRITES:
            _forget(user_id, info)
            return None
        task = loop.create_task(_record_safely(user_id, info))
        _pending.add(task)
        task.add_done_callback(_pending.discard)
    except Exception as exc:
        logger.debug("[CLIENT_VERSIONS] capture ignorée: %s", type(exc).__name__)
    return None


async def drain() -> None:
    """Attend les écritures de fond en cours (tests, arrêt propre)."""
    while _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)
