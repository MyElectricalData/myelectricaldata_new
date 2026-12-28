"""Alterna price scraper - Fetches tariffs from Alterna market offers"""
import re
from typing import List

from .base import STANDARD_POWERS, BasePriceScraper, GrilleInattendueError, OfferData
from .grid_rows import DECIMAL, find_day, is_price_row, number, require_headings, unexpected

ROW = re.compile(rf"(\d+) ({DECIMAL}) ({DECIMAL}) ({DECIMAL}) ({DECIMAL}) ({DECIMAL})")


class AlternaScraper(BasePriceScraper):
    """
    Scraper for the two fixed-price offers and the indexed offer of Alterna

    The URLs are the stable ones of the website, which redirect to the current PDF. Each PDF has a page without taxes,
    then one with taxes: only the second one is read.
    """

    DEFAULT_URLS = (
        "https://www.alterna-energie.fr/tarifs-electricite-francaise",
        "https://www.alterna-energie.fr/tarifs-electricite-locale",
        "https://www.alterna-energie.fr/tarifs-electricite-francaise-indexe",
    )

    # Titre et nature du document -> nom et description au catalogue. Les offres fixe et indexée ont le même titre, et
    # parfois les mêmes prix : seule la ligne qui donne leur nature les distingue.
    FIXED, INDEXED = "Offre à prix fixe", "Offre indexée"
    OFFERS = {
        ("Mon électricité française", FIXED): (
            "Mon électricité française fixe 1 an", "Offre à prix fixe pendant 1 an",
        ),
        ("Mon électricité française", INDEXED): (
            "Mon électricité française indexée", "Offre indexée sur le tarif réglementé",
        ),
        ("Mon électricité du coin", FIXED): ("Mon électricité du coin", "Offre à prix fixe pendant 1 an"),
    }

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("Alterna", scraper_urls)

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        with_taxes = [page for page in pages if any(line.startswith("Tarifs TTC - applicables") for line in page)]
        if len(with_taxes) != 1:
            raise GrilleInattendueError("page des tarifs TTC, et sa date, introuvable")
        lines = with_taxes[0]
        titles = {title for title, _ in self.OFFERS if title in lines[:3]}
        kinds = {kind for kind in (self.FIXED, self.INDEXED) if any(line.startswith(kind) for line in lines)}
        offer = self.OFFERS.get((*titles, *kinds)) if len(titles) == len(kinds) == 1 else None
        if offer is None:
            raise GrilleInattendueError("offre d'Alterna non reconnue, ou ni fixe ni indexée")
        name, description = offer
        # La date peut être seule sur la ligne suivante
        introduction = "Tarifs TTC - applicables au"
        valid_from = find_day(
            [f"{line} {following}" if line == introduction else line for line, following in zip(lines, [*lines[1:], ""])],
            introduction,
        )

        require_headings(
            lines,
            "^Option Base Option Heures Creuses$",
            "Abonnement Prix de l'énergie Abonnement Prix de l'énergie",
            r"\(en €/mois\) \(en €/kWh\) \(en €/mois\) H\. Pleines H\. Creuses$",
        )

        offers = []
        powers: list[int] = []
        for line in lines:
            if not is_price_row(line):
                continue
            match = ROW.fullmatch(line.strip())
            if match is None or int(match[1]) not in STANDARD_POWERS or int(match[1]) in powers:
                raise unexpected(line)
            power = int(match[1])
            powers.append(power)
            base_subscription, base, subscription, peak, off_peak = map(number, match.groups()[1:])
            offers += [
                OfferData(
                    name=name,
                    offer_type="BASE",
                    description=f"{description} - Option Base - {power} kVA",
                    subscription_price=base_subscription,
                    base_price=base,
                    power_kva=power,
                    valid_from=valid_from,
                ),
                OfferData(
                    name=name,
                    offer_type="HC_HP",
                    description=f"{description} - Option Heures Creuses - {power} kVA",
                    subscription_price=subscription,
                    hp_price=peak,
                    hc_price=off_peak,
                    power_kva=power,
                    valid_from=valid_from,
                ),
            ]
        if not offers:
            raise GrilleInattendueError("aucune ligne de prix")
        self._report_missing(name, "BASE", "Base", powers, STANDARD_POWERS)
        self._report_missing(name, "HC_HP", "Heures Creuses", powers, STANDARD_POWERS)
        return offers
