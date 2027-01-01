"""Logique tarifaire partagée par les exporters (HP/HC, plages heures creuses)

Point unique pour :
- ramener une option tarifaire (PDL.pricing_option, EnergyOffer.offer_type) à une famille
  d'export : BASE (1 série), HC_HP (2 séries hp/hc) ou TEMPO (6 séries couleur x période) ;
- lire les plages heures creuses quel que soit leur format de stockage ;
- ventiler des relevés détaillés (30 min) entre heures pleines et heures creuses, au prorata des
  minutes quand une plage commence ou finit en cours de créneau (ex. 23h32-5h32).

Formats de offpeak_hours rencontrés en base :
- {"ranges": ["22:00-06:00", "12:00-14:00"]}       (routers/pdl.py, services/sync.py)
- {"default": "HC (22H00-6H00)"}                  (brut Enedis)
- {"default": "HC (2H30-6H30;13H00-15H00)"}       (brut Enedis multi-plages)
- [{"start": "22:00", "end": "06:00"}, ...]       (ancien format)
- ["22:00-06:00", ...]                            (liste de chaînes)

Heures creuses saisonnières (réforme TURPE 7, à partir de novembre 2025) : clé « seasons » de
PDL.offpeak_hours, saisie dans le client et conservée par la synchronisation :
- {"ranges": [...], "seasons": {"since": "2026-11-01", "winter": ["0:00-6:00", "22:00-24:00"],
  "summer": ["2:00-6:00", "11:00-15:00"]}}
Hiver du 1er novembre au 31 mars, été du 1er avril au 31 octobre (CRE). Avant « since », ou pour
une saison sans plage, les plages habituelles s'appliquent (aucune : cf. usual_ranges).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal, Protocol

logger = logging.getLogger(__name__)

TariffFamily = Literal["BASE", "HC_HP", "TEMPO"]

# Plage par défaut quand le contrat ne fournit aucune plage : 22h00 - 6h00 (ce sont aussi les heures creuses
# de l'option Tempo, les mêmes pour tous)
DEFAULT_OFFPEAK_RANGES: list[tuple[int, int]] = [(22 * 60, 6 * 60)]
# Aucune heure creuse, sous une forme non vide : un « ranges or … » d'un appelant ne la remplace pas
NEVER_OFFPEAK_RANGES: list[tuple[int, int]] = [(0, 0)]
# EDF Zen Week-End Option Flex : 17 h creuses par jour, tous les jours, HP de 8h à 13h et de 18h à 20h
# (présentation EDF de l'offre ; grille fournisseur, distincte des plages HC du contrat Enedis)
ZEN_FLEX_OFFPEAK_RANGES: list[tuple[int, int]] = [(13 * 60, 18 * 60), (20 * 60, 8 * 60)]


def is_zen_flex_offer(offer_type: str | None, name: str | None) -> bool:
    """Offre EDF Zen Week-End Option Flex : typée ZEN_FLEX (scraper EDF) ou SEASONAL nommée
    « Option Flex » (offres servies par la passerelle)"""
    return (offer_type or "").strip().upper() == "ZEN_FLEX" or "OPTION FLEX" in (name or "").upper()


SEASONS_KEY = "seasons"
# Jours de semaine entièrement en heures creuses saisis dans le client (0=lundi … 6=dimanche)
FULL_OFFPEAK_KEY = "full_offpeak_weekdays"
# Champs du contrat saisis par l'utilisateur, avec leur date (cf. services/effective_contract.py)
MANUAL_KEY = "manual"
_NOT_USUAL_RANGES = ("ranges", SEASONS_KEY, FULL_OFFPEAK_KEY, MANUAL_KEY)
# Saison estivale des heures creuses saisonnalisées : du 1er avril au 31 octobre
SUMMER_MONTHS = frozenset(range(4, 11))


def season_of(day: date) -> Literal["summer", "winter"]:
    """Saison des heures creuses : été du 1er avril au 31 octobre, hiver du 1er novembre au 31 mars"""
    return "summer" if day.month in SUMMER_MONTHS else "winter"


def usual_ranges(ranges: list[tuple[int, int]], full_days: frozenset[int]) -> list[tuple[int, int]]:
    """Plages HC d'un jour ordinaire, même règle que les pages (offpeakRangesResolver d'offpeakHours.ts)

    Sans plage connue : 22h-6h, ou aucune heure creuse si des jours sont cochés entièrement creux (full_days).
    """
    return ranges or (NEVER_OFFPEAK_RANGES if full_days else DEFAULT_OFFPEAK_RANGES)


class DayRanges(list[tuple[int, int]]):
    """Plages HC qui dépendent du jour ; le contenu de la liste est la plage habituelle

    S'utilise partout comme une liste de plages : is_offpeak, offpeak_fraction et
    offpeak_slot_fraction choisissent les plages du jour (cf. ranges_for_day).
    """

    def for_day(self, day: date) -> list[tuple[int, int]]:
        raise NotImplementedError

    def is_unknown(self, day: date) -> bool:
        """Jour dont la répartition n'est pas encore connue (calendrier EJP) : à écarter, jamais à deviner"""
        return False


class SeasonalRanges(DayRanges):
    """Plages HC habituelles (contenu de la liste) et plages par saison à partir d'une date

    fingerprint_base: plages habituelles à garder dans l'empreinte de l'export VictoriaMetrics quand le repli appliqué a
    changé d'une version à l'autre (MED-318) : une autre empreinte renverrait tout l'historique, en double.
    """

    def __init__(
        self,
        base: Iterable[tuple[int, int]],
        summer: list[tuple[int, int]] | None = None,
        winter: list[tuple[int, int]] | None = None,
        since: date | None = None,
        fingerprint_base: list[tuple[int, int]] | None = None,
    ) -> None:
        super().__init__(base)
        # « is None » : une liste vide est une valeur (OHM sans plage, cf. BaseExporter._get_pdl_contract_info)
        self.fingerprint_base = list(self) if fingerprint_base is None else fingerprint_base
        self.summer = list(summer or [])
        self.winter = list(winter or [])
        self.since = since

    def for_day(self, day: date) -> list[tuple[int, int]]:
        if self.since is None or day >= self.since:
            seasonal = self.summer if season_of(day) == "summer" else self.winter
            if seasonal:
                return seasonal
        return list(self)


def ranges_for_day(ranges: list[tuple[int, int]], day: date) -> list[tuple[int, int]]:
    """Plages HC applicables au jour donné : saison du compteur ou règle de l'offre, sinon les plages données"""
    return ranges.for_day(day) if isinstance(ranges, DayRanges) else ranges


def is_unknown_day(ranges: list[tuple[int, int]], day: date) -> bool:
    """La répartition de ce jour dépend-elle d'un calendrier qui ne le connaît pas ?"""
    return isinstance(ranges, DayRanges) and ranges.is_unknown(day)


def parse_seasons(raw: Any) -> dict[str, Any] | None:
    """Lit la clé « seasons » de offpeak_hours : {"since": date|None, "summer": [...], "winter": [...]}

    None quand aucune plage saisonnière n'est saisie.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get(SEASONS_KEY), dict):
        return None
    seasons = raw[SEASONS_KEY]
    summer = parse_offpeak_ranges(seasons.get("summer"))
    winter = parse_offpeak_ranges(seasons.get("winter"))
    if not summer and not winter:
        return None
    since = None
    if seasons.get("since"):
        try:
            since = date.fromisoformat(str(seasons["since"])[:10])
        except ValueError:
            logger.warning(f"[TARIFF] Date de début des heures creuses saisonnières illisible : {seasons['since']!r}")
    return {"since": since, "summer": summer, "winter": winter}


def with_seasons(ranges: list[tuple[int, int]], raw: Any) -> list[tuple[int, int]]:
    """Ajoute aux plages données les plages saisonnières de offpeak_hours (raw), s'il y en a

    Sans plage habituelle, le repli d'usual_ranges sert avant la date de début et pour une saison non saisie.
    """
    seasons = parse_seasons(raw)
    if not seasons:
        return ranges
    return SeasonalRanges(
        usual_ranges(ranges, parse_full_offpeak_days(raw)),
        seasons["summer"],
        seasons["winter"],
        seasons["since"],
        fingerprint_base=ranges or DEFAULT_OFFPEAK_RANGES,
    )


@dataclass(frozen=True)
class TariffProfile:
    """Famille d'export d'une option tarifaire

    family: BASE, HC_HP ou TEMPO
    weekend_offpeak: True si le samedi et le dimanche sont entièrement en heures creuses
    full_offpeak_days: jours de semaine (0=lundi … 6=dimanche) entièrement en heures creuses
    zen_flex: True si l'offre choisie est EDF Zen Flex (type de jour lu dans le calendrier synchronisé)
    """

    family: TariffFamily
    weekend_offpeak: bool = False
    full_offpeak_days: frozenset[int] = frozenset()
    zen_flex: bool = False


class DetailedRecord(Protocol):
    """Relevé détaillé (compatible ConsumptionData) : puissance moyenne en W sur l'intervalle"""

    date: date
    interval_start: str | None
    value: int
    raw_data: dict[str, Any] | None


# Listes fermées : une option inconnue retombe en BASE plutôt que d'être devinée
# (BASE_WEEKEND contient WEEKEND mais reste une offre à prix unique ; HC_WEEKEND et WEEKEND
# ont des heures pleines le week-end, à un prix différent : HC/HP simple)
_HC_HP_OPTIONS = frozenset(
    {"HC_HP", "HC/HP", "HCHP", "EJP", "SEASONAL", "ZEN_FLEX", "HC_WEEKEND", "WEEKEND"}
)
_WEEKEND_OFFPEAK_OPTIONS = frozenset({"HC_NUIT_WEEKEND"})
_BASE_OPTIONS = frozenset({"", "BASE", "BASE_WEEKEND"})


def tariff_profile(pricing_option: str | None) -> TariffProfile:
    """Ramène une option tarifaire à sa famille d'export

    - TEMPO : 6 séries couleur x période
    - HC_HP, HC/HP, HCHP, EJP, SEASONAL, ZEN_FLEX, HC_WEEKEND, WEEKEND : 2 séries hp/hc
    - HC_NUIT_WEEKEND : 2 séries hp/hc, samedi et dimanche entièrement creux
    - tout le reste (BASE, BASE_WEEKEND, None, inconnu) : 1 série base (inconnu : warning)
    """
    option = (pricing_option or "").strip().upper()
    if "TEMPO" in option:  # même règle que l'ancien export Energy ("TEMPO" in pricing_option)
        return TariffProfile("TEMPO")
    if option in _WEEKEND_OFFPEAK_OPTIONS:
        return TariffProfile("HC_HP", weekend_offpeak=True)
    if option in _HC_HP_OPTIONS:
        return TariffProfile("HC_HP")
    if option not in _BASE_OPTIONS:
        logger.warning(f"[TARIFF] Option tarifaire non reconnue {pricing_option!r} : export en BASE (une seule série)")
    return TariffProfile("BASE")


def is_tempo(option: str | None) -> bool:
    """Option ou type d'offre Tempo ("TEMPO", "EDF TEMPO"…)"""
    return "TEMPO" in (option or "").upper()


def has_periods(option: str | None) -> bool:
    """Option ou type d'offre à plusieurs périodes (HC/HP ou Tempo) ; faux pour BASE, vide ou inconnu

    Sans tariff_profile : aucun avertissement « option non reconnue » pour une simple question.
    """
    normalized = (option or "").strip().upper()
    return is_tempo(normalized) or normalized in _HC_HP_OPTIONS or normalized in _WEEKEND_OFFPEAK_OPTIONS


def effective_option(
    pdl_option: str | None,
    offer_type: str | None,
    contract_option: str | None = None,
    *,
    custom_offer: bool = False,
) -> str | None:
    """Option tarifaire réelle d'un PDL (issue #294), règle unique des exports, des calendriers et de la synchro

    1. L'offre choisie dans le client l'emporte sur l'option de la passerelle : celle-ci vient d'un choix fait
       sur le site de la passerelle, pas d'Enedis, et peut être périmée.
    2. Exception : une offre à prix unique ne retire pas une ventilation HC/HP ou Tempo existante. Les séries
       gardent leur nom, chaque période est au prix unique de l'offre. Un type inconnu de cette version du client
       non plus : renommer les séries pour une offre qu'on ne sait pas lire serait pire. Une offre aux prix saisis
       (custom_offer) impose toujours son type : on la saisit justement quand le contrat diffère de la passerelle.
    3. Sans offre : l'option du PDL, puis le contrat (code d'acheminement Enedis, le plus souvent non reconnu).
    """
    if not offer_type:
        return pdl_option or contract_option or None
    if not custom_offer and not has_periods(offer_type) and has_periods(pdl_option):
        return pdl_option
    return offer_type


# "22:00-06:00", "22H00-6H00", "2h30 - 6h30", "22H-6H" : une plage par correspondance
_RANGE_RE = re.compile(r"(\d{1,2})\s*[hH:]\s*(\d{2})?\s*-\s*(\d{1,2})\s*[hH:]\s*(\d{2})?")
_INTERVAL_RE = re.compile(r"PT(\d+)([MH])")
_DEFAULT_INTERVAL_MINUTES = 30


def _minutes(hours: str, minutes: str | None) -> int | None:
    h, m = int(hours), int(minutes or 0)
    if h > 24 or m > 59 or (h == 24 and m != 0):
        return None
    return h * 60 + m


def _ranges_from_text(text: str) -> list[tuple[int, int]]:
    result = []
    for match in _RANGE_RE.finditer(text):
        start = _minutes(match.group(1), match.group(2))
        end = _minutes(match.group(3), match.group(4))
        if start is not None and end is not None:
            result.append((start, end))
    return result


def parse_full_offpeak_days(raw: Any) -> frozenset[int]:
    """Jours entièrement HC saisis dans offpeak_hours (clé full_offpeak_weekdays, 0=lundi … 6=dimanche)

    Une valeur hors 0-6 ou qui n'est pas un entier est ignorée.
    """
    if not isinstance(raw, dict):
        return frozenset()
    days = raw.get(FULL_OFFPEAK_KEY) or []
    if not isinstance(days, list):
        return frozenset()
    return frozenset(d for d in days if isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6)


def _is_full_offpeak_day(day: date, weekend_offpeak: bool, full_days: frozenset[int]) -> bool:
    """Jour entièrement creux : samedi ou dimanche d'une offre weekend_offpeak, ou jour coché (full_days)"""
    return (weekend_offpeak and day.weekday() >= 5) or day.weekday() in full_days


def parse_offpeak_ranges(raw: Any) -> list[tuple[int, int]]:
    """Convertit offpeak_hours (tout format stocké) en plages (début, fin) en minutes depuis minuit

    Une plage dont le début est après la fin passe minuit (22:00-06:00).
    Format illisible : liste vide (l'appelant choisit son repli, ex. DEFAULT_OFFPEAK_RANGES).
    """
    if not raw:
        return []
    if isinstance(raw, str):
        return _ranges_from_text(raw)
    if isinstance(raw, dict):
        if "start" in raw and "end" in raw:
            return _ranges_from_text(f"{raw['start']}-{raw['end']}")
        # {"ranges": [...]} d'abord ; vide ou absent : brut Enedis ({"default": "HC (...)"})
        # ou plages par jour, on lit alors toutes les autres valeurs (sauf les saisies du client :
        # saisons, jours entièrement creux et marques de saisie ne sont jamais des plages habituelles)
        ranges = parse_offpeak_ranges(raw.get("ranges"))
        if ranges:
            return ranges
        return parse_offpeak_ranges([v for k, v in raw.items() if k not in _NOT_USUAL_RANGES])
    if isinstance(raw, list):
        result: list[tuple[int, int]] = []
        for item in raw:
            for r in parse_offpeak_ranges(item):
                if r not in result:
                    result.append(r)
        return result
    return []


def is_offpeak(
    day: date,
    hour: int,
    minute: int,
    ranges: list[tuple[int, int]],
    weekend_offpeak: bool = False,
    full_days: frozenset[int] = frozenset(),
) -> bool:
    """Indique si l'instant (day, hour:minute) tombe en heures creuses

    Début de plage inclus, fin exclue. Aucune plage : jamais creux, sauf le week-end
    pour une offre weekend_offpeak et les jours cochés entièrement creux (full_days, 0=lundi).
    """
    if _is_full_offpeak_day(day, weekend_offpeak, full_days):
        return True
    t = hour * 60 + minute
    for start, end in ranges_for_day(ranges, day):
        if start > end:
            if t >= start or t < end:
                return True
        elif start <= t < end:
            return True
    return False


def offpeak_fraction(
    day: date,
    start_minute: int,
    duration: int,
    ranges: list[tuple[int, int]],
    weekend_offpeak: bool = False,
    full_days: frozenset[int] = frozenset(),
) -> float:
    """Part (0 à 1) du créneau [start_minute, start_minute + duration[ qui tombe en heures creuses

    Une plage HC peut commencer ou finir en cours de créneau (23h32-5h32 sur une courbe à 30 min) :
    le créneau 23h30-0h00 compte alors pour 28/30 en HC et 2/30 en HP. Un jour entièrement creux
    (week-end d'une offre weekend_offpeak, jour coché de full_days) compte en entier pour la partie
    du créneau qui lui appartient : la suite d'un créneau qui déborde après minuit suit le lendemain.
    """
    if duration <= 0:
        return 1.0 if is_offpeak(day, start_minute // 60, start_minute % 60, ranges, weekend_offpeak, full_days) else 0.0
    end_minute = start_minute + duration
    day_end = min(end_minute, 24 * 60)
    if _is_full_offpeak_day(day, weekend_offpeak, full_days):
        covered = day_end - start_minute
    else:
        covered = _covered_minutes(ranges_for_day(ranges, day), start_minute, day_end)
    if end_minute > 24 * 60:
        # le créneau déborde après minuit (23h30 + 60 min) : la suite relève du lendemain (jour entièrement
        # creux ou non, plages de sa saison ou de sa date de début), pas de ce qui vaut pour le jour de début
        next_day = day + timedelta(days=1)
        if _is_full_offpeak_day(next_day, weekend_offpeak, full_days):
            covered += end_minute - 24 * 60
        else:
            covered += _covered_minutes(ranges_for_day(ranges, next_day), 0, end_minute - 24 * 60)
    return min(1.0, covered / duration)


def _covered_minutes(ranges: list[tuple[int, int]], low: int, high: int) -> int:
    """Minutes de [low, high[ (dans la journée, 0 à 1440) couvertes par les plages, chacune comptée une fois

    Des plages qui se chevauchent (12h-14h et 13h-15h saisies côté client) ne doublent pas leurs minutes communes.
    """
    segments: list[tuple[int, int]] = []
    for start, end in ranges:
        segments += [(start, 24 * 60), (0, end)] if start > end else [(start, end)]
    covered = 0
    reached = low
    for seg_start, seg_end in sorted(segments):
        seg_start, seg_end = max(seg_start, reached), min(seg_end, high)
        if seg_end > seg_start:
            covered += seg_end - seg_start
            reached = seg_end
    return covered


def declared_interval_minutes(raw_data: dict[str, Any] | None) -> int | None:
    """Pas du relevé en minutes tel qu'il est déclaré, None s'il ne l'est pas (ou illisible)

    Pas lu dans raw_data["p"] (format Data Connect 2026), sinon raw_data["interval_length"] (v5).
    """
    if raw_data:
        match = _INTERVAL_RE.fullmatch(str(raw_data.get("p") or raw_data.get("interval_length") or ""))
        if match and int(match.group(1)) > 0:
            return int(match.group(1)) * (60 if match.group(2) == "H" else 1)
    return None


def interval_minutes(raw_data: dict[str, Any] | None) -> int:
    """Pas du relevé en minutes (PT30M par défaut), cf. declared_interval_minutes"""
    return declared_interval_minutes(raw_data) or _DEFAULT_INTERVAL_MINUTES


def infer_interval_minutes(interval_starts: Iterable[str | None]) -> int:
    """Pas d'une courbe détaillée déduit de ses horaires ("00:00", "00:30"…) : plus petit écart positif

    Sert quand le pas du relevé (raw_data) n'est pas lu ; 30 minutes par défaut.
    """
    minutes = set()
    for start in interval_starts:
        try:
            h, m = (start or "").split(":")[:2]
            minutes.add(int(h) * 60 + int(m))
        except ValueError:
            continue
    ordered = sorted(minutes)
    gaps = [b - a for a, b in zip(ordered, ordered[1:]) if b > a]
    return min(gaps) if gaps else _DEFAULT_INTERVAL_MINUTES


def slot_wh(value_w: int | float, slot_minutes: int) -> float:
    """Énergie (Wh) d'un créneau de courbe de charge : puissance moyenne (W) × durée du créneau"""
    return value_w * (slot_minutes if slot_minutes > 0 else _DEFAULT_INTERVAL_MINUTES) / 60


def interval_wh(value_w: int | float, raw_data: dict[str, Any] | None) -> float:
    """Convertit une puissance moyenne (W) en énergie (Wh) selon le pas du relevé (PT30M par défaut)"""
    return value_w * interval_minutes(raw_data) / 60


def is_offpeak_slot(
    day: date,
    interval_start: str | None,
    ranges: list[tuple[int, int]],
    weekend_offpeak: bool = False,
    full_days: frozenset[int] = frozenset(),
) -> bool | None:
    """is_offpeak pour un créneau détaillé "HH:MM" ; None si l'heure est absente ou illisible"""
    if not interval_start:
        return None
    parts = interval_start.split(":")
    try:
        hour, minute = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return None
    return is_offpeak(day, hour, minute, ranges, weekend_offpeak, full_days)


def offpeak_slot_fraction(
    day: date,
    interval_start: str | None,
    ranges: list[tuple[int, int]],
    weekend_offpeak: bool = False,
    minutes: int = _DEFAULT_INTERVAL_MINUTES,
    full_days: frozenset[int] = frozenset(),
) -> float | None:
    """offpeak_fraction pour un créneau détaillé "HH:MM" ; None si l'heure est absente ou illisible, ou si la
    répartition de ce jour n'est pas connue (is_unknown_day)"""
    if not interval_start or is_unknown_day(ranges, day):
        return None
    parts = interval_start.split(":")
    try:
        hour, minute = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return None
    return offpeak_fraction(day, hour * 60 + minute, minutes, ranges, weekend_offpeak, full_days)


def _record_hc_fraction(
    record: DetailedRecord,
    ranges: list[tuple[int, int]],
    weekend_offpeak: bool,
    full_days: frozenset[int] = frozenset(),
) -> float | None:
    """Part HC d'un relevé détaillé (0 à 1), None s'il n'est pas ventilable"""
    return offpeak_slot_fraction(
        record.date, record.interval_start, ranges, weekend_offpeak, interval_minutes(record.raw_data), full_days
    )


def split_hp_hc_wh(
    records: Iterable[DetailedRecord],
    ranges: list[tuple[int, int]],
    weekend_offpeak: bool = False,
    full_days: frozenset[int] = frozenset(),
) -> dict[str, float]:
    """Ventile des relevés détaillés en {"hp": Wh, "hc": Wh} (relevés sans interval_start ignorés)"""
    totals = {"hp": 0.0, "hc": 0.0}
    for record in records:
        fraction = _record_hc_fraction(record, ranges, weekend_offpeak, full_days)
        if fraction is not None and record.value:
            value = interval_wh(record.value, record.raw_data)
            totals["hc"] += value * fraction
            totals["hp"] += value * (1 - fraction)
    return totals


def hp_hc_window_start(today: date, year_start: date | None = None) -> date:
    """Premier jour de données nécessaire à summarize_hp_hc_kwh

    Le début d'année ne suffit pas : début janvier, la semaine (depuis lundi) et hier sont en décembre ; et une
    période d'analyse qui commence en cours de mois ne couvre pas le début du mois (MED-253).
    `year_start` : début de la période d'analyse (MED-38), 1er janvier par défaut.
    """
    year_start = year_start or today.replace(month=1, day=1)
    return min(year_start, today.replace(day=1), today - timedelta(days=today.weekday()), today - timedelta(days=1))


def summarize_hp_hc_kwh(
    records: Iterable[DetailedRecord],
    today: date,
    ranges: list[tuple[int, int]],
    weekend_offpeak: bool = False,
    full_days: frozenset[int] = frozenset(),
    year_start: date | None = None,
) -> dict[str, float]:
    """Totaux HP/HC en kWh (arrondis à 2 décimales) pour hier, la semaine, le mois et l'année en cours

    Clés : {yesterday,this_week,this_month,this_year}_{hp,hc}_kwh
    `year_start` : début de l'« année » (période d'analyse, MED-38), 1er janvier par défaut.
    """
    yesterday = today - timedelta(days=1)
    starts = {
        "this_week": today - timedelta(days=today.weekday()),
        "this_month": today.replace(day=1),
        "this_year": year_start or today.replace(month=1, day=1),
    }
    wh = {f"{p}_{t}": 0.0 for p in ("yesterday", *starts) for t in ("hp", "hc")}

    for record in records:
        fraction = _record_hc_fraction(record, ranges, weekend_offpeak, full_days)
        if fraction is None or not record.value or record.date > today:
            continue
        value = interval_wh(record.value, record.raw_data)
        parts = {"hc": value * fraction, "hp": value * (1 - fraction)}
        for period, part in parts.items():
            if record.date == yesterday:
                wh[f"yesterday_{period}"] += part
            for name, start in starts.items():
                if record.date >= start:
                    wh[f"{name}_{period}"] += part

    return {f"{key}_kwh": round(value / 1000, 2) for key, value in wh.items()}
