"""ALPIQ price scraper - Fetches the « Électricité Sérénité » tariffs from the official PDF"""
from typing import List

from .base import STANDARD_POWERS, BasePriceScraper, GrilleInattendueError, OfferData
from .grid_rows import find_day, read_merged_tables, require_headings


class AlpiqScraper(BasePriceScraper):
    """
    Scraper for the ALPIQ indexed offer

    « Électricité Stable » is not read: the robots.txt of the site only allows this document.
    """

    DEFAULT_URLS = ("https://particuliers.alpiq.fr/grille-tarifaire/particuliers/gtr_elec_part.pdf",)
    OFFER_NAME = "Électricité Sérénité"

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("ALPIQ", scraper_urls)

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        lines = pages[0] if pages else []
        # Le « ff » de « Offre » n'est pas lisible dans ce PDF : seul le nom est cherché
        if not any(line.endswith(self.OFFER_NAME) for line in lines[:3]):
            raise GrilleInattendueError(f"ce n'est pas la grille {self.OFFER_NAME}")
        valid_from = find_day(lines, "Valable à compter du")

        require_headings(
            lines,
            "^Option tarifaire Base Option tarifaire Heures Creuses$",
            "Heures pleines Heures creuses$",
            "^réglementés Alpiq réglementés Alpiq$",
            "^HT TTC HT TTC HT TTC HT TTC HT TTC HT TTC HT TTC HT TTC$",
        )

        # Prix HT et TTC du tarif réglementé (barrés), puis d'ALPIQ ; en Heures Creuses, HP puis HC
        base, off_peak = read_merged_tables(lines, base_width=4, hc_width=8)
        base_rows, off_peak_rows = base.rows(range(3, 37)), off_peak.rows(range(6, 37))
        self._report_missing(self.OFFER_NAME, "Base", base_rows, STANDARD_POWERS)
        self._report_missing(self.OFFER_NAME, "Heures Creuses", off_peak_rows, STANDARD_POWERS[1:])

        description = "Offre indexée sur le tarif réglementé"
        return [
            OfferData(
                name=self.OFFER_NAME,
                offer_type="BASE",
                description=f"{description} - Option Base - {power} kVA",
                subscription_price=subscription,
                base_price=prices[3],
                power_kva=power,
                valid_from=valid_from,
            )
            for power, (subscription, prices) in base_rows.items()
            if power in STANDARD_POWERS
        ] + [
            OfferData(
                name=self.OFFER_NAME,
                offer_type="HC_HP",
                description=f"{description} - Option Heures Creuses - {power} kVA",
                subscription_price=subscription,
                hp_price=prices[3],
                hc_price=prices[7],
                power_kva=power,
                valid_from=valid_from,
            )
            for power, (subscription, prices) in off_peak_rows.items()
            if power in STANDARD_POWERS
        ]
