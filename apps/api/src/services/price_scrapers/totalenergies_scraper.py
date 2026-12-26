"""TotalEnergies price scraper - Fetches tariffs from TotalEnergies market offers"""
import re
from typing import List, NamedTuple

from .base import STANDARD_POWERS, BasePriceScraper, GrilleInattendueError, OfferData
from .grid_rows import DATE, is_price_row, read_cells, read_day, require_headings, unexpected

# Le titre porte la date d'édition de la grille : « Offre Verte Fixe - 18 déc. 2026 »
TITLE = re.compile(rf"Offre (Essentielle|Verte Fixe)\b.* - {DATE}")


class Layout(NamedTuple):
    """Nombre de colonnes d'une option et rang de ses prix TTC, l'abonnement TTC étant toujours le deuxième"""

    description: str
    base_width: int
    base: int
    hc_width: int
    peak: int
    off_peak: int
    taxes: str  # Ligne « HT TTC » du tableau, sans ses renvois « (1) »


class TotalEnergiesPriceScraper(BasePriceScraper):
    """Scraper for TotalEnergies market offers"""

    DEFAULT_URLS = (
        "https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT/grille-tarifaire-offre-essentielle-souscrite-a-partir-du-03-03-2022-particuliers.pdf",
        "https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT/grille-tarifaire-verte-fixe-particuliers.pdf",
    )

    LAYOUTS = {
        # Tarif réglementé, écart, puis prix de l'offre ; un tiret là où le tarif réglementé n'existe pas
        "Essentielle": Layout(
            "Offre Essentielle indexée TRV", base_width=7, base=6, hc_width=12, peak=6, off_peak=11,
            taxes="HT TTC HT TTC HT HT TTC" + " HT TTC" + " HT TTC HT HT TTC" * 2,
        ),
        "Verte Fixe": Layout(
            "Offre électricité verte à prix fixe pendant 1 an", base_width=4, base=3, hc_width=6, peak=3, off_peak=5,
            taxes=" ".join(["HT TTC"] * 5),
        ),
    }

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("TotalEnergies", scraper_urls)

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        lines = pages[0] if pages else []
        titles = [match for line in lines if (match := TITLE.fullmatch(line.strip()))]
        if len(titles) != 1:
            raise GrilleInattendueError("titre et date de la grille introuvables")
        name = titles[0][1]
        valid_from = read_day(titles[0][2])
        layout = self.LAYOUTS[name]
        require_headings(
            [line.replace("(1)", "") for line in lines],
            "Option tarifaire Base .*Option tarifaire Heures Pleines / Heures Creuses$",
            "Heures Pleines Heures Creuses$",
            f"^{layout.taxes}$",
        )

        offers: dict[tuple[str, int], OfferData] = {}
        for line in filter(is_price_row, lines):
            # Les deux options sont côte à côte, à des puissances différentes : le nombre de colonnes les distingue
            for power, values in read_cells(line):
                option = {layout.base_width: "BASE", layout.hc_width: "HC_HP"}.get(len(values))
                if option is None or not 3 <= power <= 36 or (option, power) in offers:
                    raise unexpected(line)
                base = option == "BASE"
                prices = [values[1], *(values[i] for i in ((layout.base,) if base else (layout.peak, layout.off_peak)))]
                if None in prices:
                    raise unexpected(line)
                offers[option, power] = OfferData(
                    name=name,
                    offer_type=option,
                    description=f"{layout.description} - {'Option Base' if base else 'Heures Creuses'} - {power} kVA",
                    subscription_price=prices[0] or 0.0,
                    base_price=prices[1] if base else None,
                    hp_price=None if base else prices[1],
                    hc_price=None if base else prices[2],
                    power_kva=power,
                    valid_from=valid_from,
                )

        for option, label, expected in (
            ("BASE", "Base", STANDARD_POWERS),
            ("HC_HP", "Heures Creuses", STANDARD_POWERS[1:]),
        ):
            read = [power for read_option, power in offers if read_option == option]
            if not read:
                raise GrilleInattendueError(f"option sans aucune ligne : {label}")
            self._report_missing(name, label, read, expected)
        return [offer for (_, power), offer in offers.items() if power in STANDARD_POWERS]
