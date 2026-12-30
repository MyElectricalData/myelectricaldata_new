"""Source d'un prix du catalogue : document lu, jour de lecture, empreinte SHA-256 (MED-300).

Les trois décrivent une seule lecture : pas d'empreinte sans date, pas de date sans adresse. La source prouve un prix,
donc elle ne survit jamais à un prix qui change. Le serveur n'ouvre pas le document d'une contribution : sa date et son
empreinte sont déclarées par le contributeur.
"""
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, NamedTuple
from urllib.parse import urlparse

from ..models import EnergyOffer
from ..utils.auth import is_searchable_text
from .offer_grids import paris_day

URL_MAX_LENGTH = 1024


class PriceSource(NamedTuple):
    url: str | None = None
    read_on: date | None = None
    sha256: str | None = None

    @classmethod
    def of(cls, offer: EnergyOffer) -> "PriceSource":
        return cls(offer.source_url, offer.source_read_on, offer.source_sha256)

    def write(self, offer: EnergyOffer) -> None:
        """Remplace la source en bloc, champs inconnus compris : rien n'est gardé d'une autre lecture."""
        offer.source_url, offer.source_read_on, offer.source_sha256 = self


NO_SOURCE = PriceSource()


def safe_offer_url(value: object) -> str | None:
    """URL de grille affichable en lien : http(s) avec un hôte, sinon ValueError ; vide = None."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not is_searchable_text(value):
        raise ValueError("URL de grille illisible")
    url = value.strip()
    if len(url) > URL_MAX_LENGTH:
        raise ValueError(f"URL de grille trop longue : {URL_MAX_LENGTH} caractères au plus")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("URL de grille refusée : http ou https attendu")
    return url


def _read_on(value: object) -> date | None:
    if value is None or value == "":
        return None
    try:
        # Format strict : fromisoformat accepte aussi 20261230 et 2026-W01-1
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        day = date.fromisoformat(value)
    except ValueError:
        raise ValueError("Date de lecture illisible : AAAA-MM-JJ attendu") from None
    if day > paris_day(datetime.now(UTC)):
        raise ValueError("Date de lecture refusée : elle est dans le futur")
    return day


def _sha256(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError("Empreinte SHA-256 illisible : 64 caractères hexadécimaux attendus")
    return value.lower()


def _declared(data: Mapping[str, Any], url: object) -> tuple[date | None, str | None]:
    """Date et empreinte reçues, contrôlées avec l'adresse du document qu'elles décrivent."""
    read_on, sha256 = _read_on(data.get("source_read_on")), _sha256(data.get("source_sha256"))
    if sha256 and not read_on:
        raise ValueError("Une empreinte SHA-256 doit être donnée avec sa date de lecture")
    if read_on and not safe_offer_url(url):
        raise ValueError("Une date de lecture doit être donnée avec l'adresse http(s) du document lu")
    return read_on, sha256


def edited_source(data: Mapping[str, Any], stored: PriceSource) -> PriceSource | None:
    """Source fournie par une édition d'offre ; None si elle n'en donne aucune, ValueError si elle est invalide.

    La source déjà enregistrée, renvoyée telle quelle (formulaire qui réécrit toute l'offre lue), n'est pas une
    nouvelle lecture : elle ne prouve pas un prix changé.
    """
    url = safe_offer_url(data.get("source_url"))
    source = PriceSource(url, *_declared(data, url))
    return source if source not in (NO_SOURCE, stored) else None


def contribution_source_fields(data: Mapping[str, Any], price_sheet_url: object) -> dict[str, Any]:
    """Colonnes de source d'une contribution reçue ; `price_sheet_url` est la fiche retenue, celle du lot comprise.

    Une fiche qui n'est pas une adresse web (« N/A ») reste acceptée tant qu'aucune lecture n'est déclarée.
    """
    # La fiche est enregistrée telle que reçue : au-delà de la colonne, le commit de tout le lot échouerait
    if isinstance(price_sheet_url, str) and len(price_sheet_url) > URL_MAX_LENGTH:
        raise ValueError(f"URL de grille trop longue : {URL_MAX_LENGTH} caractères au plus")
    read_on, sha256 = _declared(data, price_sheet_url)
    return {"source_read_on": read_on, "source_sha256": sha256, "offer_url": safe_offer_url(data.get("offer_url"))}
