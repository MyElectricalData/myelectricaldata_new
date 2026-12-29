"""Valeur utilisée d'un champ du contrat (puissance, plages habituelles) : saisie, compte ou Enedis (MED-295, #293).

Point unique de la règle, champ par champ :
- saisie marquée, et le PDL porte toujours la valeur de la marque : la saisie, partout ;
- sans marque : les pages lisent le PDL, les exports le contrat relu chaque jour chez Enedis (ContractData),
  à défaut le PDL.

La marque vit dans PDL.offpeak_hours, sous la clé « manual », et voyage donc avec le PDL par la passerelle :
    {"subscribed_power": {"at": "2026-12-29", "value": 6, "enedis": 9},
     "offpeak_hours": {"at": "2026-12-29", "value": [[1200, 480]], "enedis": [[1434, 534]]}}
`value` : une marque dont le PDL ne porte plus la valeur est ignorée, aucun autre écrivain n'a à l'effacer.
`enedis` : valeur d'Enedis au moment de la saisie, absente si elle était inconnue.
Plages en minutes, jamais en texte : une version antérieure lirait du texte comme des plages habituelles.
"""

from collections.abc import Collection
from datetime import date
from typing import Any

from .enedis_contract import merge_offpeak_hours
from .exporters.tariff import MANUAL_KEY, parse_offpeak_ranges

POWER = "subscribed_power"
OFFPEAK = "offpeak_hours"
FIELDS = (POWER, OFFPEAK)


def _minutes(ranges: Collection[tuple[int, int]]) -> list[list[int]] | None:
    """Plages comparables : triées, 22:00-24:00 et 22:00-00:00 confondues"""
    return sorted([start, end % 1440 if start else end] for start, end in ranges) or None


def comparable(field: str, value: Any) -> Any:
    """Valeur d'un champ sous sa forme de marque : kVA, ou plages en minutes. None si absente ou illisible."""
    if field == OFFPEAK:
        return _minutes(parse_offpeak_ranges(value))
    return value or None


def comparables(power: int | None, offpeak: Any) -> dict[str, Any]:
    """Les deux champs d'un contrat (PDL ou ContractData) sous leur forme de marque"""
    return {POWER: comparable(POWER, power), OFFPEAK: comparable(OFFPEAK, offpeak)}


def _read_value(field: str, raw: Any) -> Any:
    """Valeur lue dans une marque reçue, None si elle n'a pas la forme attendue"""
    if field == POWER:
        return raw if isinstance(raw, int) and not isinstance(raw, bool) else None
    if not isinstance(raw, list):
        return None
    for item in raw:
        if not isinstance(item, list) or len(item) != 2:
            return None
        if any(not isinstance(m, int) or isinstance(m, bool) or not 0 <= m <= 1440 for m in item):
            return None
    return _minutes(raw)


def read_marks(offpeak: Any, values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Marques de offpeak_hours encore valables pour ces valeurs ; périmées ou illisibles, elles sont écartées"""
    raw = offpeak.get(MANUAL_KEY) if isinstance(offpeak, dict) else None
    marks: dict[str, dict[str, Any]] = {}
    for field in FIELDS:
        entry = raw.get(field) if isinstance(raw, dict) else None
        if not isinstance(entry, dict):
            continue
        value = _read_value(field, entry.get("value"))
        if value is None or value != values[field]:
            continue
        try:
            marks[field] = {"at": date.fromisoformat(entry["at"]).isoformat(), "value": value}
        except (KeyError, TypeError, ValueError):
            continue
        enedis = _read_value(field, entry.get("enedis"))
        if enedis is not None:
            marks[field]["enedis"] = enedis
    return marks


def new_mark(value: Any, enedis: Any = None) -> dict[str, Any] | None:
    """Marque d'une saisie faite aujourd'hui. None sans valeur, ou si la saisie est celle d'Enedis : rien à retenir."""
    if value is None or value == enedis:
        return None
    mark = {"at": date.today().isoformat(), "value": value}
    return mark if enedis is None else {**mark, "enedis": enedis}


def without_marks(offpeak: Any) -> Any:
    """offpeak_hours sans les marques ; None s'il n'y avait rien d'autre"""
    if not isinstance(offpeak, dict) or MANUAL_KEY not in offpeak:
        return offpeak
    return {key: value for key, value in offpeak.items() if key != MANUAL_KEY} or None


def with_marks(offpeak: Any, marks: dict[str, dict[str, Any]]) -> Any:
    """offpeak_hours avec ces seules marques"""
    bare = without_marks(offpeak)
    if not marks:
        return bare
    if isinstance(bare, list):
        bare = {"ranges": bare}
    return {**(bare or {}), MANUAL_KEY: marks}


def effective_values(
    pdl_power: int | None, pdl_offpeak: Any, enedis_power: int | None, enedis_offpeak: Any
) -> tuple[int | None, list[tuple[int, int]]]:
    """Puissance et plages habituelles suivies par les exports"""
    marks = read_marks(pdl_offpeak, comparables(pdl_power, pdl_offpeak))
    power = (POWER not in marks and enedis_power) or pdl_power or None
    ranges = [] if OFFPEAK in marks else parse_offpeak_ranges(enedis_offpeak)
    return power, ranges or parse_offpeak_ranges(pdl_offpeak)


def _displayed(field: str, value: Any) -> Any:
    if field == POWER or value is None:
        return value
    return ["-".join(f"{m // 60:02}:{m % 60:02}" for m in item) for item in value]


def contract_sources(
    pdl_power: int | None, pdl_offpeak: Any, enedis_power: int | None, enedis_offpeak: Any
) -> dict[str, dict[str, Any] | None]:
    """Origine de chaque champ, pour l'écran du client. None : ni le PDL ni Enedis ne portent ce champ.

    source : « manual » (saisie, suivie partout depuis `since`), « enedis » (les exports suivent Enedis) ou
    « account » (Enedis inconnu, tout suit le PDL). enedis_changed : Enedis a changé depuis la saisie.
    """
    values, references = comparables(pdl_power, pdl_offpeak), comparables(enedis_power, enedis_offpeak)
    marks = read_marks(pdl_offpeak, values)
    sources: dict[str, dict[str, Any] | None] = {}
    for field in FIELDS:
        value, enedis, mark = values[field], references[field], marks.get(field)
        if value is None and enedis is None:
            sources[field] = None
            continue
        differs = enedis is not None and enedis != value
        seen = mark.get("enedis") if mark else None
        sources[field] = {
            "source": "manual" if mark else "account" if enedis is None else "enedis",
            "since": mark["at"] if mark else None,
            "enedis": _displayed(field, enedis),
            "enedis_changed": differs and seen is not None and seen != enedis,
            "differs": differs,
        }
    return sources


def save_on_account(
    current_power: int | None, current_offpeak: Any, power: int | None, offpeak: Any, keep: Collection[str] = ()
) -> tuple[int | None, Any]:
    """Puissance et heures creuses à écrire sur la passerelle, marques comprises. None : champ non envoyé.

    Un client envoie toujours « manual » (vide : retour à Enedis), ses marques sont prises telles quelles si elles
    valent encore. Sans cette clé, ou si elle est illisible (site de la passerelle, client plus ancien), un champ modifié est une saisie du
    jour ; une valeur renvoyée à l'identique n'en est pas une.
    """
    new_power = current_power if power is None else power
    new_offpeak = current_offpeak if offpeak is None else merge_offpeak_hours(current_offpeak, offpeak)
    before, after = comparables(current_power, current_offpeak), comparables(new_power, new_offpeak)
    sent = offpeak.get(MANUAL_KEY) if isinstance(offpeak, dict) else None
    received = sent if isinstance(sent, dict) else None
    marks = read_marks(current_offpeak if received is None else offpeak, after)
    for field in FIELDS:
        withdrawn = received is not None and field not in received
        if field not in marks and (field in keep or (after[field] != before[field] and not withdrawn)):
            mark = new_mark(after[field])
            if mark:
                marks[field] = mark
    return new_power, with_marks(new_offpeak, marks)
