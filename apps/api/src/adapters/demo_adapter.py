"""
Demo Adapter - Provides mock data for demo accounts

This adapter intercepts Enedis API calls for demo users and returns generated
mock data instead of making real API calls. Contract and address come from the
Redis cache, with defaults when it is empty.

Mesures aux unités réelles d'Enedis, en valeurs entières (MED-323) : Wh pour le
quotidien, W (puissance moyenne du créneau) pour la courbe de charge, VA pour la
puissance maximale. Le site les lit comme celles d'un vrai compteur.
"""
import logging
import math
import random
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from ..services.cache import cache_service
from .enedis_format import v5_to_2026

logger = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")
SLOT = timedelta(minutes=30)
TIMESTAMP = "%Y-%m-%d %H:%M:%S"  # Heure de Paris sans décalage, comme EnedisAdapter la rend

PDL_SOLAR = "04004253849201"  # Maison avec panneaux solaires, seule à produire
PDL_SECONDARY = "04004253849202"  # Résidence secondaire

# Consommation quotidienne moyenne (Wh) et puissance souscrite (VA)
DEFAULT_PROFILE = (15_000, 6_000)
PROFILES = {
    "04004253849200": (20_000, 6_000),  # Résidence principale
    PDL_SOLAR: (25_000, 9_000),
    PDL_SECONDARY: (8_000, 3_000),
}
SOLAR_DAILY_WH = 15_000  # Production quotidienne moyenne


def _draw(usage_point_id: str, day: date, kind: str, low: float, high: float) -> float:
    """Tirage propre à un PDL, un jour et une mesure, identique d'un process à l'autre (`hash()` ne l'est pas)"""
    return random.Random(f"{usage_point_id}:{day.isoformat()}:{kind}").uniform(low, high)


def _days(start: str, end: str) -> list[date]:
    """Jours de [start, end[ : fin exclue, comme dateFin Enedis"""
    first = date.fromisoformat(start)
    return [first + timedelta(days=i) for i in range((date.fromisoformat(end) - first).days)]


def _consumption_wh(usage_point_id: str, day: date) -> int:
    """Énergie consommée dans la journée"""
    base_wh, _ = PROFILES.get(usage_point_id, DEFAULT_PROFILE)
    # Seasonal variation (winter: higher, summer: lower)
    season_factor = 1 + 0.3 * math.cos(2 * math.pi * (day.timetuple().tm_yday - 30) / 365)
    # Weekly variation (weekend: lower)
    week_factor = 0.8 if day.weekday() >= 5 else 1.0
    # Résidence secondaire: only significant consumption in summer and winter holidays
    away = usage_point_id == PDL_SECONDARY and day.month not in (7, 8, 12, 1)
    occupancy_factor = 0.1 if away else 1.0
    return round(
        base_wh * season_factor * week_factor * occupancy_factor * _draw(usage_point_id, day, "conso", 0.9, 1.1)
    )


def _production_wh(usage_point_id: str, day: date) -> int:
    """Énergie produite dans la journée"""
    # Peak in June (day ~172), minimum in December (day ~355)
    season_factor = 1 + 0.5 * math.sin(2 * math.pi * (day.timetuple().tm_yday - 80) / 365)
    # Weather: 30% to 100% of potential
    return round(SOLAR_DAILY_WH * season_factor * _draw(usage_point_id, day, "prod", 0.3, 1.0))


def _consumption_factor(hour: int) -> float:
    """Part relative de la consommation selon l'heure"""
    if hour < 6:
        return 0.5  # Low at night
    if hour < 9:
        return 1.3  # Morning peak
    if hour < 18:
        return 1.0  # Normal day
    if hour < 22:
        return 1.4  # Evening peak
    return 0.7  # Late night


def _production_factor(hour: int) -> float:
    """Courbe en cloche de 6 h à 20 h, maximum à midi"""
    return max(0.0, 1 - abs(hour - 12) / 7) if 6 <= hour < 20 else 0.0


def _slots(day: date) -> list[datetime]:
    """Débuts des demi-heures du jour à Paris : 48, 46 au passage à l'heure d'été, 50 à l'heure d'hiver.

    Le pas s'ajoute en UTC : sur une heure locale, il suivrait l'horloge murale et donnerait toujours 48.
    """
    slot = datetime(day.year, day.month, day.day, tzinfo=PARIS).astimezone(timezone.utc)
    slots = []
    while (local := slot.astimezone(PARIS)).date() == day:
        slots.append(local)
        slot += SLOT
    return slots


def _curve_w(energy_wh: int, day: date, factor: Callable[[int], float]) -> list[tuple[datetime, int]]:
    """Puissance moyenne (W) de chaque demi-heure ; la somme × 0,5 h redonne l'énergie du jour, à l'arrondi près"""
    slots = _slots(day)
    factors = [factor(slot.hour) for slot in slots]
    slot_hours = SLOT / timedelta(hours=1)
    total = sum(factors)
    return [(slot, round(energy_wh * f / total / slot_hours)) for slot, f in zip(slots, factors, strict=True)]


def _max_power(usage_point_id: str, day: date) -> tuple[datetime, int]:
    """Instant et valeur (VA) de la pointe du jour : au-dessus de la courbe (moyenne sur 30 min), sous la
    puissance souscrite, pendant les créneaux les plus chargés (ils se suivent, de 18 h à 22 h)"""
    _, subscribed_va = PROFILES.get(usage_point_id, DEFAULT_PROFILE)
    curve = _curve_w(_consumption_wh(usage_point_id, day), day, _consumption_factor)
    curve_peak = max(watts for _, watts in curve)
    busiest = [slot for slot, watts in curve if watts == curve_peak]
    last_second = len(busiest) * SLOT.total_seconds() - 1
    peak_at = busiest[0] + timedelta(seconds=int(_draw(usage_point_id, day, "heure_pmax", 0, last_second)))
    return peak_at, min(round(curve_peak * _draw(usage_point_id, day, "pmax", 1.5, 3.0)), subscribed_va)


def _daily_readings(start: str, end: str, value: Callable[[date], int]) -> list[dict[str, Any]]:
    """Un point par jour, sans pas : comme chez Enedis, seul le pas global de la mesure (P1D) le donne"""
    return [{"value": str(value(day)), "date": day.isoformat()} for day in _days(start, end)]


def _curve_readings(
    start: str, end: str, energy_wh: Callable[[date], int], factor: Callable[[int], float]
) -> list[dict[str, Any]]:
    """Points datés du début de leur créneau, comme EnedisAdapter les rend"""
    return [
        {
            "value": str(watts),
            "date": slot.strftime(TIMESTAMP),
            "interval_length": "PT30M",
            "measure_type": "B",
        }
        for day in _days(start, end)
        for slot, watts in _curve_w(energy_wh(day), day, factor)
    ]


def _meter_reading(
    usage_point_id: str, start: str, end: str, reading_type: dict[str, str], readings: list[dict[str, Any]]
) -> dict[str, Any]:
    """Réponse de mesure au format v5"""
    return {
        "meter_reading": {
            "usage_point_id": usage_point_id,
            "start": start,
            "end": end,
            "quality": "CORRIGE",
            "reading_type": reading_type,
            "interval_reading": readings,
        }
    }


ENERGY_WH = {"unit": "Wh", "measurement_kind": "energy", "aggregate": "sum"}
POWER_W = {"unit": "W", "measurement_kind": "power", "aggregate": "average"}
MAX_POWER_VA = {"unit": "VA", "measurement_kind": "power", "aggregate": "maximum"}


class DemoAdapter:
    """Adapter that provides mock data for demo accounts"""

    DEMO_EMAIL = "demo@myelectricaldata.fr"

    def __init__(self) -> None:
        self.cache_service = cache_service

    async def is_demo_user(self, user_email: str) -> bool:
        """Check if user is a demo account"""
        return user_email == self.DEMO_EMAIL

    # Générateurs v5 : aucun cache, `client_secret` n'est là que pour garder la signature des adaptateurs

    async def _v5_get_consumption_daily(
        self, usage_point_id: str, start: str, end: str, client_secret: str
    ) -> dict[str, Any]:
        logger.debug(f"[DEMO] Generating daily consumption for {usage_point_id} from {start} to {end}")
        readings = _daily_readings(start, end, lambda day: _consumption_wh(usage_point_id, day))
        return _meter_reading(usage_point_id, start, end, ENERGY_WH, readings)

    async def _v5_get_consumption_detail(
        self, usage_point_id: str, start: str, end: str, client_secret: str
    ) -> dict[str, Any]:
        logger.debug(f"[DEMO] Generating consumption curve for {usage_point_id} from {start} to {end}")
        readings = _curve_readings(
            start, end, lambda day: _consumption_wh(usage_point_id, day), _consumption_factor
        )
        return _meter_reading(usage_point_id, start, end, POWER_W, readings)

    async def _v5_get_production_daily(
        self, usage_point_id: str, start: str, end: str, client_secret: str
    ) -> dict[str, Any]:
        logger.debug(f"[DEMO] Generating daily production for {usage_point_id} from {start} to {end}")
        readings = (
            _daily_readings(start, end, lambda day: _production_wh(usage_point_id, day))
            if usage_point_id == PDL_SOLAR
            else []
        )
        return _meter_reading(usage_point_id, start, end, ENERGY_WH, readings)

    async def _v5_get_production_detail(
        self, usage_point_id: str, start: str, end: str, client_secret: str
    ) -> dict[str, Any]:
        logger.debug(f"[DEMO] Generating production curve for {usage_point_id} from {start} to {end}")
        readings = (
            _curve_readings(start, end, lambda day: _production_wh(usage_point_id, day), _production_factor)
            if usage_point_id == PDL_SOLAR
            else []
        )
        return _meter_reading(usage_point_id, start, end, POWER_W, readings)

    async def _v5_get_max_power(
        self, usage_point_id: str, start: str, end: str, client_secret: str
    ) -> dict[str, Any]:
        logger.debug(f"[DEMO] Generating max power for {usage_point_id} from {start} to {end}")
        peaks = (_max_power(usage_point_id, day) for day in _days(start, end))
        readings = [{"value": str(va), "date": peak_at.strftime(TIMESTAMP)} for peak_at, va in peaks]
        return _meter_reading(usage_point_id, start, end, MAX_POWER_VA, readings)

    # ------------------------------------------------------------------
    # Format Data Connect 2026 : les générateurs ci-dessus produisent du v5,
    # converti avec les mêmes fonctions que le mode legacy de EnedisAdapter
    # ------------------------------------------------------------------

    async def get_consumption_daily(self, usage_point_id: str, start: str, end: str, client_secret: str) -> dict[str, Any]:
        data = await self._v5_get_consumption_daily(usage_point_id, start, end, client_secret)
        return v5_to_2026(data, grandeur_metier="CONS", grandeur_physique="EA", pas="P1D")

    async def get_consumption_detail(self, usage_point_id: str, start: str, end: str, client_secret: str) -> dict[str, Any]:
        data = await self._v5_get_consumption_detail(usage_point_id, start, end, client_secret)
        return v5_to_2026(data, grandeur_metier="CONS", grandeur_physique="PA")

    async def get_production_daily(self, usage_point_id: str, start: str, end: str, client_secret: str) -> dict[str, Any]:
        data = await self._v5_get_production_daily(usage_point_id, start, end, client_secret)
        return v5_to_2026(data, grandeur_metier="PROD", grandeur_physique="EA", pas="P1D")

    async def get_production_detail(self, usage_point_id: str, start: str, end: str, client_secret: str) -> dict[str, Any]:
        data = await self._v5_get_production_detail(usage_point_id, start, end, client_secret)
        return v5_to_2026(data, grandeur_metier="PROD", grandeur_physique="PA")

    async def get_max_power(self, usage_point_id: str, start: str, end: str, client_secret: str) -> dict[str, Any]:
        data = await self._v5_get_max_power(usage_point_id, start, end, client_secret)
        return v5_to_2026(data, grandeur_metier="CONS", grandeur_physique="PMA", pas="P1D")

    async def get_contract(self, usage_point_id: str, client_secret: str) -> dict[str, Any]:
        """Contrat agrégé 2026 (même forme que EnedisAdapter.get_contract)"""
        logger.debug(f"[DEMO] Fetching mock contract for {usage_point_id}")
        cached_data = await self.cache_service.get(f"demo:contract:{usage_point_id}", client_secret) or {}
        offpeak = cached_data.get("offpeak_hours")
        _, subscribed_va = PROFILES.get(usage_point_id, DEFAULT_PROFILE)
        return {
            "situation_contrat": [
                {
                    "contract_type": "Contrat GRD-F",
                    "segment": "C5",
                    "distribution_tariff": "Tarif BT<=36kVA Utilisation demo",
                    "subscribed_power": {
                        "value": str(cached_data.get("subscribed_power", subscribed_va // 1000)),
                        "unit": "kVA",
                    },
                }
            ],
            "synthese_contrat": {"consumption_last_activation_date": cached_data.get("activation_date")},
            "comptage": {"relais": {"plageHeuresCreuses": offpeak}} if offpeak else None,
        }

    async def get_address(self, usage_point_id: str, client_secret: str) -> dict[str, Any]:
        """Adresse au format donnees_generales_auto"""
        logger.debug(f"[DEMO] Fetching mock address for {usage_point_id}")
        cached_data = await self.cache_service.get(f"demo:address:{usage_point_id}", client_secret) or {}
        postal_code = cached_data.get("postal_code", "75001")
        city = cached_data.get("city", "Paris")
        return {
            "address": {
                "number_street_name": cached_data.get("street", "123 Rue de la Démo"),
                "postal_code_city": f"{postal_code} {city}",
                "insee_code": "75101",
            }
        }

    async def get_customer(self, usage_point_id: str, client_secret: str) -> list[dict[str, Any]]:
        """Identité au format situation_contrat_auto"""
        logger.debug(f"[DEMO] Fetching mock customer for {usage_point_id}")
        return [{"person": {"title": "M", "firstname": "Demo", "lastname": "User"}}]

    async def get_contact(self, usage_point_id: str, client_secret: str) -> list[dict[str, Any]]:
        """Coordonnées au format situation_contrat_auto"""
        logger.debug(f"[DEMO] Fetching mock contact for {usage_point_id}")
        return [{"contact_data": {"email": "demo@myelectricaldata.fr", "phone": "+33123456789"}}]


# Global instance
demo_adapter = DemoAdapter()
