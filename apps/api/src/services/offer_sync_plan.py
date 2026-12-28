"""Plan de synchronisation d'un fournisseur : une seule logique pour l'aperçu et pour l'application (MED-282).

`build_plan` compare les prix lus par le scraper aux seules grilles OUVERTES du fournisseur et n'écrit rien.
Une offre absente d'une grille lue ou un nom inconnu du catalogue n'y sont que proposés : l'admin choisit.
Une offre dont la grille n'a pas été lue est « non suivie » : montrée, jamais fermable (MED-290).
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
import hashlib
import json
from typing import Iterable, Literal, NamedTuple, Sequence

from ..models import EnergyOffer
from .offer_grids import PRICE_FIELDS, paris_day, to_price
from .price_scrapers.base import OfferData

# Précision des colonnes de prix (Numeric(10, 5))
PRICE_STEP = Decimal("0.00001")

# (fournisseur, type, nom lu) -> nom au catalogue, si la puissance lue y est ouverte sous ce nom
# ou si aucune offre ouverte de ce type ne porte le nom lu.
# EDF publie Tempo comme une option du Tarif Bleu ; le catalogue en fait une offre « Tempo ».
NAME_ALIASES: dict[tuple[str, str, str], str] = {("EDF", "TEMPO", "Tarif Bleu"): "Tempo"}

ConflictReason = Literal["duplicate_scraped", "duplicate_open", "missing_price", "older_date"]


class OfferKey(NamedTuple):
    """Identité d'une grille au catalogue d'un fournisseur."""

    name: str
    offer_type: str
    power_kva: int | None

    def __str__(self) -> str:
        return json.dumps(list(self), ensure_ascii=False)


@dataclass(frozen=True)
class Creation:
    """Offre lue sans grille ouverte : créée seulement si l'admin la coche."""

    key: OfferKey
    scraped: OfferData
    day: date


@dataclass(frozen=True)
class Change:
    """Grille ouverte dont un prix change : corrigée en place le même jour de Paris, remplacée sinon."""

    offer: EnergyOffer
    scraped: OfferData
    day: date
    action: Literal["correct", "replace"]
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Conflict:
    """Lecture qu'on ne sait pas appliquer sans risque : montrée, jamais écrite."""

    key: OfferKey
    reason: ConflictReason


@dataclass
class SyncPlan:
    fingerprint: str
    creations: list[Creation] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    absent: list[EnergyOffer] = field(default_factory=list)  # Leur grille est lue, sans elles
    untracked: list[EnergyOffer] = field(default_factory=list)  # Leur grille ou leur puissance n'est pas lue
    conflicts: list[Conflict] = field(default_factory=list)
    unchanged: int = 0


def stored_price(value: object) -> Decimal | None:
    """Prix tel que la base le garde, arrondi à 5 décimales."""
    price = to_price(value)
    return None if price is None else price.quantize(PRICE_STEP, rounding=ROUND_HALF_UP)


def _prices(source: EnergyOffer | OfferData) -> dict[str, Decimal]:
    """Prix renseignés d'une grille ; 0 et absent sont le même « pas de prix »."""
    prices = {name: stored_price(getattr(source, name)) for name in PRICE_FIELDS}
    return {name: price for name, price in prices.items() if price}


def _offer_key(offer: EnergyOffer) -> OfferKey:
    return OfferKey(offer.name, offer.offer_type, offer.power_kva)


def _fingerprint(
    open_offers: Sequence[EnergyOffer],
    readings: dict[OfferKey, list[tuple[OfferData, date]]],
    unread: set[OfferKey],
) -> str:
    """Empreinte de ce que l'admin a vu : grilles ouvertes et tout ce qui serait écrit, sans horodatage ni ordre."""

    def prices(source: EnergyOffer | OfferData) -> dict[str, str]:
        return {name: str(price) for name, price in _prices(source).items()}

    content = [
        sorted(
            json.dumps([o.id, _offer_key(o), str(o.valid_from and paris_day(o.valid_from)), prices(o)])
            for o in open_offers
        ),
        sorted(
            json.dumps(
                [key, day.isoformat(), prices(scraped), scraped.offer_url, scraped.description, scraped.hc_schedules],
                sort_keys=True,
            )
            for key, group in readings.items()
            for scraped, day in group
        ),
        sorted(map(str, unread)),
    ]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()


def build_plan(
    provider_name: str,
    open_offers: Sequence[EnergyOffer],
    scraped_offers: Sequence[OfferData],
    now: datetime | None = None,
    unread_powers: Iterable[tuple[str, str, int]] = (),
) -> SyncPlan:
    """Compare la lecture aux grilles ouvertes (is_active, sans valid_to) du fournisseur, sans rien modifier.

    Les grilles closes n'ont pas à être passées : l'historique n'entre jamais dans la comparaison.
    Une lecture sans date commence aujourd'hui, une grille en base sans date est réputée antérieure.
    `unread_powers` : (nom, type, kVA) que la grille lue porte peut-être, mais qui n'ont pas pu être lus.
    """
    today = paris_day(now or datetime.now(UTC))
    open_by_key: dict[OfferKey, list[EnergyOffer]] = defaultdict(list)
    for offer in open_offers:
        open_by_key[_offer_key(offer)].append(offer)
    open_names = {(key.name, key.offer_type) for key in open_by_key}

    def catalogue_key(key: OfferKey) -> OfferKey:
        alias = NAME_ALIASES.get((provider_name, key.offer_type, key.name))
        if alias and key not in open_by_key:
            renamed = key._replace(name=alias)
            if renamed in open_by_key or (key.name, key.offer_type) not in open_names:
                return renamed
        return key

    readings: dict[OfferKey, list[tuple[OfferData, date]]] = defaultdict(list)
    for scraped in scraped_offers:
        key = catalogue_key(OfferKey(scraped.name, scraped.offer_type, scraped.power_kva))
        day = paris_day(scraped.valid_from) if scraped.valid_from else today
        readings[key].append((scraped, day))

    unread = {catalogue_key(OfferKey(*power)) for power in unread_powers}

    plan = SyncPlan(fingerprint=_fingerprint(open_offers, readings, unread))
    for key, group in readings.items():
        candidates = open_by_key.get(key, [])
        scraped, day = min(group, key=lambda reading: reading[1])
        new = _prices(scraped)
        if any(_prices(other) != new for other, _ in group):
            plan.conflicts.append(Conflict(key, "duplicate_scraped"))
            continue
        if not candidates:
            plan.creations.append(Creation(key, scraped, day))
            continue
        if len(candidates) > 1:
            plan.conflicts.append(Conflict(key, "duplicate_open"))
            continue

        offer = candidates[0]
        old = _prices(offer)
        changed = tuple(name for name in PRICE_FIELDS if name in new and new[name] != old.get(name))
        old_day = paris_day(offer.valid_from) if offer.valid_from else None
        if not changed:
            # Un prix seulement absent de la lecture n'est pas un changement de tarif
            plan.unchanged += 1
        elif old.keys() - new.keys():
            plan.conflicts.append(Conflict(key, "missing_price"))
        elif old_day is not None and day < old_day:
            plan.conflicts.append(Conflict(key, "older_date"))
        else:
            plan.changes.append(Change(offer, scraped, day, "correct" if day == old_day else "replace", changed))

    grids_read = {(key.name, key.offer_type) for key in readings}
    for offer in open_offers:
        key = _offer_key(offer)
        if key in readings:
            continue
        absent = (key.name, key.offer_type) in grids_read and key not in unread
        (plan.absent if absent else plan.untracked).append(offer)
    return plan
