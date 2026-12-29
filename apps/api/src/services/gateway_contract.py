"""Contrat d'un PDL modifié dans le client : enregistré sur la passerelle d'abord (MED-294, issue #293).

La synchro recopie la puissance et les heures creuses de la passerelle : une saisie gardée en local seulement
serait écrasée au passage suivant. Elle part donc à la passerelle, et la base locale ne prend que ce que la
passerelle a accepté. Aucune fonction d'ici n'écrit en base : l'appelant le fait après le dernier appel réseau.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Collection
from typing import Any

import httpx

from ..adapters.myelectricaldata import MyElectricalDataAdapter, RateLimitExceededError, UsagePointsUnreadableError
from .effective_contract import FIELDS, OFFPEAK, POWER, comparables, new_mark, read_marks
from .enedis_contract import merge_offpeak_hours
from .exporters.tariff import FULL_OFFPEAK_KEY, MANUAL_KEY, SEASONS_KEY, parse_offpeak_ranges
from .sync import _is_gateway_auth_refused, _is_gateway_unavailable

logger = logging.getLogger(__name__)

# Par appel ; trois au plus (liste, écriture, relecture), sous les 60 s du proxy de l'image client
GATEWAY_TIMEOUT = 10.0

# Requête partie, réponse jamais reçue : la passerelle a pu enregistrer la saisie
_SENT_WITHOUT_ANSWER = (
    httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError
)


# Une saisie à la fois par PDL (clé : id local), de la lecture à l'écriture locale : entre deux onglets, une réponse
# tardive remettrait sinon l'ancienne valeur. En mémoire : l'image client n'a qu'un worker.
contract_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


class ContractUpdateError(Exception):
    """Saisie non enregistrée : code HTTP et message destinés à l'écran."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _split(offpeak: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Plages habituelles (tout format stocké) d'un côté, saisons et jours entièrement creux de l'autre.

    Les marques de saisie ne sont ni l'un ni l'autre (cf. effective_contract).
    """
    if isinstance(offpeak, list):
        return {"ranges": offpeak}, {}
    if not isinstance(offpeak, dict):
        return {}, {}
    extras = {key: offpeak[key] for key in (SEASONS_KEY, FULL_OFFPEAK_KEY) if key in offpeak}
    return {key: value for key, value in offpeak.items() if key not in extras and key != MANUAL_KEY}, extras


def _same_ranges(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return left == right or set(parse_offpeak_ranges(left)) == set(parse_offpeak_ranges(right))


def _same_extra(key: str, left: Any, right: Any) -> bool:
    if key == FULL_OFFPEAK_KEY:
        return sorted(left or []) == sorted(right or [])
    return (left or None) == (right or None)


def contract_changes(
    current_power: int | None, current_offpeak: Any, power: int | None, offpeak: Any
) -> dict[str, Any]:
    """Ce que la saisie change au contrat local, au format de PATCH /pdl/{id}/contract. Vide : rien à enregistrer.

    L'écran renvoie des champs non modifiés (l'éditeur de saisons renvoie les plages habituelles) : ils sont
    écartés, pour ne pas écraser une valeur plus récente de la passerelle par l'ancienne copie locale.
    """
    changes: dict[str, Any] = {}
    if power is not None and power != current_power:
        changes["subscribed_power"] = power
    ranges, extras = _split(offpeak)
    known_ranges, known_extras = _split(current_offpeak)
    changed = {key: value for key, value in extras.items() if not _same_extra(key, value, known_extras.get(key))}
    if ranges and not _same_ranges(ranges, known_ranges):
        changed = {**ranges, **changed}
    if changed:
        changes["offpeak_hours"] = changed
    return changes


def changes_shared_contract(changes: dict[str, Any]) -> bool:
    """La saisie touche à la puissance ou aux plages habituelles, qui suivent le compte du propriétaire."""
    return "subscribed_power" in changes or bool(_split(changes.get("offpeak_hours"))[0])


def keep_values(changes: dict[str, Any], keep: Collection[str], power: int | None, offpeak: Any) -> dict[str, Any]:
    """Ajoute à la saisie la valeur en place des champs à garder : l'utilisateur la confirme sans la modifier."""
    kept = dict(changes)
    if POWER in keep and power is not None:
        kept.setdefault(POWER, power)
    if OFFPEAK in keep and not _split(kept.get(OFFPEAK))[0]:
        ranges = _split(offpeak)[0]
        if parse_offpeak_ranges(ranges):
            kept[OFFPEAK] = {**ranges, **kept.get(OFFPEAK, {})}
    return kept


def marks_of(changes: dict[str, Any], enedis_power: int | None, enedis_offpeak: Any) -> dict[str, Any]:
    """Marque de chaque champ saisi ; None quand la saisie est la valeur d'Enedis, donc un retour à Enedis."""
    values, references = comparables(changes.get(POWER), changes.get(OFFPEAK)), comparables(enedis_power, enedis_offpeak)
    return {field: new_mark(values[field], references[field]) for field in FIELDS if values[field] is not None}


def complete(
    changes: dict[str, Any], marks: dict[str, Any], known_power: int | None, known_offpeak: Any, *fallback: Any
) -> dict[str, Any]:
    """Même saisie, avec les plages habituelles et les marques des champs non saisis, lues dans le contrat connu.

    La passerelle efface ses plages quand elle reçoit des saisons ou des jours sans elles. Et sans la clé
    « manual », elle prendrait un retour à Enedis pour une saisie : cette clé part donc toujours, même vide.
    """
    offpeak = changes.get(OFFPEAK, {})
    ranges: dict[str, Any] = {}
    if not _split(offpeak)[0]:
        ranges = next((found for found in (_split(known)[0] for known in (known_offpeak, *fallback)) if found), {})
    known = read_marks(known_offpeak, comparables(known_power, known_offpeak))
    manual = {field: mark for field, mark in {**known, **marks}.items() if mark}
    return {**changes, OFFPEAK: {**ranges, **offpeak, MANUAL_KEY: manual}}


def merge_contract(
    current_power: int | None, current_offpeak: Any, changes: dict[str, Any], remote: dict[str, Any] | None = None
) -> tuple[int | None, Any]:
    """Puissance et heures creuses à écrire en local : la saisie, puis la passerelle comme le ferait la synchro."""
    power = changes.get("subscribed_power", current_power)
    offpeak = current_offpeak
    if "offpeak_hours" in changes:
        offpeak = merge_offpeak_hours(offpeak, changes["offpeak_hours"])
    if remote is not None:
        power = remote.get("subscribed_power", power)
        if isinstance(remote.get("offpeak_hours"), (dict, list)):
            offpeak = merge_offpeak_hours(offpeak, remote["offpeak_hours"])
    # Saisie de la puissance seule sur un PDL sans plage : une liste vide n'apporte rien
    if isinstance(offpeak, dict) and offpeak.get("ranges") == []:
        offpeak = {key: value for key, value in offpeak.items() if key != "ranges"}
    return power, offpeak or None


def _is_applied(sent: dict[str, Any], remote: dict[str, Any]) -> bool:
    if POWER in sent and remote.get(POWER) != sent[POWER]:
        return False
    ranges, extras = _split(sent.get(OFFPEAK))
    remote_ranges, remote_extras = _split(remote.get("offpeak_hours"))
    if ranges and not _same_ranges(ranges, remote_ranges):
        return False
    # Sans sa marque, la valeur serait juste mais les exports suivraient encore Enedis
    marks, remote_marks = (
        read_marks(contract.get(OFFPEAK), comparables(contract.get(POWER, remote.get(POWER)), contract.get(OFFPEAK)))
        for contract in (sent, remote)
    )
    if marks.keys() != remote_marks.keys():
        return False
    return all(_same_extra(key, value, remote_extras.get(key)) for key, value in extras.items())


def _http_status(error: BaseException) -> int | None:
    """Statut HTTP de l'erreur, ou de sa cause (l'adaptateur convertit un corps d'erreur JSON en ValueError)."""
    for candidate in (error, error.__cause__):
        if isinstance(candidate, httpx.HTTPStatusError):
            return candidate.response.status_code
    return None


def _refusal(error: Exception) -> ContractUpdateError:
    if isinstance(error, RateLimitExceededError):
        return ContractUpdateError(
            429, "Quota de la passerelle atteint, modification non enregistrée : réessayer plus tard"
        )
    if _is_gateway_auth_refused(error):
        # Jamais 401 : l'écran se reconnecterait au client et rejouerait la requête
        return ContractUpdateError(
            502,
            "Identifiants refusés par la passerelle, modification non enregistrée : "
            "vérifier MED_CLIENT_ID et MED_CLIENT_SECRET",
        )
    if isinstance(error, UsagePointsUnreadableError) or _is_gateway_unavailable(error):
        return ContractUpdateError(502, "Passerelle indisponible, modification non enregistrée : réessayer plus tard")
    status = _http_status(error)
    return ContractUpdateError(
        502, "Modification refusée par la passerelle" + (f" (HTTP {status})" if status else "") + ", non enregistrée"
    )


async def _remote_pdl(adapter: MyElectricalDataAdapter, usage_point_id: str) -> dict[str, Any] | None:
    listed = await adapter.get_usage_points(timeout=GATEWAY_TIMEOUT)
    return next(
        (
            pdl
            for pdl in listed["usage_points"]
            if isinstance(pdl, dict) and pdl.get("usage_point_id") == usage_point_id and pdl.get("id")
        ),
        None,
    )


async def push_contract(
    adapter: MyElectricalDataAdapter,
    usage_point_id: str,
    changes: dict[str, Any],
    marks: dict[str, Any],
    local_offpeak: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Enregistre la saisie sur la passerelle. Rend ce qui a été envoyé et le PDL tel qu'elle le garde.

    Lève ContractUpdateError si la passerelle n'a pas confirmé. L'id du PDL y diffère de l'id local et n'est
    pas stocké : il est relu à chaque saisie, avec les plages et les marques qu'elle connaît.
    """
    try:
        remote = await _remote_pdl(adapter, usage_point_id)
    except Exception as e:
        raise _refusal(e) from e
    if remote is None:
        raise ContractUpdateError(
            404, "PDL absent du compte de la passerelle, modification non enregistrée : synchroniser la liste des PDL"
        )

    sent = complete(changes, marks, remote.get(POWER), remote.get(OFFPEAK), local_offpeak)
    try:
        response = await adapter.update_pdl_contract(str(remote["id"]), sent, timeout=GATEWAY_TIMEOUT)
    except Exception as e:
        if not isinstance(e, _SENT_WITHOUT_ANSWER) and _http_status(e) != 504:
            raise _refusal(e) from e
        return sent, await _confirm(adapter, usage_point_id, sent, e)

    body: Any = response
    saved = body.get("data") if isinstance(body, dict) and body.get("success") is True else None
    if not isinstance(saved, dict) or saved.get("usage_point_id") != usage_point_id or not _is_applied(sent, saved):
        error = body.get("error") if isinstance(body, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        raise ContractUpdateError(
            502, "Modification non confirmée par la passerelle" + (f" ({code})" if code else "") + ", non enregistrée"
        )
    return sent, saved


async def _confirm(
    adapter: MyElectricalDataAdapter, usage_point_id: str, sent: dict[str, Any], cause: Exception
) -> dict[str, Any]:
    """Réponse perdue : relit la passerelle, seule à dire si la saisie y est."""
    try:
        remote = await _remote_pdl(adapter, usage_point_id)
    except Exception as e:
        logger.warning(f"[{usage_point_id}] Relecture du contrat impossible après une réponse perdue : {e}")
        remote = None
    if remote is not None and _is_applied(sent, remote):
        return remote
    raise ContractUpdateError(
        504,
        "La passerelle n'a pas répondu à temps, l'état de la modification est incertain : "
        "synchroniser la liste des PDL dans quelques minutes pour voir la valeur retenue",
    ) from cause
