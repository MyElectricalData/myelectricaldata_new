"""Règle de l'option EJP d'EDF (issue #299) : heures normales et heures de pointe mobile

Un jour EJP, annoncé la veille, est en pointe de 7 h à 1 h le lendemain ; tout le reste est en heures normales, sans
heures creuses. Il n'y a de jour EJP que du 1er novembre au 31 mars. Même règle que les pages web
(apps/web/src/utils/ejp.ts) : la table apps/api/tests/fixtures/ejp_rule.json est relue par un test de chaque côté.

Dans les exports, la série hc porte les heures normales et la série hp la pointe : les identifiants ne changent pas.
Un jour d'hiver absent du calendrier est inconnu, jamais supposé normal ni rangé dans les heures creuses du compteur.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta

from .tariff import DayRanges, TariffProfile, season_of

Ranges = list[tuple[int, int]]

# Premier jour connu du calendrier d'EDF : avant, un jour d'hiver le restera toujours
EJP_CALENDAR_START = date(2019, 11, 1)
PEAK_START = 7 * 60  # 7 h le jour EJP
PEAK_END = 1 * 60  # 1 h le lendemain
FULL_DAY: Ranges = [(0, 24 * 60)]
NEVER: Ranges = [(0, 0)]


def is_ejp(option: str | None) -> bool:
    """Option ou type d'offre EJP"""
    return (option or "").strip().upper() == "EJP"


def _is_peak(day: date, calendar: Mapping[date, bool]) -> bool | None:
    """Jour EJP ? Jamais d'avril à octobre ; None pour un jour d'hiver absent du calendrier"""
    return False if season_of(day) == "summer" else calendar.get(day)


def ejp_offpeak_ranges(day: date, calendar: Mapping[date, bool]) -> Ranges | None:
    """Plages en heures normales du jour civil, en minutes ; None si ce jour ou sa veille est inconnu

    La veille compte aussi : sa pointe finit à 1 h du matin.
    """
    today, eve = _is_peak(day, calendar), _is_peak(day - timedelta(days=1), calendar)
    if today is None or eve is None:
        return None
    return [(PEAK_END if eve else 0, PEAK_START if today else 24 * 60)]


class EjpRanges(DayRanges):
    """Heures normales d'un PDL en EJP, selon le calendrier d'EDF

    La liste n'est jamais vide : un appelant qui a son propre repli (22h-6h) ne peut pas remplacer l'objet.
    meter, meter_profile : plages et profil d'avant cette règle, pour reconnaître un export déjà fait
    (cf. victoriametrics.hchp_fingerprint).
    """

    def __init__(self, calendar: Mapping[date, bool], meter: Ranges, meter_profile: TariffProfile) -> None:
        super().__init__(FULL_DAY)
        self.calendar = calendar
        self.meter = meter
        self.meter_profile = meter_profile

    def for_day(self, day: date) -> Ranges:
        return ejp_offpeak_ranges(day, self.calendar) or NEVER

    def is_unknown(self, day: date) -> bool:
        return ejp_offpeak_ranges(day, self.calendar) is None

    def is_pending(self, day: date) -> bool:
        """Jour inconnu que la synchro peut encore apporter"""
        return day >= EJP_CALENDAR_START and self.is_unknown(day)

    def has_peak(self, day: date) -> bool:
        """Au moins une heure de pointe ce jour civil (la fin de celle de la veille comprise)"""
        return self.for_day(day) != FULL_DAY
