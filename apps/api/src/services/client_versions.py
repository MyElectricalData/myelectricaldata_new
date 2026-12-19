"""Versions des clients qui appellent la passerelle (MED-249).

Chaque appel d'un outil (client_secret en Bearer, ou JWT obtenu par POST /accounts/token et envoyé dans
l'en-tête Authorization, cas de Home Assistant ; jamais le cookie du navigateur) porte un User-Agent ;
son premier jeton donne la famille de l'outil (`MyElectricalData-Client`, `HomeAssistant`,
`python-requests`…) et sa version. On garde UNE ligne par (utilisateur, famille) dans
`user_client_versions`, pour l'administration.

Chemin chaud de l'auth (MED-156, MED-240) : la capture n'émet aucune requête SQL ni aucun appel Valkey dans
la requête. Elle parse l'en-tête, consulte un throttle en mémoire (par worker) et dépose l'écriture dans une
file bornée, vidée par UN écrivain de fond par worker, sur sa propre session courte (MED-258 : une connexion
PG au plus par worker pour ces écritures, au lieu de quatre).

Dédoublonnage entre workers et pods (MED-258) : avant d'écrire, l'écrivain réserve
`client_version:{user}:{famille}:{version}` dans Valkey (`SET NX EX 3600`) ; seul le gagnant écrit. Valkey
absent ou en panne : rien n'est écrit et le throttle local est gardé (pas de nouvel essai à chaque appel
pendant la panne). Écriture PG ratée : la clé est rendue et le throttle oublié, pour un nouvel essai.

Tout est best-effort : une panne (en-tête illisible, Valkey ou base indisponible, file pleine) est avalée et
ne touche jamais l'authentification.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Optional

from sqlalchemy import select

from ..models import database
from ..models.user_client_version import UserClientVersion
from .cache import cache_service
from .upsert import conflict_target, dialect_insert

logger = logging.getLogger(__name__)

FAMILY_MAX = 64
VERSION_MAX = 32
USER_AGENT_MAX = 256

# Une écriture par (utilisateur, famille) et par heure au plus, sauf changement de version.
RECORD_INTERVAL_SECONDS = 3600
# Borne mémoire du throttle (par worker) : au-delà, il est vidé (une écriture de plus par client, rien de grave).
THROTTLE_MAX_ENTRIES = 50_000
# Écritures en attente par worker, vidées une à une par un seul écrivain (MED-258 : une session PG à la fois).
# Après un redémarrage, le throttle est vide et la première rafale :00/:30 veut une écriture par compte (banc
# MED-240 : 60 comptes sur 3 workers). Au-delà, la capture est abandonnée AVANT toute réservation Valkey et
# l'entrée du throttle effacée : elle sera retentée au prochain appel du compte (environ 30 min plus tard).
WRITE_QUEUE_MAX = 256
# Préfixe de la réservation partagée (Valkey) d'une version, posée pour RECORD_INTERVAL_SECONDS.
SHARED_KEY_PREFIX = "client_version"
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
# Écritures en attente de l'écrivain unique du worker : (user_id, version, instant de la capture).
_queue: deque[tuple[str, ClientInfo, float]] = deque()
# Écrivain en cours (référence forte : asyncio ne garde qu'une référence faible aux tâches créées).
_writer: Optional[asyncio.Task[None]] = None
# Horloge du throttle et de la réservation partagée (remplacée par les tests).
_clock = time.monotonic


def reset_throttle() -> None:
    _throttle.clear()


def should_record(user_id: str, info: ClientInfo, now: Optional[float] = None) -> bool:
    """Vrai (et note l'instant) si cette version doit être écrite : nouvelle, changée, ou vue il y a >= 1 h."""
    now = _clock() if now is None else now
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


def shared_key(user_id: str, info: ClientInfo) -> str:
    # La version est dans la clé : un changement de version dans l'heure reste écrit, comme should_record().
    return f"{SHARED_KEY_PREFIX}:{user_id}:{info.family}:{info.version}"


def _shared_ttl_ms(captured_at: Optional[float]) -> int:
    """Durée de la réservation : jusqu'à l'instant de la CAPTURE + 1 h, pas de l'écriture (MED-258, revue).

    Le throttle local est noté à la capture ; la clé n'est posée qu'après l'attente dans la file. Avec la même
    durée, la clé survivrait de quelques secondes au throttle : les clients appelant pile à :00 et :30, l'appel
    suivant passerait le throttle, échouerait sur la clé encore vivante et réarmerait le throttle pour une
    heure de plus (une écriture toutes les deux heures). Une seconde au moins.
    """
    elapsed = 0.0 if captured_at is None else max(0.0, _clock() - captured_at)
    return max(1000, int((RECORD_INTERVAL_SECONDS - elapsed) * 1000))


async def claim_shared(user_id: str, info: ClientInfo, captured_at: Optional[float] = None) -> bool:
    """Réserve l'écriture de cette version pour une heure, tous workers et pods confondus (SET NX PX).

    Faux si un autre worker l'a déjà réservée, ou si Valkey est absent ou en panne (consigne MED-135 : pas
    d'écriture sans réservation partagée ; Valkey KO rend de toute façon la passerelle inutilisable).
    """
    client = cache_service.redis_client
    if client is None:
        return False
    try:
        return bool(await client.set(shared_key(user_id, info), "1", nx=True, px=_shared_ttl_ms(captured_at)))
    except Exception as exc:
        logger.warning("[CLIENT_VERSIONS] réservation Valkey impossible (%s): %s", info.family, type(exc).__name__)
        return False


async def _release_shared(user_id: str, info: ClientInfo) -> None:
    """Rend la réservation après une écriture ratée : sinon le compte serait perdu une heure pour tous les workers."""
    client = cache_service.redis_client
    if client is None:
        return None
    try:
        await client.delete(shared_key(user_id, info))
    except Exception as exc:
        logger.warning("[CLIENT_VERSIONS] réservation non rendue (%s): %s", info.family, type(exc).__name__)
    return None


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
        # should_record() et la réservation partagée masquerait le compte une heure à tous les workers.
        _forget(user_id, info)
        await _release_shared(user_id, info)
        logger.warning("[CLIENT_VERSIONS] écriture ignorée (%s): %s", info.family, type(exc).__name__)
    return None


async def _write_one(user_id: str, info: ClientInfo, captured_at: float) -> None:
    # Fonctions lues dans le module à chaque appel (les tests les remplacent).
    try:
        if not await claim_shared(user_id, info, captured_at):
            # Déjà écrite par un autre worker dans l'heure, ou Valkey KO : throttle local gardé.
            return None
        await record_client_version(user_id, info)
    except Exception as exc:  # filet : une erreur imprévue ne doit pas tuer l'écrivain (file bloquée)
        _forget(user_id, info)
        logger.warning("[CLIENT_VERSIONS] écriture en échec (%s): %s", info.family, type(exc).__name__)
    return None


async def _run_writer() -> None:
    # Pas d'await entre le test de la file vide et la fin de la tâche : une capture voit soit l'écrivain en
    # attente (il reprendra son élément), soit l'écrivain terminé (elle en relance un).
    while _queue:
        user_id, info, captured_at = _queue.popleft()
        await _write_one(user_id, info, captured_at)


def _adopt_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Oublie l'écrivain et la file d'une boucle précédente (fermée : cas des tests, une boucle par test)."""
    global _writer
    if _writer is not None and _writer.get_loop() is not loop:
        for user_id, info, _captured_at in _queue:
            _forget(user_id, info)
        _queue.clear()
        _writer = None
    return None


def _ensure_writer(loop: asyncio.AbstractEventLoop) -> None:
    global _writer
    if _writer is None or _writer.done():
        _writer = loop.create_task(_run_writer())
    return None


def capture_client_version(request: Any, user: Any) -> None:
    """Dépose l'enregistrement de la version du client de cette requête. Synchrone, sans SQL ni Valkey."""
    try:
        info = parse_client_ua(request.headers.get("user-agent"))
        if info is None:
            return None
        user_id = str(user.id)
        loop = asyncio.get_running_loop()
        captured_at = _clock()
        if not should_record(user_id, info, captured_at):
            return None
        _adopt_loop(loop)
        if len(_queue) >= WRITE_QUEUE_MAX:
            _forget(user_id, info)
            return None
        _queue.append((user_id, info, captured_at))
        _ensure_writer(loop)
    except Exception as exc:
        logger.debug("[CLIENT_VERSIONS] capture ignorée: %s", type(exc).__name__)
    return None


async def drain() -> None:
    """Attend que l'écrivain ait vidé la file (tests, arrêt propre)."""
    loop = asyncio.get_running_loop()
    while _writer is not None and not _writer.done() and _writer.get_loop() is loop:
        await asyncio.gather(_writer, return_exceptions=True)
