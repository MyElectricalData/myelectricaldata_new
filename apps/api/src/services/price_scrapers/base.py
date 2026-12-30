"""Base class for energy provider price scrapers"""
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Callable, Iterable, Sequence, TypeVar
from dataclasses import dataclass
from datetime import date, datetime, UTC
from concurrent.futures import ProcessPoolExecutor
import hashlib
import multiprocessing
import asyncio
import logging
import re
from urllib.parse import unquote, urlsplit

from . import safe_download
from ..offer_grids import paris_day
from .pdf_lines import read_lines

logger = logging.getLogger(__name__)

# IMPORTANT: Use "spawn" instead of "fork" to avoid deadlocks with asyncio/uvicorn
# Fork copies the entire process state including event loops, causing issues
# Spawn creates a fresh Python interpreter, which is safer with async code
_mp_context = multiprocessing.get_context("spawn")

# Shared process pool for CPU-intensive PDF parsing
# ProcessPoolExecutor bypasses Python's GIL, allowing true parallel CPU usage
# This enables pdfminer to use multiple cores for faster parsing
pdf_executor = ProcessPoolExecutor(max_workers=4, mp_context=_mp_context)

# Documents d'un fournisseur lus en même temps. À trois, le pod de prod atteint sa limite de CPU et ralentit les
# requêtes des clients (MED-290)
PARALLEL_DOCUMENTS = 2

T = TypeVar('T')


async def run_sync_in_process(func: Callable[..., T], *args: Any) -> T:
    """
    Run a synchronous function in a process pool to bypass Python's GIL.
    Use this for CPU-intensive operations like PDF parsing.

    Args:
        func: The synchronous function to run (must be picklable - defined at module level)
        *args: Arguments to pass to the function (must be picklable)

    Returns:
        The result of the function
    """
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(pdf_executor, func, *args)


# Puissances souscrites (kVA) d'une grille classique ; TotalEnergies et ALPIQ vendent aussi les intermédiaires
STANDARD_POWERS = (3, 6, 9, 12, 15, 18, 24, 30, 36)

# Prix qu'une offre lue doit porter, selon son type
REQUIRED_PRICES: dict[str, tuple[str, ...]] = {
    "BASE": ("base_price",),
    "HC_HP": ("hc_price", "hp_price"),
    "TEMPO": (
        "tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp",
    ),
    "BASE_WEEKEND": ("base_price", "base_price_weekend"),
    "HC_WEEKEND": ("hc_price", "hp_price", "hc_price_weekend", "hp_price_weekend"),
    "SEASONAL": ("hc_price_summer", "hp_price_summer", "hc_price_winter", "hp_price_winter"),
}


# Prix TTC du kWh plausible, en euros : hors de là, le document a changé d'unité (centimes, €/MWh)
KWH_PRICE_RANGE = (0.03, 2.0)


class GrilleInattendueError(Exception):
    """Le document n'a pas la forme attendue : rien n'en est repris, un prix pourrait changer de colonne (MED-281).

    Un seul argument, le message, rédigé pour l'administrateur : l'erreur revient d'un autre processus (pickle).
    """


class AucunDocumentLuError(Exception):
    """Aucun document du fournisseur n'est exploitable ; le message nomme chacun d'eux et sa raison."""


def document_name(url: str) -> str:
    """Nom court d'un document, sans hôte ni paramètres"""
    parts = urlsplit(url)
    return unquote(parts.path.rstrip("/")).rpartition("/")[2] or parts.hostname or "sans nom"


def admin_reason(reason: str) -> str:
    """
    Rewrite the scrapers' error messages for the admin screen (MED-282)

    The text of a caught exception, URL credentials and query strings stay in the server log.
    """
    reason = re.sub(r"^Échec complet du scraping [^:]*: ", "", reason)
    reason = re.sub(r"https?://[^\s|]*[^\s|:]", lambda url: f"{urlsplit(url[0]).hostname}{urlsplit(url[0]).path}", reason)
    parts = [
        re.sub(r"^(Erreur.*?) ?: .*", r"\1 : site injoignable ou document illisible", part, flags=re.DOTALL)
        for part in reason.split(" | ")
    ]
    text = re.sub(r"\bdu (?:scraping|parsing)\b", "de la lecture", " | ".join(parts))
    return re.sub(r"\(HTTP (404|410)\)", r"(adresse introuvable, HTTP \1)", text)


@dataclass(frozen=True)
class ReadDocument:
    """Texte d'un document, avec le jour (Paris) et l'empreinte de sa lecture ; ses octets ne sont pas gardés."""

    pages: list[list[str]]
    read_on: date
    sha256: str


class OfferData:
    """Data class for energy offer information"""

    def __init__(
        self,
        name: str,
        offer_type: str,
        description: str | None = None,
        subscription_price: float = 0.0,
        base_price: float | None = None,
        hc_price: float | None = None,
        hp_price: float | None = None,
        base_price_weekend: float | None = None,
        hp_price_weekend: float | None = None,
        hc_price_weekend: float | None = None,
        tempo_blue_hc: float | None = None,
        tempo_blue_hp: float | None = None,
        tempo_white_hc: float | None = None,
        tempo_white_hp: float | None = None,
        tempo_red_hc: float | None = None,
        tempo_red_hp: float | None = None,
        ejp_normal: float | None = None,
        ejp_peak: float | None = None,
        hc_price_winter: float | None = None,
        hp_price_winter: float | None = None,
        hc_price_summer: float | None = None,
        hp_price_summer: float | None = None,
        peak_day_price: float | None = None,
        hc_schedules: Dict[str, str] | None = None,
        power_kva: int | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        offer_url: str | None = None,
        source_url: str | None = None,
        source_read_on: date | None = None,
        source_sha256: str | None = None,
    ):
        self.name = name
        self.offer_type = offer_type
        self.description = description
        self.subscription_price = subscription_price
        self.base_price = base_price
        self.hc_price = hc_price
        self.hp_price = hp_price
        self.base_price_weekend = base_price_weekend
        self.hp_price_weekend = hp_price_weekend
        self.hc_price_weekend = hc_price_weekend
        self.tempo_blue_hc = tempo_blue_hc
        self.tempo_blue_hp = tempo_blue_hp
        self.tempo_white_hc = tempo_white_hc
        self.tempo_white_hp = tempo_white_hp
        self.tempo_red_hc = tempo_red_hc
        self.tempo_red_hp = tempo_red_hp
        self.ejp_normal = ejp_normal
        self.ejp_peak = ejp_peak
        self.hc_price_winter = hc_price_winter
        self.hp_price_winter = hp_price_winter
        self.hc_price_summer = hc_price_summer
        self.hp_price_summer = hp_price_summer
        self.peak_day_price = peak_day_price
        self.hc_schedules = hc_schedules
        self.power_kva = power_kva
        self.valid_from = valid_from
        self.valid_to = valid_to
        self.offer_url = offer_url
        self.source_url = source_url
        self.source_read_on = source_read_on
        self.source_sha256 = source_sha256

    def to_dict(self, for_json: bool = False) -> Dict[str, Any]:
        """
        Convert to dictionary for database insertion or JSON serialization.

        Args:
            for_json: If True, convert dates to ISO strings for JSON serialization
        """
        result = {
            "name": self.name,
            "offer_type": self.offer_type,
            "description": self.description,
            "subscription_price": self.subscription_price,
            "base_price": self.base_price,
            "hc_price": self.hc_price,
            "hp_price": self.hp_price,
            "base_price_weekend": self.base_price_weekend,
            "hp_price_weekend": self.hp_price_weekend,
            "hc_price_weekend": self.hc_price_weekend,
            "tempo_blue_hc": self.tempo_blue_hc,
            "tempo_blue_hp": self.tempo_blue_hp,
            "tempo_white_hc": self.tempo_white_hc,
            "tempo_white_hp": self.tempo_white_hp,
            "tempo_red_hc": self.tempo_red_hc,
            "tempo_red_hp": self.tempo_red_hp,
            "ejp_normal": self.ejp_normal,
            "ejp_peak": self.ejp_peak,
            "hc_price_winter": self.hc_price_winter,
            "hp_price_winter": self.hp_price_winter,
            "hc_price_summer": self.hc_price_summer,
            "hp_price_summer": self.hp_price_summer,
            "peak_day_price": self.peak_day_price,
            "hc_schedules": self.hc_schedules,
            "power_kva": self.power_kva,
            "offer_url": self.offer_url,
            "source_url": self.source_url,
            "source_sha256": self.source_sha256,
            "is_active": True,
        }

        if for_json:
            # Convert datetime to ISO string for JSON serialization (cache)
            result["valid_from"] = self.valid_from.isoformat() if self.valid_from else None
            result["valid_to"] = self.valid_to.isoformat() if self.valid_to else None
            result["source_read_on"] = self.source_read_on.isoformat() if self.source_read_on else None
            result["price_updated_at"] = datetime.now(UTC).isoformat()
        else:
            # Keep native datetime for database insertion
            result["valid_from"] = self.valid_from  # type: ignore
            result["valid_to"] = self.valid_to  # type: ignore
            result["source_read_on"] = self.source_read_on  # type: ignore
            result["price_updated_at"] = datetime.now(UTC)  # type: ignore

        return result


class BasePriceScraper(ABC):
    """
    Reads the offers of a provider from its public price documents (MED-283)

    A price is only returned when it was read in a document: there are no hardcoded prices. What could not be read
    is named in `unread`.
    """

    # Documents lus si aucune adresse n'est enregistrée en base
    DEFAULT_URLS: tuple[str, ...] = ()
    # Puissances que le fournisseur peut vendre (kVA)
    POWERS: Sequence[int] = STANDARD_POWERS

    def __init__(self, provider_name: str, scraper_urls: list[str] | None = None):
        self.provider_name = provider_name
        self.scraper_urls = list(scraper_urls or self.DEFAULT_URLS)
        self.logger = logging.getLogger(f"{__name__}.{self.__class__.__name__}")
        # Documents et puissances que la dernière lecture n'a pas pu lire, lisibles par un admin
        self.unread: list[str] = []
        # Puissances manquantes d'une grille lue : (nom de l'offre, type, kVA). Leurs offres ne sont pas « absentes »
        self.unread_powers: set[tuple[str, str, int]] = set()
        # Why scrape() returned nothing, readable by an admin
        self.failure_reason: str | None = None

    @staticmethod
    def read_document(content: bytes) -> list[list[str]]:
        """Lignes de texte de chaque page d'un PDF"""
        try:
            return read_lines(content)
        except Exception as error:
            raise GrilleInattendueError("le document n'est pas un PDF lisible") from error

    @abstractmethod
    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        """
        Offers of one document, recognized by its content and not by its URL

        Powers that cannot be read are added to `unread` and `unread_powers`.

        Raises:
            GrilleInattendueError: If the document, its date or one of its price rows is not the expected one
        """

    def _report_missing(
        self, offer: str, offer_type: str, option: str, read: Iterable[int], expected: Iterable[int]
    ) -> None:
        """Nomme les puissances attendues d'une option qui n'ont pas été lues ; `offer` et `offer_type` du catalogue"""
        missing = sorted(set(expected) - set(read))
        if missing:
            self.unread.append(f"{offer}, option {option} : {', '.join(f'{power} kVA' for power in missing)}")
            self.unread_powers.update((offer, offer_type, power) for power in missing)

    async def _read_documents(self) -> list[ReadDocument | str]:
        """
        Download and read the documents, a few at a time, in the order of `scraper_urls`

        The reason why a document could not be read takes its place: it never stops the others. Any other failure
        cancels what is still running.
        """
        slots = asyncio.Semaphore(PARALLEL_DOCUMENTS)

        async def read(url: str) -> ReadDocument | str:
            # Le motif et non l'erreur, dont la trace garderait le document en mémoire jusqu'au dernier lu
            async with slots:
                try:
                    content = await safe_download.download(url)
                    read_on, sha256 = paris_day(datetime.now(UTC)), hashlib.sha256(content).hexdigest()
                    # Lecture du PDF dans un autre processus ; `parse_document` reste ici, `unread` y serait perdu
                    return ReadDocument(await run_sync_in_process(self.read_document, content), read_on, sha256)
                except (safe_download.AdresseRefuseeError, safe_download.DocumentIndisponibleError) as error:
                    return admin_reason(f"Document {document_name(url)} non lu ({error})")
                except GrilleInattendueError as error:
                    return f"Document {document_name(url)} refusé : {error}"

        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(read(url)) for url in self.scraper_urls]
        return [task.result() for task in tasks]

    async def fetch_offers(self) -> List[OfferData]:
        """
        Download and read every document of the provider

        A document that is unavailable, unexpected, or that repeats the grid of another gives no offer at all: it is
        named in `unread` and the others are still read.

        Raises:
            AucunDocumentLuError: If no document could be read
        """
        offers: List[OfferData] = []
        grids: set[tuple[str, str]] = set()
        rejected: List[str] = []
        unread: List[str] = []
        unread_powers: set[tuple[str, str, int]] = set()
        # Le tri se fait un document après l'autre, dans l'ordre des adresses, quel que soit le premier lu
        for url, document in zip(self.scraper_urls, await self._read_documents(), strict=True):
            name = document_name(url)
            if isinstance(document, str):
                self.logger.warning(f"{self.provider_name}: {document}")
                rejected.append(document)
                continue
            # Ce que `parse_document` signale ne vaut que si le document est retenu
            self.unread, self.unread_powers = [], set()
            try:
                document_offers = self.parse_document(document.pages)
                if not await self.validate_data(document_offers):
                    raise GrilleInattendueError("les tarifs lus sont incomplets ou incohérents")
            except GrilleInattendueError as error:
                self.logger.warning(f"{self.provider_name}: {name} refused: {error}")
                rejected.append(f"Document {name} refusé : {error}")
                continue
            grid = {(offer.name, offer.offer_type) for offer in document_offers}
            if grid & grids:
                # Le site sert la même grille à deux adresses : celle qui manque passerait pour retirée de la vente
                self.logger.warning(f"{self.provider_name}: {name} repeats a grid already read")
                rejected.append(f"Document {name} non lu (même grille qu'un autre document)")
                continue
            grids |= grid
            for offer in document_offers:
                # Adresse demandée, même redirigée : l'empreinte dit quelle édition a été lue
                offer.offer_url = offer.source_url = url
                offer.source_read_on, offer.source_sha256 = document.read_on, document.sha256
            offers.extend(document_offers)
            unread += self.unread
            unread_powers |= self.unread_powers
        self.unread, self.unread_powers = rejected + unread, unread_powers
        if not offers:
            raise AucunDocumentLuError(" | ".join(rejected))
        return offers

    async def validate_data(self, offers: List[OfferData]) -> bool:
        """
        Validate fetched data before saving to database

        Args:
            offers: List of offers to validate

        Returns:
            bool: True if every offer has its prices, off-peak hours being cheaper than peak hours
        """
        for offer in offers:
            label = f"{offer.name} {offer.offer_type} {offer.power_kva} kVA"
            fields = REQUIRED_PRICES.get(offer.offer_type)
            if not offer.name or fields is None or offer.power_kva not in self.POWERS:
                self.logger.error(f"Invalid offer: {label}")
                return False
            prices = {field: getattr(offer, field) for field in ("subscription_price", *fields)}
            if not all(price and price > 0 for price in prices.values()):
                self.logger.error(f"Missing price: {label}")
                return False
            if not all(KWH_PRICE_RANGE[0] <= prices[field] <= KWH_PRICE_RANGE[1] for field in fields):
                self.logger.error(f"Implausible price per kWh: {label}")
                return False
            # Colonnes inversées dans une nouvelle mise en page
            if any(price > prices[field.replace("hc", "hp")] for field, price in prices.items() if "hc" in field):
                self.logger.error(f"Off-peak price above peak price: {label}")
                return False
            if any(price > prices[field.replace("_weekend", "")] for field, price in prices.items()):
                self.logger.error(f"Weekend price above week price: {label}")
                return False
        return bool(offers)

    async def scrape(self) -> List[OfferData]:
        """
        Main method to scrape and validate offers

        Returns:
            List[OfferData]: List of validated offers, empty on failure (see `failure_reason`)
        """
        self.failure_reason = None
        self.unread = []
        self.unread_powers = set()
        try:
            self.logger.info(f"Starting price scraping for {self.provider_name}")
            offers = await self.fetch_offers()

            if not await self.validate_data(offers):
                self.logger.error(f"Data validation failed for {self.provider_name}")
                self.failure_reason = "les tarifs lus sont incomplets ou incohérents"
                return []

            self.logger.info(f"Successfully scraped and validated {len(offers)} offers")
            return offers

        except Exception as e:
            self.logger.error(f"Error scraping {self.provider_name}: {str(e)}", exc_info=True)
            # Only the scrapers' own messages are written for a human
            own_message = type(e).__module__.startswith(__name__.rpartition(".")[0]) or str(e).startswith("Échec")
            self.failure_reason = admin_reason(str(e)) if own_message else "erreur inattendue pendant la lecture"
            return []
