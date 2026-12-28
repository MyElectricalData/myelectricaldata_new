"""Règles d'une grille tarifaire du catalogue, communes aux contributions et à la synchro des fournisseurs.

Une grille commence à minuit et finit à 23:59:59, heure de Paris (MED-159).
"""
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")

# Champs tarifaires d'une offre : une modification de l'un d'eux, et d'eux seuls, date les prix
PRICE_FIELDS: tuple[str, ...] = (
    "subscription_price", "base_price", "hc_price", "hp_price",
    "base_price_weekend", "hc_price_weekend", "hp_price_weekend",
    "tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp",
    "ejp_normal", "ejp_peak",
    "hc_price_winter", "hp_price_winter", "hc_price_summer", "hp_price_summer",
    "peak_day_price",
)


def start_of_day(day: date) -> datetime:
    """Minuit d'un jour à l'heure de Paris, en UTC (convention du valid_from d'une grille)."""
    return datetime.combine(day, time(0), tzinfo=PARIS).astimezone(UTC)


def paris_day(instant: datetime) -> date:
    """Jour de Paris d'un instant ; un instant sans fuseau est lu en UTC."""
    aware = instant if instant.tzinfo else instant.replace(tzinfo=UTC)
    return aware.astimezone(PARIS).date()


def to_price(value: object) -> Decimal | None:
    """Prix lu en Decimal ; None ou chaîne vide = pas de prix, valeur illisible = ValueError."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"Prix illisible: {value!r}")
    try:
        price = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"Prix illisible: {value!r}") from exc
    if not price.is_finite():
        raise ValueError(f"Prix illisible: {value!r}")
    return price


def same_price(left: object, right: object) -> bool:
    """Deux prix égaux en valeur décimale (0.25 == Decimal('0.25000')), None compris."""
    return to_price(left) == to_price(right)


def end_of_day(day: date) -> datetime:
    """Dernière seconde d'un jour à l'heure de Paris, en UTC.

    Une offre close « au 31/07 » reste en vigueur tout le 31/07 pour le simulateur et l'export HA,
    qui comparent valid_to à l'instant présent ; le front, lui, lit le jour 'YYYY-MM-DD'.
    """
    return datetime.combine(day, time(23, 59, 59), tzinfo=PARIS).astimezone(UTC)
