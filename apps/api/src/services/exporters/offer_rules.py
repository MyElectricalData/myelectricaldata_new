"""Règles des fournisseurs que le compteur ne connaît pas (MED-311), communes aux exports

Jours entiers au prix réduit (week-end, jours fériés), heures creuses fixées par l'offre et jours de pointe. Mêmes
règles que la page Euro et le simulateur (apps/web/src/utils/simulatorWeekend.ts et simulatorSeasonal.ts) : la table
apps/api/tests/fixtures/offer_rules_web.json, relue par un test de chaque côté, échoue si un seul des deux change.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from ..french_holidays import is_french_holiday
from .tariff import (
    DayRanges,
    TariffProfile,
    is_zen_flex_offer,
    ranges_for_day,
    season_of,
    usual_ranges,
)

Ranges = list[tuple[int, int]]

FULL_DAY: Ranges = [(0, 24 * 60)]
NIGHT: Ranges = [(23 * 60, 6 * 60)]
ENERCOOP_WINTER: Ranges = [(0, 7 * 60), (13 * 60, 16 * 60)]
ENERCOOP_SUMMER: Ranges = [(11 * 60, 17 * 60)]

# Option Pointe Mobile d'Enercoop : « jusqu'à 15 jours par an », de novembre à mars
ENERCOOP_PEAK_DAYS_PER_SEASON = 15


@dataclass(frozen=True)
class OfferRule:
    """Ce qu'une offre impose, au-delà des heures creuses du compteur

    holidays: jours fériés nationaux au prix réduit, comme le samedi et le dimanche
    split: offre à heures creuses et pleines, dont le jour réduit est entièrement creux (sinon : prix unique du jour)
    two_seasons: offre « 2 saisons » d'Enercoop, heures creuses fixées par saison
    night: heures creuses de semaine fixées à 23h-6h (sinon, hors two_seasons : celles du compteur)
    """

    holidays: bool = False
    split: bool = True
    two_seasons: bool = False
    night: bool = False

    @property
    def fixed_hours(self) -> bool:
        """Heures creuses de semaine fixées par l'offre : ni les plages du compteur ni ses jours cochés ne comptent"""
        return self.two_seasons or self.night

    def is_reduced(self, day: date) -> bool:
        """Jour entier au prix réduit : samedi, dimanche et, selon l'offre, férié national"""
        return day.weekday() >= 5 or (self.holidays and is_french_holiday(day))

    def weekday_ranges(self, day: date) -> Ranges | None:
        """Heures creuses fixées par l'offre un jour ordinaire, None quand ce sont celles du compteur"""
        if self.two_seasons:
            return ENERCOOP_SUMMER if season_of(day) == "summer" else ENERCOOP_WINTER
        return NIGHT if self.night else None


TWO_SEASONS = OfferRule(holidays=True, two_seasons=True)

# Fournisseur inconnu : week-end seul au prix réduit. WEEKEND : ancien type, traité comme HC_NUIT_WEEKEND
_DEFAULT_RULES = {
    "BASE_WEEKEND": OfferRule(split=False),
    "HC_WEEKEND": OfferRule(),
    "HC_NUIT_WEEKEND": OfferRule(night=True),
    "WEEKEND": OfferRule(night=True),
}
# Règles vérifiées dans les textes des fournisseurs (sources : simulatorWeekend.ts)
_PROVIDER_RULES = {
    ("edf", "BASE_WEEKEND"): OfferRule(holidays=True, split=False),
    ("edf", "HC_WEEKEND"): OfferRule(holidays=True),
    ("engie", "BASE_WEEKEND"): OfferRule(holidays=True, split=False),
    ("enercoop", "HC_NUIT_WEEKEND"): OfferRule(holidays=True, night=True),
    ("ohm", "HC_NUIT_WEEKEND"): OfferRule(),
}


def _normalize(label: str | None) -> str:
    """Minuscules, sans accent, espace ni ponctuation : « Flexi WATT - 2 saisons » donne « flexiwatt2saisons »"""
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFD", label or "").lower())


def _is_enercoop_two_seasons(option: str, name: str | None, provider_name: str | None) -> bool:
    """Offre « 2 saisons » d'Enercoop, avec ou sans Pointe Mobile, quelle que soit la graphie du nom publié

    Exception : « 2 saisons HP/HC », offre fermée distincte, qui garde les heures creuses du compteur.
    """
    if option != "SEASONAL" or is_zen_flex_offer(option, name):
        return False
    label = _normalize(name)
    return "flexiwatt2saison" in label or ("enercoop" in _normalize(provider_name) and "hphc" not in label)


def _option(offer_type: str | None) -> str:
    return (offer_type or "").strip().upper()


def needs_provider(offer_type: str | None, name: str | None) -> bool:
    """La règle de cette offre dépend-elle du fournisseur ? Son nom est alors à lire avant offer_rule_of"""
    option = _option(offer_type)
    return option in _DEFAULT_RULES or (option == "SEASONAL" and not is_zen_flex_offer(option, name))


def offer_rule_of(offer_type: str | None, name: str | None, provider_name: str | None) -> OfferRule | None:
    """Règle d'une offre, None quand le compteur et les prix de l'offre suffisent"""
    option = _option(offer_type)
    if _is_enercoop_two_seasons(option, name, provider_name):
        return TWO_SEASONS
    # « Ohm Énergie » et « OHM » : même fournisseur
    provider = _normalize(provider_name).removesuffix("energie")
    return _PROVIDER_RULES.get((provider, option)) or _DEFAULT_RULES.get(option)


class OfferRanges(DayRanges):
    """Plages HC d'une offre dont la règle s'écarte du compteur

    La liste n'est jamais vide (sans plage connue : 22h-6h, ou aucune heure creuse si le client n'a coché que des jours
    entièrement creux, comme la page Euro) : un appelant qui a son propre repli ne peut donc pas
    remplacer l'objet et perdre les jours réduits.
    meter, meter_profile: plages et profil d'avant cette règle, pour reconnaître un export déjà fait
    (cf. victoriametrics.hchp_fingerprint).
    """

    def __init__(self, rule: OfferRule, meter: Ranges, meter_profile: TariffProfile) -> None:
        self.rule = rule
        self.meter = meter
        self.meter_profile = meter_profile
        self.weekday = usual_ranges(meter, meter_profile.full_offpeak_days)
        super().__init__(NIGHT if rule.night else ENERCOOP_WINTER if rule.two_seasons else self.weekday)

    def for_day(self, day: date) -> Ranges:
        if self.rule.is_reduced(day):
            return FULL_DAY
        return self.rule.weekday_ranges(day) or ranges_for_day(self.weekday, day)


def apply_offer_rule(rule: OfferRule | None, profile: TariffProfile, ranges: Ranges) -> tuple[TariffProfile, Ranges]:
    """(profil, plages) selon la règle de l'offre choisie

    Inchangés pour un prix unique, et pour un simple week-end aux heures du compteur (OHM), que
    TariffProfile.weekend_offpeak suffit à décrire : l'empreinte de leur export ne doit pas bouger. Le repli d'OHM
    sans plage est posé ensuite, par BaseExporter._get_pdl_contract_info.
    """
    if rule is None or not rule.split or profile.family != "HC_HP":
        return profile, ranges
    if profile.weekend_offpeak and not rule.holidays and not rule.fixed_hours:
        return profile, ranges
    offer_ranges = OfferRanges(rule, ranges, profile)
    if rule.fixed_hours:
        profile = TariffProfile(profile.family, weekend_offpeak=profile.weekend_offpeak)
    return profile, offer_ranges


def has_mobile_peak(rule: OfferRule | None, peak_day_price: Any) -> bool:
    """Offre 2 saisons d'Enercoop avec l'option Pointe Mobile : son prix dépend des couleurs Tempo"""
    return rule == TWO_SEASONS and float(peak_day_price or 0) > 0


def peak_season_start(day: date) -> date:
    """1er novembre qui précède `day` : le quota de jours de pointe d'une saison se compte depuis ce jour-là"""
    return date(day.year if day.month >= 11 else day.year - 1, 11, 1)


class PeakCalendar:
    """Jours de pointe de Pointe Mobile, estimés d'après les couleurs Tempo (Enercoop ne publie pas les siens)

    Les 15 premiers jours rouges de chaque hiver, au jour civil. `colors` (couleur par jour connu) doit commencer au
    plus tard au 1er novembre de la première saison lue (peak_season_start) : le quota se compte depuis là.
    """

    def __init__(self, colors: Mapping[date, str]) -> None:
        self._known = frozenset(colors)
        self._last = max(colors) if colors else None
        self._peaks: set[date] = set()
        per_season: dict[date, int] = {}
        for day in sorted(day for day, color in colors.items() if color == "RED" and season_of(day) == "winter"):
            season = peak_season_start(day)
            per_season[season] = per_season.get(season, 0) + 1
            if per_season[season] <= ENERCOOP_PEAK_DAYS_PER_SEASON:
                self._peaks.add(day)

    def is_peak(self, day: date) -> bool:
        return day in self._peaks

    def is_pending(self, day: date) -> bool:
        """Jour d'hiver après le dernier jour connu : sa couleur arrivera, son prix n'est pas encore calculable"""
        return season_of(day) == "winter" and (self._last is None or day > self._last)

    def is_missing(self, day: date) -> bool:
        """Jour d'hiver absent d'un calendrier qui va plus loin, compté comme un jour ordinaire

        Attendre sa couleur bloquerait le coût pour toujours si le trou n'est jamais comblé.
        """
        return season_of(day) == "winter" and day not in self._known and not self.is_pending(day)
