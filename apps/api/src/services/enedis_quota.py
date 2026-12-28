"""Plafond horaire des appels Enedis de la passerelle (MED-131).

Enedis limite chaque API à 5 appels/s ET 1000 appels/h pour TOUT le client_id de la passerelle. Le 5/s
est tenu par `RateLimiter` (adapters/enedis.py, file bornée MED-176) et le créneau partagé de
`enedis_admission` (MED-174) ; ce module tient l'heure :

- un compteur par API et par heure UTC, partagé par tous les processus dans Valkey (repli en mémoire si
  Valkey est absent ou en panne : une panne Valkey ne coupe jamais le service), consulté AVANT l'appel ;
- une réserve pour les jours récents (MED-190) : un appel de mesure est « récent » s'il couvre J-3 à J-1
  (`call_class`), « historique » sinon. L'historique est refusé (`history_budget`) dès que le total de l'heure
  atteint `limite - ENEDIS_RECENT_HOURLY_RESERVE`, le récent passe jusqu'à la limite : un import d'historique ne
  bloque plus la synchro du matin ;
- une part du plafond ouverte aux courbes de charge historiques (`load_curve_budget`), pour qu'un premier import
  ne vide pas l'heure ; les courbes récentes n'y sont pas comptées ;
- des heures de pointe UTC (`ENEDIS_PEAK_HOURS_UTC`, MED-228) où l'historique est refusé en entier, jusqu'à la fin
  de la fenêtre : la demande des jours récents sature seule le plafond le matin. Le refus garde une raison que
  les clients diffèrent sans suspendre leur synchro : `load_curve_budget` pour une courbe (comprise depuis 2.17),
  `history_budget` pour le reste (les clients 2.17 à 2.36 la lisent comme un refus de quota : son `retry_at` reste
  l'heure suivante, pour ne pas les suspendre jusqu'à la fin de la fenêtre), et se compte à part
  (`refused_peak_hours`) ;
- une pause après un 429 d'Enedis : jusqu'à l'heure annoncée (en-tête Retry-After, ou « Call threshold
  allowed on HH:MM:SS » dans le corps, heure de Paris), sinon ENEDIS_429_PAUSE_SECONDS ;
- une mesure durable : synthèse de l'heure écoulée (`[ENEDIS STATS]`) et corps du premier 429 de l'heure
  (`[ENEDIS 429]`), les logs de prod tournant en moins de 2 h 30 ; la synthèse est aussi poussée dans la liste
  Valkey `enedis:stats:hourly` (MED-217, une entrée par pod et par heure, ~14 jours), lisible après le pic.

Un refus local lève `EnedisRateLimited` (statut 429, `retry_at`) sans appeler Enedis ni consommer le quota : un
refus après comptage est compensé (décrément), sinon des centaines de refus d'historique par heure gonfleraient
le total et videraient la réserve des jours récents.
"""

import asyncio
import json
import logging
import math
import os
import re
import socket
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from redis.exceptions import RedisError

from ..config import settings

logger = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")
KEY_PREFIX = "enedis:quota"
COUNTER_TTL_SECONDS = 2 * 3600
# Synthèses horaires durables (MED-217) : une entrée JSON par pod et par heure, la plus récente en tête.
# 24 h x 14 jours x 2 pods : au moins 10 jours lisibles, avec de la marge pour un pod de plus pendant un rollout
STATS_HISTORY_KEY = "enedis:stats:hourly"
STATS_HISTORY_MAX = 24 * 14 * 2
# Une heure de reprise lue chez Enedis au-delà de cette durée est tenue pour suspecte : le quota est horaire
MAX_PAUSE = timedelta(hours=2)
_THRESHOLD = re.compile(r"allowed on\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", re.IGNORECASE)
# Pannes Valkey qui font retomber sur la mémoire locale. ConnectionError builtin hérite d'OSError ;
# une commande inconnue (AttributeError) reste une erreur de programmation et remonte
_STORE_ERRORS = (RedisError, OSError)


def now() -> datetime:
    """Horloge UTC du module (remplacée dans les tests)."""
    return datetime.now(UTC)


RECENT = "recent"
HISTORY = "history"


class EnedisRateLimited(Exception):
    """Appel Enedis refusé localement : plafond horaire, budget de l'historique, budget des courbes ou pause après
    un 429."""

    status = 429

    def __init__(self, retry_at: datetime, reason: str = "hourly_limit") -> None:
        super().__init__(f"Enedis call withheld by the gateway ({reason}) until {retry_at.isoformat()}")
        self.retry_at = retry_at
        self.reason = reason


# État local du processus : repli des compteurs et des pauses, et statistiques de l'heure courante
_counts: dict[str, int] = {}
# Dernière valeur connue de chaque compteur (lue dans Valkey, ou avancée en mémoire pendant une panne) :
# une panne en cours d'heure repart de là et non de zéro, et son décompte est réintégré au retour de Valkey
_mirror: dict[str, int] = {}
_outage: set[str] = set()  # compteurs avancés en mémoire pendant une panne de Valkey, à réintégrer
# Compensations (DECR) que Valkey n'a pas reçues : retranchées des lectures, rejouées au prochain incrément réussi
_pending_decr: dict[str, int] = {}
_pauses: dict[str, int] = {}
_stats: dict[str, dict[str, int]] = {}
_stats_hour: datetime | None = None
# Publications de synthèse détachées de la requête qui bascule l'heure (revue MED-217) : référence forte, sinon
# une tâche que plus personne n'attend peut être ramassée en cours de route
_publishing: set["asyncio.Task[None]"] = set()
_logged_429_hour: datetime | None = None


def reset() -> None:
    """Vide l'état local (tests, redémarrage à chaud)."""
    global _stats_hour, _logged_429_hour
    _counts.clear()
    _mirror.clear()
    _outage.clear()
    _pending_decr.clear()
    _pauses.clear()
    _stats.clear()
    _stats_hour = None
    _logged_429_hour = None


def api_of(url: str) -> str | None:
    """API Enedis d'une URL (premier segment du chemin), None pour l'OAuth qui n'est pas plafonné."""
    first = urlparse(url).path.strip("/").split("/", 1)[0]
    if not first or first.startswith("oauth"):
        return None
    return first


def call_class(params: Any, today: date | None = None) -> str:
    """Classe d'un appel (MED-190) : RECENT si sa fin exclue dépasse aujourd'hui (Paris) - ENEDIS_RECENT_DAYS.

    `dateFin` (API Enedis récente) prime sur `end` (ancienne API). Sans date de fin lisible (contrat, adresse,
    OAuth) ou fenêtre désactivée : RECENT, comportement d'avant MED-190.
    """
    days = settings.ENEDIS_RECENT_DAYS
    if days <= 0 or not isinstance(params, Mapping):
        return RECENT
    raw = params.get("dateFin")
    if raw is None:
        raw = params.get("end")
    if raw is None:
        return RECENT
    try:
        end = date.fromisoformat(str(raw)[:10])
    except ValueError:
        return RECENT
    if today is None:
        today = now().astimezone(PARIS).date()
    return RECENT if end > today - timedelta(days=days) else HISTORY


def is_load_curve(url: str) -> bool:
    path = urlparse(url).path
    return "courbe_de_charge" in path or "load_curve" in path


def _hour_start(instant: datetime) -> datetime:
    return instant.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _counter_key(hour: datetime, api: str) -> str:
    return f"{KEY_PREFIX}:{hour:%Y%m%d%H}:{api}"


def _pause_key(api: str) -> str:
    return f"{KEY_PREFIX}:pause:{api}"


def _store() -> Any:
    from .cache import cache_service

    return cache_service.redis_client


def _store_failed(action: str, error: BaseException) -> None:
    logger.warning(f"[ENEDIS QUOTA] Valkey indisponible ({action}) : repli en mémoire locale ({error})")


async def _get_int(key: str, local: dict[str, int]) -> int:
    client = _store()
    if client is not None:
        try:
            value = await client.get(key)
            return max(0, (int(value) if value is not None else 0) - _pending_decr.get(key, 0))
        except _STORE_ERRORS as e:
            _store_failed("lecture", e)
    return local.get(key, 0)


async def _incr(key: str) -> int:
    """Incrémente et rend la nouvelle valeur : atomique dans Valkey, entre coroutines comme entre processus.

    Valkey en panne : le compteur continue en mémoire À PARTIR de la dernière valeur connue (revue MED-131 :
    repartir de zéro laissait passer un second plafond complet pendant la panne). Au retour de Valkey, si le
    décompte local a dépassé la valeur distante, il la remplace : les appels faits pendant la panne comptent.
    """
    client = _store()
    if client is not None:
        try:
            value = int(await client.incr(key))
            if pending := _pending_decr.get(key, 0):
                value = int(await client.decrby(key, pending))
                del _pending_decr[key]
            if key in _outage:
                _outage.discard(key)
                known = _mirror.get(key, 0)
                if known >= value:
                    value = known + 1
                    await client.set(key, value, ex=COUNTER_TTL_SECONDS)
                else:
                    await client.expire(key, COUNTER_TTL_SECONDS)
            else:
                await client.expire(key, COUNTER_TTL_SECONDS)
            _mirror[key] = value
            return value
        except _STORE_ERRORS as e:
            _store_failed("compteur", e)
    _counts[key] = max(_counts.get(key, 0), _mirror.get(key, 0)) + 1
    _mirror[key] = _counts[key]
    if client is not None:
        _outage.add(key)
    return _counts[key]


async def _decr(key: str) -> None:
    """Compense un incrément refusé (MED-190), dans Valkey si l'incrément y a eu lieu, sinon en mémoire.

    Valkey qui tombe entre l'incrément et sa compensation : la compensation reste due (`_pending_decr`) et part
    avec le prochain incrément réussi (revue MED-190), sinon le compteur partagé garderait ce refus jusqu'à la
    fin de l'heure et rognerait la réserve des jours récents.
    """
    client = _store()
    if client is not None and key not in _outage:
        try:
            _mirror[key] = int(await client.decr(key))
            return
        except _STORE_ERRORS as e:
            _store_failed("compensation", e)
            _pending_decr[key] = _pending_decr.get(key, 0) + 1
    for local in (_counts, _mirror):
        if key in local:
            local[key] = max(0, local[key] - 1)


async def _pause_until(api: str, current: datetime) -> datetime | None:
    key = _pause_key(api)
    epoch = await _get_int(key, _pauses)
    if epoch and epoch > current.timestamp():
        return datetime.fromtimestamp(epoch, UTC)
    return None


async def _set_pause(api: str, until: datetime, current: datetime) -> None:
    key = _pause_key(api)
    epoch = math.ceil(until.timestamp())
    seconds = max(1, math.ceil(epoch - current.timestamp()))
    client = _store()
    if client is not None:
        try:
            await client.set(key, epoch, ex=seconds)
            return
        except _STORE_ERRORS as e:
            _store_failed("pause", e)
    _pauses[key] = epoch


def _stat(api: str, bucket: str) -> None:
    family = _stats.setdefault(api, {})
    family[bucket] = family.get(bucket, 0) + 1


async def _roll_hour(current: datetime) -> None:
    """Au changement d'heure, journalise la synthèse de l'heure écoulée (une ligne) et repart à zéro.

    Course (MED-217, vue en prod : deux lignes `08:00 UTC` par pod) : tout l'échange d'état (heure, statistiques,
    miroir des compteurs de l'heure écoulée) se fait AVANT le premier `await`. Une coroutine qui entre pendant la
    lecture de `gateway_total` voit donc déjà la nouvelle heure et ne journalise rien, et les `_stat` comptés
    pendant ce temps vont dans la nouvelle heure sans être effacés. Pas de verrou sur le chemin des appels.
    """
    global _stats_hour
    hour = _hour_start(current)
    if _stats_hour is None:
        _stats_hour = hour
        return
    if hour == _stats_hour:
        return
    ended = _stats_hour
    stats = {api: dict(buckets) for api, buckets in _stats.items()}
    ended_prefix = _counter_key(ended, "")
    known = {k: v for k, v in _mirror.items() if k.startswith(ended_prefix)}
    pending = {k: v for k, v in _pending_decr.items() if k.startswith(ended_prefix)}
    _stats.clear()
    for local in (_counts, _mirror, _pending_decr):
        for key in [k for k in local if not k.startswith(_counter_key(hour, ""))]:
            del local[key]
    _outage.intersection_update(_mirror)
    _stats_hour = hour
    # Plus aucun état partagé touché au-delà : seulement des lectures et écritures sur les copies ci-dessus
    if stats:
        # L'heure est déjà basculée : une annulation de la requête ici (enedis_admission annule la tâche partagée
        # quand son dernier client abandonne) perdrait la synthèse pour de bon. La publication vit donc dans sa
        # propre tâche, que `shield` laisse finir si l'appelant est annulé ; sinon on l'attend comme avant.
        task = asyncio.ensure_future(_publish_stats(ended, stats, known, pending))
        _publishing.add(task)
        task.add_done_callback(_publishing.discard)
        await asyncio.shield(task)


async def _ended_total(key: str, known: dict[str, int], pending: dict[str, int]) -> int:
    """Total de l'heure écoulée : Valkey, sinon la dernière valeur connue capturée à la bascule."""
    client = _store()
    if client is not None:
        try:
            value = await client.get(key)
            return max(0, (int(value) if value is not None else 0) - pending.get(key, 0))
        except _STORE_ERRORS as e:
            _store_failed("lecture", e)
    return known.get(key, 0)


async def _publish_stats(
    ended: datetime, stats: dict[str, dict[str, int]], known: dict[str, int], pending: dict[str, int]
) -> None:
    """Ligne `[ENEDIS STATS]` et entrée durable dans la liste Valkey `STATS_HISTORY_KEY` (MED-217).

    Les logs du pod et la liste des WARNING de Valkey tournent en moins de 3 h : les STATS du pic de 04-07 h UTC
    étaient perdues avant 10 h Paris. Une seule liste réécrite chaque heure reste récente pour l'éviction LRU de
    Valkey, bornée par LTRIM. Une panne Valkey est journalisée et avalée : la ligne de log reste la trace.
    """
    host = socket.gethostname()
    pid = os.getpid()
    apis: dict[str, dict[str, int]] = {}
    families = []
    for api, buckets in sorted(stats.items()):
        total = await _ended_total(_counter_key(ended, api), known, pending)
        apis[api] = {**buckets, "gateway_total": total}
        detail = " ".join(f"{bucket}={count}" for bucket, count in sorted(buckets.items()))
        families.append(f"{api} {detail} gateway_total={total}")
    # WARNING et non INFO : la liste INFO des logs dans Valkey (MED-89) garde 1000 lignes et tourne en moins
    # de 2 h 30 en prod, celle des WARNING en garde 5000. pid=1 sur tous les pods : host les distingue
    logger.warning(f"[ENEDIS STATS] {ended:%Y-%m-%d %H:%M} UTC host={host} pid={pid} " + " ; ".join(families))
    client = _store()
    if client is None:
        return
    entry = json.dumps({"hour": ended.isoformat(), "host": host, "pid": pid, "apis": apis}, sort_keys=True)
    try:
        await client.lpush(STATS_HISTORY_KEY, entry)
        await client.ltrim(STATS_HISTORY_KEY, 0, STATS_HISTORY_MAX - 1)
    except _STORE_ERRORS as e:
        _store_failed(f"écriture de {STATS_HISTORY_KEY}", e)


def _refuse(api: str, reason: str, retry_at: datetime, stat: str | None = None) -> None:
    """Refus local compté dans la synthèse (`refused_<stat ou raison>` en plus de `short_circuit`), puis levé."""
    _stat(api, "short_circuit")
    _stat(api, f"refused_{stat or reason}")
    raise EnedisRateLimited(retry_at, reason=reason)


def _peak_window() -> tuple[int, int] | None:
    """Fenêtre de pointe (heure de début, heure de fin exclue) lue dans ENEDIS_PEAK_HOURS_UTC, None sans fenêtre."""
    raw = str(settings.ENEDIS_PEAK_HOURS_UTC or "").strip()
    start, sep, end = raw.partition("-")
    if not sep:
        return None
    try:
        first, last = int(start), int(end)
    except ValueError:
        return None
    if not (0 <= first <= 23 and 0 <= last <= 23) or first == last:
        return None
    return first, last


def _peak_end(current: datetime) -> datetime | None:
    """Fin de la fenêtre de pointe qui contient `current` (UTC), None hors fenêtre."""
    window = _peak_window()
    if window is None:
        return None
    first, last = window
    instant = current.astimezone(UTC)
    end = instant.replace(hour=last, minute=0, second=0, microsecond=0)
    if first < last:
        return end if first <= instant.hour < last else None
    # Fenêtre qui passe minuit : du soir (fin le lendemain) ou du petit matin (fin le jour même)
    if instant.hour >= first:
        return end + timedelta(days=1)
    return end if instant.hour < last else None


def _check_peak(api: str, url: str, current: datetime, call_class: str) -> None:
    """Refuse l'historique pendant les heures de pointe (MED-228), sans lire ni toucher aux compteurs.

    Une courbe garde la raison `load_curve_budget`, différée par tous les clients depuis 2.17, et `retry_at` = fin
    de la fenêtre. Le reste de l'historique (quotidien, puissance max) garde `history_budget`, différé depuis
    MED-190 ; mais les clients 2.17 à 2.36 suspendent toute leur synchro jusqu'au `retry_at` de ce refus (revue
    Codex) : il reste donc l'heure suivante, comme un refus de réserve avant MED-228, jamais la fin de fenêtre.
    """
    if call_class != HISTORY:
        return
    if (end := _peak_end(current)) is not None:
        if is_load_curve(url):
            _refuse(api, "load_curve_budget", end, stat="peak_hours")
        _refuse(api, "history_budget", min(end, _hour_start(current) + timedelta(hours=1)), stat="peak_hours")


def _history_cap(limit: int) -> tuple[int, str]:
    """Plafond de l'historique et raison de son refus : la limite moins la réserve des jours récents (MED-190)."""
    reserve = settings.ENEDIS_RECENT_HOURLY_RESERVE
    if 0 < reserve < limit:
        return limit - reserve, "history_budget"
    return limit, "hourly_limit"


def _caps(limit: int, url: str, call_class: str) -> tuple[int | None, int, str]:
    """Budget des courbes (historique seulement, None sinon), plafond du total et raison du refus au plafond."""
    if call_class != HISTORY:
        return None, limit, "hourly_limit"
    budget = _load_curve_budget(limit) if is_load_curve(url) else None
    cap, reason = _history_cap(limit)
    return budget, cap, reason


def _load_curve_budget(limit: int) -> int | None:
    share = settings.ENEDIS_LOAD_CURVE_HOURLY_SHARE
    if not 0 < share < 1:
        return None  # 0 ou 1 : pas de budget séparé, les courbes partagent tout le plafond
    return max(1, int(limit * share + 1e-9))


async def acquire(url: str, call_class: str = RECENT) -> str | None:
    """Autorise un appel Enedis ou lève EnedisRateLimited. Renvoie l'API comptée (None : appel non plafonné).

    Compteurs incrémentés D'ABORD puis comparés (pas de course lecture/écriture entre processus) ; un refus est
    compensé aussitôt (MED-190) et ne consomme donc rien. `call_class` (voir `call_class()`) : l'historique est
    plafonné sous la réserve des jours récents et, pour les courbes, par leur budget.
    """
    api = api_of(url)
    if api is None:
        return None
    current = now()
    await _roll_hour(current)

    await _check_pause(api, current)
    await _count(api, url, current, call_class)
    return api


async def _check_pause(api: str, current: datetime) -> None:
    pause = await _pause_until(api, current)
    if pause is not None:
        _stat(api, "short_circuit")
        raise EnedisRateLimited(pause, reason="enedis_429")


async def _count(api: str, url: str, current: datetime, call_class: str = RECENT) -> None:
    limit = settings.ENEDIS_HOURLY_LIMIT
    if limit > 0:
        hour = _hour_start(current)
        next_hour = hour + timedelta(hours=1)
        key = _counter_key(hour, api)
        curve_key = f"{key}:load_curve"
        budget, cap, reason = _caps(limit, url, call_class)
        _check_peak(api, url, current, call_class)
        if call_class == HISTORY:
            # Lecture d'abord (revue MED-190) : un historique arrivé de la file quand son plafond est déjà atteint ne
            # touche pas aux compteurs. Ses incréments provisoires (INCR puis DECR) feraient sinon dépasser la limite
            # à un appel récent concurrent, refusé en hourly_limit alors que l'historique ne partira jamais
            if budget is not None and await _get_int(curve_key, _mirror) >= budget:
                _refuse(api, "load_curve_budget", next_hour)
            if await _get_int(key, _mirror) >= cap:
                _refuse(api, reason, next_hour)
        if budget is not None and await _incr(curve_key) > budget:
            await _decr(curve_key)
            _refuse(api, "load_curve_budget", next_hour)
        if await _incr(key) > cap:
            await _decr(key)
            if budget is not None:
                await _decr(curve_key)
            _refuse(api, reason, next_hour)
    _stat(api, f"admitted_{call_class}")


async def precheck(url: str, call_class: str = RECENT) -> None:
    """Refus AVANT la file d'admission, sans rien consommer (MED-174) : pause après un 429, heure pleine.

    Lecture seule : un appel d'une API dont l'heure est pleine ne prend pas de créneau du seau global aux
    autres API. Le comptage réel (`acquire`) a lieu après l'attente du créneau, dans l'heure où l'appel part,
    et une pause armée pendant l'attente vaut donc aussi pour les appels déjà en file.
    """
    api = api_of(url)
    if api is None:
        return
    current = now()
    await _roll_hour(current)
    await _check_pause(api, current)
    limit = settings.ENEDIS_HOURLY_LIMIT
    if limit <= 0:
        return
    hour = _hour_start(current)
    next_hour = hour + timedelta(hours=1)
    key = _counter_key(hour, api)
    _check_peak(api, url, current, call_class)
    budget, cap, reason = _caps(limit, url, call_class)
    if budget is not None and await _get_int(f"{key}:load_curve", _mirror) >= budget:
        _refuse(api, "load_curve_budget", next_hour)
    if await _get_int(key, _mirror) >= cap:
        _refuse(api, reason, next_hour)


async def recheck(api: str, url: str, reserved_at: datetime, call_class: str = RECENT) -> None:
    """Contrôle de nouveau un appel déjà autorisé, une fois l'attente du 5/s passée (revue MED-131).

    Dans une rafale, des dizaines d'appels sont autorisés d'un coup puis attendent leur tour dans RateLimiter :
    si l'un d'eux reçoit un 429, ceux qui attendent ne doivent pas partir pendant la pause, et un appel qui part
    après l'heure pleine compte dans la nouvelle heure et non dans celle de sa réservation.
    """
    current = now()
    await _check_pause(api, current)
    if _hour_start(current) != _hour_start(reserved_at):
        await _roll_hour(current)
        await _count(api, url, current, call_class)


def retry_at_of(response: httpx.Response, current: datetime) -> datetime:
    """Heure de reprise annoncée par un 429 d'Enedis, sinon pause courte (ENEDIS_429_PAUSE_SECONDS)."""
    retry_at: datetime | None = None
    header = (response.headers.get("Retry-After") or "").strip()
    if header.isdigit():
        retry_at = current + timedelta(seconds=int(header))
    elif header:
        try:
            parsed = parsedate_to_datetime(header)
            retry_at = (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)
        except (TypeError, ValueError):
            retry_at = None
    if retry_at is None:
        try:
            body = response.text or ""
        except Exception:  # corps illisible (flux non lu) : pause courte
            body = ""
        if match := _THRESHOLD.search(body):
            local = current.astimezone(PARIS)
            candidate = local.replace(
                hour=int(match.group(1)), minute=int(match.group(2)), second=int(match.group(3) or 0), microsecond=0
            )
            if candidate <= local:
                candidate += timedelta(days=1)
            retry_at = candidate.astimezone(UTC)
    if retry_at is None or retry_at <= current or retry_at - current > MAX_PAUSE:
        retry_at = current + timedelta(seconds=settings.ENEDIS_429_PAUSE_SECONDS)
    return retry_at


async def record(api: str, url: str, response: httpx.Response) -> datetime | None:
    """Compte la réponse d'Enedis ; sur un 429, arme la pause et renvoie l'heure de reprise."""
    global _logged_429_hour
    _stat(api, str(response.status_code))
    if response.status_code != 429:
        return None
    current = now()
    retry_at = retry_at_of(response, current)
    await _set_pause(api, retry_at, current)
    hour = _hour_start(current)
    if _logged_429_hour != hour:
        _logged_429_hour = hour
        try:
            body = (response.text or "")[:1000]
        except Exception:
            body = "<illisible>"
        # En-têtes de la RÉPONSE seulement : ceux de la requête portent le jeton
        logger.warning(
            f"[ENEDIS 429] {urlparse(url).path} pause jusqu'à {retry_at.isoformat()} "
            f"headers={dict(response.headers)} body={body!r}"
        )
    else:
        logger.info(f"[ENEDIS 429] {urlparse(url).path} pause jusqu'à {retry_at.isoformat()}")
    return retry_at


def record_error(api: str) -> None:
    """Appel parti sans réponse HTTP (réseau, délai) : compté à part dans la synthèse."""
    _stat(api, "network_error")


def record_refusal(api: str, reason: str) -> None:
    """Refus décidé avant le quota, file pleine ou appels en vol du compte (MED-280) : `refused_<raison>` seul.

    Le routeur ne journalise plus les refus locaux, la synthèse en est donc la seule trace durable. Hors de
    `short_circuit`, qui garde son sens d'avant : les appels évités par le quota horaire ou la pause.
    """
    _stat(api, f"refused_{reason}")


async def snapshot() -> dict[str, dict[str, int]]:
    """Compteurs de l'heure courante par API, pour ce processus : statut HTTP, « short_circuit », admissions par
    classe (`admitted_recent`, `admitted_history`) et refus par raison (`refused_<raison>`, MED-190)."""
    await _roll_hour(now())
    return {api: dict(buckets) for api, buckets in _stats.items()}
