"""Alterna price scraper - Fetches tariffs from Alterna market offers"""
import re
from typing import List

from .base import STANDARD_POWERS, BasePriceScraper, GrilleInattendueError, OfferData
from .grid_rows import DECIMAL, find_day, is_price_row, number, require_headings, unexpected

ROW = re.compile(rf"(\d+) ({DECIMAL}) ({DECIMAL}) ({DECIMAL}) ({DECIMAL}) ({DECIMAL})")


class AlternaScraper(BasePriceScraper):
    """
    Scraper for the two fixed-price offers of Alterna

    The URLs are the stable ones of the website, which redirect to the current PDF. Each PDF has a page without taxes,
    then one with taxes: only the second one is read.
    """

    DEFAULT_URLS = (
        "https://www.alterna-energie.fr/tarifs-electricite-francaise",
        "https://www.alterna-energie.fr/tarifs-electricite-locale",
    )
    OFFERS = ("Mon électricité française", "Mon électricité du coin")

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("Alterna", scraper_urls)

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        with_taxes = [page for page in pages if any(line.startswith("Tarifs TTC - applicables") for line in page)]
        if len(with_taxes) != 1:
            raise GrilleInattendueError("page des tarifs TTC, et sa date, introuvable")
        lines = with_taxes[0]
        names = [name for name in self.OFFERS if name in lines[:3]]
        # L'offre indexée porte le même nom que l'offre à prix fixe
        if len(names) != 1 or not any(line.startswith("Offre à prix fixe") for line in lines):
            raise GrilleInattendueError("offre à prix fixe d'Alterna non reconnue")
        name = names[0]
        valid_from = find_day(lines, "Tarifs TTC - applicables au")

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
                    description=f"Offre à prix fixe pendant 1 an - Option Base - {power} kVA",
                    subscription_price=base_subscription,
                    base_price=base,
                    power_kva=power,
                    valid_from=valid_from,
                ),
                OfferData(
                    name=name,
                    offer_type="HC_HP",
                    description=f"Offre à prix fixe pendant 1 an - Option Heures Creuses - {power} kVA",
                    subscription_price=subscription,
                    hp_price=peak,
                    hc_price=off_peak,
                    power_kva=power,
                    valid_from=valid_from,
                ),
            ]
        if not offers:
            raise GrilleInattendueError("aucune ligne de prix")
        self._report_missing(name, "Base et Heures Creuses", powers, STANDARD_POWERS)
        return offers
