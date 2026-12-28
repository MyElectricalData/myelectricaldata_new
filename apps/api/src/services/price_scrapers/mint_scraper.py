"""Mint Énergie price scraper - Fetches tariffs from official PDF price sheets"""
import re
from typing import List

from .base import STANDARD_POWERS, BasePriceScraper, GrilleInattendueError, OfferData
from .grid_rows import find_day, read_merged_tables, require_headings


class MintEnergieScraper(BasePriceScraper):
    """Scraper for Mint Énergie market offers from official PDFs"""

    DEFAULT_URLS = (
        "https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs_21912_ONLINE_GREEN.pdf",
        "https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs_23012_CLASSIC_GREEN.pdf",
        "https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs_23224_SMART_GREEN.pdf",
    )

    # Titre du document -> nom et description au catalogue
    OFFERS = {
        "ONLINE & GREEN": ("Online & Green", "Offre indexée sur le tarif réglementé"),
        "CLASSIC & GREEN": ("Classic & Green", "Offre à prix fixe garanti 1 an"),
        "SMART & GREEN": ("Smart & Green", "Offre à prix fixe garanti 2 ans"),
    }

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("Mint Énergie", scraper_urls)

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        lines = pages[0] if pages else []
        titles = [match[1] for line in lines if (match := re.fullmatch(r"Offre ([A-Z]+ & GREEN)", line.strip()))]
        if len(titles) != 1 or titles[0] not in self.OFFERS:
            raise GrilleInattendueError("offre Mint Énergie non reconnue")
        name, description = self.OFFERS[titles[0]]
        valid_from = find_day(lines, r"Grille tarifaire applicable (?:au|du)")

        require_headings(lines, "^Option tarifaire BASE Option tarifaire HP/HC$", "HP HC$", "^€ HTT € TTC € HTT € TTC € HTT € TTC$")

        # Prix du kWh HTT et TTC ; en Heures Creuses, HP puis HC
        base, off_peak = read_merged_tables(lines, base_width=2, hc_width=4)
        base_rows, off_peak_rows = base.rows(STANDARD_POWERS), off_peak.rows(STANDARD_POWERS[1:])
        self._report_missing(name, "BASE", "Base", base_rows, STANDARD_POWERS)
        self._report_missing(name, "HC_HP", "Heures Creuses", off_peak_rows, STANDARD_POWERS[1:])
        return [
            OfferData(
                name=name,
                offer_type="BASE",
                description=f"{description} - Option Base - {power} kVA",
                subscription_price=subscription,
                base_price=prices[1],
                power_kva=power,
                valid_from=valid_from,
            )
            for power, (subscription, prices) in base_rows.items()
        ] + [
            OfferData(
                name=name,
                offer_type="HC_HP",
                description=f"{description} - Option Heures Creuses - {power} kVA",
                subscription_price=subscription,
                hp_price=prices[1],
                hc_price=prices[3],
                power_kva=power,
                valid_from=valid_from,
            )
            for power, (subscription, prices) in off_peak_rows.items()
        ]
