"""Tarifs réglementés de vente : Tarif Bleu et Tempo d'EDF (MED-284)

Leurs prix changent par arrêté, sans action du client : chaque jour se chiffre avec la grille en vigueur ce jour-là,
et non avec la seule grille choisie sur le PDL. Une offre de marché ou aux prix saisis garde ses prix.
Même règle que le site (apps/web/src/utils/regulatedTariff.ts).
"""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.energy_provider import EnergyOffer, EnergyProvider

PARIS = ZoneInfo("Europe/Paris")
REGULATED_PROVIDER = "EDF"
REGULATED_NAME = "Tarif Bleu"

# Prix au kWh qui rendent une grille utilisable, par type d'offre réglementée
REGULATED_PRICE_FIELDS: dict[str, tuple[str, ...]] = {
    "BASE": ("base_price",),
    "HC_HP": ("hc_price", "hp_price"),
    "TEMPO": ("tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp"),
}

_MIN = datetime.min.replace(tzinfo=UTC)
_MAX = datetime.max.replace(tzinfo=UTC)


def _has_regulated_name(offer: EnergyOffer) -> bool:
    # Tempo se reconnaît au type : ses grilles successives s'appellent « Tarif Bleu » puis « Tempo »
    return offer.offer_type == "TEMPO" or (offer.offer_type in REGULATED_PRICE_FIELDS and offer.name == REGULATED_NAME)


def is_regulated_offer(offer: EnergyOffer, provider_name: str | None) -> bool:
    """Offre au tarif réglementé : fournisseur EDF, « Tarif Bleu » en Base ou HC/HP, ou Tempo"""
    return provider_name == REGULATED_PROVIDER and _has_regulated_name(offer)


def _bounds(offer: EnergyOffer) -> tuple[datetime, datetime]:
    return offer.valid_from or _MIN, offer.valid_to or _MAX


def _is_usable_grid(offer: EnergyOffer) -> bool:
    """Une grille close (inactive avec une date de fin) reste valable pour le passé ; une grille retirée sans date de
    fin, incomplète ou de durée nulle ne l'est jamais"""
    start, end = _bounds(offer)
    return (
        (offer.is_active or offer.valid_to is not None)
        and start < end
        and all((getattr(offer, field) or 0) > 0 for field in REGULATED_PRICE_FIELDS[offer.offer_type])
    )


def paris_noon(day: date) -> datetime:
    """Midi à Paris : loin des bornes d'une grille (minuit, 23:59:59) et des changements d'heure"""
    return datetime.combine(day, time(12), PARIS)


def grid_for_day(grids: Iterable[EnergyOffer], day: date) -> EnergyOffer | None:
    """Grille en vigueur le jour civil de Paris `day` ; en cas de chevauchement, la plus récente"""
    noon = paris_noon(day)
    in_force = [grid for grid in grids if _bounds(grid)[0] <= noon <= _bounds(grid)[1]]
    return max(in_force, key=_bounds, default=None)


async def load_regulated_grids(db: AsyncSession, offer: EnergyOffer) -> list[EnergyOffer]:
    """Grilles successives de l'offre (même fournisseur, même type, même puissance), [] hors tarif réglementé"""
    if not _has_regulated_name(offer):
        return []
    result = await db.execute(
        select(EnergyOffer)
        .join(EnergyProvider, EnergyProvider.id == EnergyOffer.provider_id)
        .where(EnergyProvider.name == REGULATED_PROVIDER)
        .where(EnergyOffer.provider_id == offer.provider_id)
        .where(EnergyOffer.offer_type == offer.offer_type)
        .where(EnergyOffer.power_kva == offer.power_kva)
    )
    return [grid for grid in result.scalars().all() if _has_regulated_name(grid) and _is_usable_grid(grid)]
