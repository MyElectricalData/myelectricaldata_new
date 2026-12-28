"""Service for updating energy provider prices"""
from dataclasses import dataclass
from datetime import datetime, timedelta, UTC
from typing import Any, Collection, Dict, List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import inspect
import uuid
import logging

from ..models import EnergyProvider, EnergyOffer
from .offer_grids import PRICE_FIELDS, end_of_day, paris_day, start_of_day
from .offer_sync_plan import Change, Creation, OfferKey, SyncPlan, build_plan, stored_price
from .price_scrapers import EDFPriceScraper, EnercoopPriceScraper, TotalEnergiesPriceScraper, PrimeoEnergiePriceScraper, EngieScraper, AlpiqScraper, AlternaScraper, EkwateurScraper, OctopusScraper, VattenfallScraper, MintEnergieScraper
from .price_scrapers.base import OfferData, admin_reason

logger = logging.getLogger(__name__)

# Paramètres d'OfferData : les autres clés de to_dict (is_active, price_updated_at) ne se relisent pas
OFFER_DATA_FIELDS = frozenset(inspect.signature(OfferData).parameters)

# Une exception imprévue peut citer du SQL ou des données : l'écran ne reçoit que ce message
INTERNAL_ERROR = "Erreur interne pendant la synchronisation : le détail est dans le journal du serveur."


@dataclass
class Reading:
    """Prix lus chez un fournisseur ; `used_fallback` = prix codés en dur, jamais applicables."""

    offers: List[OfferData]
    used_fallback: bool = False
    fallback_reason: str | None = None
    failure_reason: str | None = None  # Lecture vide, jamais mise en cache

    def to_cache(self) -> Dict[str, Any]:
        return {
            "offers": [offer.to_dict(for_json=True) for offer in self.offers],
            "used_fallback": self.used_fallback,
            "fallback_reason": self.fallback_reason,
        }

    @classmethod
    def from_cache(cls, cached: Dict[str, Any]) -> "Reading":
        offers = []
        for cached_offer in cached["offers"]:
            values = {name: value for name, value in cached_offer.items() if name in OFFER_DATA_FIELDS}
            for name in ("valid_from", "valid_to"):
                if values.get(name):
                    values[name] = datetime.fromisoformat(values[name])
            offers.append(OfferData(**values))
        return cls(offers, cached["used_fallback"], cached["fallback_reason"])


class SyncRefused(Exception):
    """Synchronisation refusée sans aucune écriture ; `reason` est le code d'erreur rendu par l'API."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class PriceUpdateService:
    """Service to update energy provider prices from scrapers"""

    # Mapping of provider names to their scrapers
    SCRAPERS = {
        "EDF": EDFPriceScraper,
        "Enercoop": EnercoopPriceScraper,
        "TotalEnergies": TotalEnergiesPriceScraper,
        "Priméo Énergie": PrimeoEnergiePriceScraper,
        "Engie": EngieScraper,
        "ALPIQ": AlpiqScraper,
        "Alterna": AlternaScraper,
        "Ekwateur": EkwateurScraper,
        "Octopus": OctopusScraper,
        "Vattenfall": VattenfallScraper,
        "Mint Énergie": MintEnergieScraper,
    }

    # Default provider info (website URLs)
    PROVIDER_DEFAULTS = {
        "EDF": {"website": "https://particulier.edf.fr"},
        "Enercoop": {"website": "https://www.enercoop.fr"},
        "TotalEnergies": {"website": "https://totalenergies.fr"},
        "Priméo Énergie": {"website": "https://www.primeo-energie.fr"},
        "Engie": {"website": "https://particuliers.engie.fr"},
        "ALPIQ": {"website": "https://particuliers.alpiq.fr"},
        "Alterna": {"website": "https://www.alterna-energie.fr"},
        "Ekwateur": {"website": "https://ekwateur.fr"},
        "Octopus": {"website": "https://octopusenergy.fr"},
        "Vattenfall": {"website": "https://www.vattenfall.fr"},
        "Mint Énergie": {"website": "https://www.mint-energie.com"},
    }

    def __init__(self, db: AsyncSession):
        self.db = db

    @classmethod
    def get_default_scraper_urls(cls, provider_name: str) -> list[str] | None:
        """Get default scraper URLs from the scraper class"""
        scraper_class = cls.SCRAPERS.get(provider_name)
        if not scraper_class:
            return None

        # Instantiate scraper with no URLs to get defaults
        scraper = scraper_class(scraper_urls=None)  # type: ignore
        return scraper.scraper_urls if hasattr(scraper, 'scraper_urls') else None

    async def _find_provider(self, name: str, lock: bool = False) -> EnergyProvider | None:
        """Fournisseur en base, relu et verrouillé jusqu'à la fin de la transaction si `lock` (sans effet sous SQLite)."""
        query = select(EnergyProvider).where(EnergyProvider.name == name)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(query)).scalar_one_or_none()

    async def _open_offers(self, provider: EnergyProvider | None, lock: bool = False) -> List[EnergyOffer]:
        """
        Grilles ouvertes du fournisseur : les grilles closes (historique) ne sont jamais comparées ni modifiées.

        `lock` les verrouille aussi : une édition manuelle ne passe pas par le verrou du fournisseur.
        """
        if provider is None:
            return []
        query = (
            select(EnergyOffer)
            .where(
                EnergyOffer.provider_id == provider.id,
                EnergyOffer.is_active.is_(True),
                EnergyOffer.valid_to.is_(None),
            )
            .order_by(EnergyOffer.name, EnergyOffer.offer_type, EnergyOffer.power_kva, EnergyOffer.id)
            .execution_options(populate_existing=True)
        )
        result = await self.db.execute(query.with_for_update() if lock else query)
        return list(result.scalars().all())

    async def _read_prices(self, provider_name: str, provider: EnergyProvider | None) -> Reading:
        """Lit les prix du fournisseur aux URL enregistrées en base (URL par défaut du scraper sinon)."""
        scraper = self.SCRAPERS[provider_name](scraper_urls=provider.scraper_urls if provider else None)  # type: ignore
        offers = await scraper.scrape()
        fallback_reason = admin_reason(scraper.fallback_reason) if scraper.fallback_reason else None
        return Reading(offers, scraper.used_fallback, fallback_reason, scraper.failure_reason)

    @staticmethod
    def _unreadable(provider_name: str, reason: str | None) -> str:
        """Message d'écran d'une lecture sans aucun tarif exploitable."""
        return f"Lecture des tarifs {provider_name} impossible : {reason or 'raison inconnue'}."

    async def update_provider(
        self,
        provider_name: str,
        fingerprint: str | None = None,
        create: Collection[str] = (),
        close: Collection[str] = (),
        cached: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """
        Apply the plan an admin has just previewed, all or nothing

        The plan is computed again from the database and the prices read: it only applies if its
        fingerprint is the previewed one. Without a choice, nothing but the announced changes is written.

        Args:
            provider_name: Name of the provider (EDF, Enercoop, TotalEnergies)
            fingerprint: Fingerprint of the preview (mandatory)
            create: Keys of the new offers to create (`offers_to_create[].key`)
            close: Ids of the absent offers to close (`offers_to_deactivate[].id`)
            cached: Optional reading kept by the preview (avoids re-scraping)

        Returns:
            Dict with update results, or `success: False` with a `code` when refused
        """
        if provider_name not in self.SCRAPERS:
            return {"success": False, "error": f"Unknown provider: {provider_name}"}

        logger.info(f"Starting price update for {provider_name}")

        try:
            result = await self._apply(provider_name, fingerprint, set(create), set(close), cached)
            await self.db.commit()
        except SyncRefused as refusal:
            await self.db.rollback()
            logger.warning(f"Update of {provider_name} refused ({refusal.reason})")
            return {"success": False, "code": refusal.reason, "error": str(refusal)}
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Error updating {provider_name}: {str(e)}", exc_info=True)
            return {"success": False, "error": INTERNAL_ERROR}

        logger.info(
            f"Successfully updated {provider_name}: {result['offers_created']} created, "
            f"{result['offers_updated']} updated, {result['offers_closed']} closed"
        )
        return {"success": True, "provider": provider_name, **result, "updated_at": datetime.now(UTC).isoformat()}

    async def _apply(
        self, provider_name: str, fingerprint: str | None, create: set[str], close: set[str], cached: Dict[str, Any] | None
    ) -> Dict[str, int]:
        """Contrôle la demande puis écrit le plan dans la transaction courante, sans la valider."""
        if not fingerprint:
            raise SyncRefused("PREVIEW_REQUIRED", "Prévisualisez les changements de ce fournisseur avant de les appliquer.")

        # La lecture peut durer : elle précède le verrou
        if cached:
            reading = Reading.from_cache(cached)
        else:
            reading = await self._read_prices(provider_name, await self._find_provider(provider_name))
        if not reading.offers:
            raise SyncRefused("READ_FAILED", self._unreadable(provider_name, reading.failure_reason))
        if reading.used_fallback:
            raise SyncRefused(
                "FALLBACK_PRICES",
                f"{self._unreadable(provider_name, reading.fallback_reason)} "
                "Les prix de secours ne peuvent pas être appliqués.",
            )

        # Verrou AVANT de lire les grilles : une synchro concurrente voit le catalogue validé par la première
        provider = await self._find_provider(provider_name, lock=True)
        plan = build_plan(provider_name, await self._open_offers(provider, lock=True), reading.offers)
        if plan.fingerprint != fingerprint:
            raise SyncRefused(
                "PREVIEW_STALE",
                "Le catalogue ou les tarifs lus ont changé depuis l'aperçu : relancez la prévisualisation.",
            )
        creations = {str(creation.key): creation for creation in plan.creations}
        absent = {offer.id: offer for offer in plan.absent}
        if create - creations.keys() or close - absent.keys():
            raise SyncRefused(
                "INVALID_CHOICE", "Une offre cochée ne fait pas partie de l'aperçu : relancez la prévisualisation."
            )

        if create and provider is None:
            provider = await self._get_or_create_provider(provider_name)
        for key, creation in creations.items():
            if key in create and provider is not None:
                self._create_offer(provider.id, creation)
        for change in plan.changes:
            if change.action == "correct":
                self._correct_offer(change)
            else:
                self._replace_offer(change)
        today = paris_day(datetime.now(UTC))
        for offer_id in close:
            offer = absent[offer_id]
            # Une grille à venir n'est jamais close avant son début
            offer.valid_to = end_of_day(max(today, paris_day(offer.valid_from)) if offer.valid_from else today)

        replaced = sum(change.action == "replace" for change in plan.changes)
        return {
            "offers_created": len(create) + replaced,
            "offers_updated": len(plan.changes) - replaced,
            "offers_closed": len(close) + replaced,
        }

    def _create_offer(self, provider_id: str, creation: Creation, previous: EnergyOffer | None = None) -> None:
        """Ouvre une grille à minuit, heure de Paris ; une information non lue est reprise de la grille remplacée."""
        scraped = creation.scraped
        self.db.add(
            EnergyOffer(
                provider_id=provider_id,
                name=creation.key.name,
                offer_type=creation.key.offer_type,
                power_kva=creation.key.power_kva,
                description=scraped.description or (previous.description if previous else None),
                hc_schedules=scraped.hc_schedules or (previous.hc_schedules if previous else None),
                offer_url=scraped.offer_url or (previous.offer_url if previous else None),
                valid_from=start_of_day(creation.day),
                price_updated_at=datetime.now(UTC),
                **{name: stored_price(getattr(scraped, name)) for name in PRICE_FIELDS},
            )
        )

    def _correct_offer(self, change: Change) -> None:
        """Corrige les prix de la grille du même jour : id, dates et PDL rattachés gardés."""
        for name in change.fields:
            setattr(change.offer, name, stored_price(getattr(change.scraped, name)))
        if change.scraped.offer_url:
            change.offer.offer_url = change.scraped.offer_url
        change.offer.price_updated_at = datetime.now(UTC)

    def _replace_offer(self, change: Change) -> None:
        """Clôt la grille à la veille (elle reste is_active, comme pour une contribution) et ouvre la nouvelle."""
        offer = change.offer
        offer.valid_to = end_of_day(change.day - timedelta(days=1))
        key = OfferKey(offer.name, offer.offer_type, offer.power_kva)
        self._create_offer(offer.provider_id, Creation(key, change.scraped, change.day), previous=offer)

    async def _get_or_create_provider(self, name: str) -> EnergyProvider:
        """Get existing provider or create new one with default values"""
        result = await self.db.execute(select(EnergyProvider).where(EnergyProvider.name == name))
        provider = result.scalar_one_or_none()

        # Get default values
        defaults = self.PROVIDER_DEFAULTS.get(name, {})
        default_urls = self.get_default_scraper_urls(name)

        if not provider:
            # Create new provider with defaults
            logger.info(f"Creating new provider: {name} with default URLs")
            provider = EnergyProvider(
                id=str(uuid.uuid4()),
                name=name,
                website=defaults.get("website"),
                scraper_urls=default_urls,
                is_active=True,
            )
            self.db.add(provider)
            await self.db.flush()
        else:
            # Update existing provider if scraper_urls is missing
            updated = False
            if not provider.scraper_urls and default_urls:
                provider.scraper_urls = default_urls
                updated = True
                logger.info(f"Updated provider {name} with default scraper URLs")
            if not provider.website and defaults.get("website"):
                provider.website = defaults.get("website")
                updated = True
            if updated:
                await self.db.flush()

        return provider

    async def get_active_offers(self, provider_name: str | None = None) -> List[EnergyOffer]:
        """
        Get all active offers, optionally filtered by provider

        Args:
            provider_name: Optional provider name filter

        Returns:
            List of active offers
        """
        query = select(EnergyOffer).where(EnergyOffer.is_active == True)  # noqa: E712

        if provider_name:
            result = await self.db.execute(select(EnergyProvider).where(EnergyProvider.name == provider_name))
            provider = result.scalar_one_or_none()
            if provider:
                query = query.where(EnergyOffer.provider_id == provider.id)

        result = await self.db.execute(query.order_by(EnergyOffer.name))
        return list(result.scalars().all())  # type: ignore

    async def preview_provider_update(self, provider_name: str) -> Dict[str, Any]:
        """
        Preview what would happen when updating a provider (DRY RUN - no DB changes)

        Args:
            provider_name: Name of the provider (EDF, Enercoop, TotalEnergies)

        Returns:
            Dict with preview results
        """
        if provider_name not in self.SCRAPERS:
            return {"success": False, "error": f"Unknown provider: {provider_name}"}

        logger.info(f"Starting preview for {provider_name}")
        empty: Dict[str, Any] = {
            "offers_to_create": [], "offers_to_update": [], "offers_to_deactivate": [], "conflicts": []
        }

        try:
            provider = await self._find_provider(provider_name)
            reading = await self._read_prices(provider_name, provider)
            if not reading.offers:
                return {"success": False, "error": self._unreadable(provider_name, reading.failure_reason), **empty}

            current_offers = await self._open_offers(provider)
            plan = build_plan(provider_name, current_offers, reading.offers)
            preview = self._describe(plan)
            logger.info(f"Preview for {provider_name}: {preview['summary']}")
            preview["summary"] |= {"total_current": len(current_offers), "total_scraped": len(reading.offers)}

            return {
                "success": True,
                "provider": provider_name,
                **preview,
                "used_fallback": reading.used_fallback,
                "fallback_reason": reading.fallback_reason,
                "reading": reading.to_cache(),  # Kept by the route until the plan is applied
            }

        except Exception as e:
            logger.error(f"Error previewing {provider_name}: {str(e)}", exc_info=True)
            return {"success": False, "error": INTERNAL_ERROR, **empty}

    def _describe(self, plan: SyncPlan) -> Dict[str, Any]:
        """Plan en données d'API ; `valid_from` est toujours le début de la grille qui en résulterait."""
        updates = []
        for change in plan.changes:
            offer = change.offer
            correction = change.action == "correct" and offer.valid_from is not None
            updates.append({
                "id": offer.id,
                "name": offer.name,
                "offer_type": offer.offer_type,
                "power_kva": offer.power_kva,
                "action": change.action,
                "valid_from": (offer.valid_from if correction else start_of_day(change.day)).isoformat(),
                "current": self._offer_to_dict(offer),
                "new": change.scraped.to_dict(for_json=True) | {"name": offer.name},
                "changes": {
                    name: {
                        "old": float(getattr(offer, name) or 0),
                        "new": float(stored_price(getattr(change.scraped, name)) or 0),
                    }
                    for name in change.fields
                },
            })
        return {
            "fingerprint": plan.fingerprint,
            "offers_to_create": [
                creation.scraped.to_dict(for_json=True)
                | {
                    "key": str(creation.key),
                    "name": creation.key.name,
                    "valid_from": start_of_day(creation.day).isoformat(),
                }
                for creation in plan.creations
            ],
            "offers_to_update": updates,
            "offers_to_deactivate": [{"id": offer.id, **self._offer_to_dict(offer)} for offer in plan.absent],
            "conflicts": [{**conflict.key._asdict(), "reason": conflict.reason} for conflict in plan.conflicts],
            "summary": {
                "new": len(plan.creations),
                "updated": len(plan.changes),
                "deactivated": len(plan.absent),
                "unchanged": plan.unchanged,
                "conflicts": len(plan.conflicts),
            },
        }

    def _offer_to_dict(self, offer: EnergyOffer) -> Dict[str, Any]:
        """Convert EnergyOffer model to dict for comparison"""
        return {
            "name": offer.name,
            "offer_type": offer.offer_type,
            "description": offer.description,
            "subscription_price": offer.subscription_price,
            "base_price": offer.base_price,
            "hc_price": offer.hc_price,
            "hp_price": offer.hp_price,
            "base_price_weekend": offer.base_price_weekend,
            "hp_price_weekend": offer.hp_price_weekend,
            "hc_price_weekend": offer.hc_price_weekend,
            "tempo_blue_hc": offer.tempo_blue_hc,
            "tempo_blue_hp": offer.tempo_blue_hp,
            "tempo_white_hc": offer.tempo_white_hc,
            "tempo_white_hp": offer.tempo_white_hp,
            "tempo_red_hc": offer.tempo_red_hc,
            "tempo_red_hp": offer.tempo_red_hp,
            "ejp_normal": offer.ejp_normal,
            "ejp_peak": offer.ejp_peak,
            "hc_price_winter": offer.hc_price_winter,
            "hp_price_winter": offer.hp_price_winter,
            "hc_price_summer": offer.hc_price_summer,
            "hp_price_summer": offer.hp_price_summer,
            "peak_day_price": offer.peak_day_price,
            "hc_schedules": offer.hc_schedules,
            "power_kva": offer.power_kva,
        }
