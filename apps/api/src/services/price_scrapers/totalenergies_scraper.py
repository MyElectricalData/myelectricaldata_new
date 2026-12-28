"""TotalEnergies price scraper - Fetches tariffs from TotalEnergies market offers"""
import re
from typing import List, NamedTuple

from .base import BasePriceScraper, GrilleInattendueError, OfferData
from .grid_rows import DATE, is_price_row, read_cells, read_day, require_headings, unexpected

# Le titre porte la date d'édition de la grille : « Offre Verte Fixe - 18 déc. 2026 », « Offre - Spéciale - 1 déc. 2026 »
TITLE = re.compile(rf"Offre(?: -)?(?: (?P<name>\S.*?))?(?: -)? {DATE}-?")
# Renvois de bas de page : « TTC(1) », « ⁽¹⁾ »
FOOTNOTE = re.compile(r"\s?(?:\(\d\)|⁽[¹²³⁴⁵⁶⁷⁸⁹]⁾)")

HT_TTC = "HT TTC"
SIDE_BY_SIDE = (
    "Option tarifaire Base .*Option tarifaire Heures Pleines / Heures Creuses$",
    "Heures Pleines Heures Creuses$",
)


class Columns(NamedTuple):
    """Nombre de colonnes de chaque option et rang de ses prix TTC, l'abonnement TTC étant toujours le deuxième"""

    base_width: int | None  # None si l'offre n'a pas d'option Base
    base: int
    hc_width: int
    peak: int
    off_peak: int
    headings: tuple[str, ...]  # Ils disent l'ordre des colonnes ; renvois retirés


class Offer(NamedTuple):
    name: str  # Nom au catalogue
    description: str
    columns: Columns
    headings: tuple[str, ...] = ()  # Propres à cette grille
    base_order_unknown: bool = False  # Aucun intitulé ne dit, en Base, laquelle des deux colonnes est l'offre


# Le prix de l'offre seul
OFFER_ONLY = Columns(4, 3, 6, 3, 5, (*SIDE_BY_SIDE, f"^{' '.join([HT_TTC] * 5)}$"))
# Tarif réglementé, puis prix de l'offre : les intitulés « HT TTC » sont les mêmes, chaque grille exige les siens
AFTER_REGULATED = Columns(6, 5, 10, 5, 9, (*SIDE_BY_SIDE, f"^{' '.join([HT_TTC] * 8)}$"))
# Tarif réglementé, écart, puis prix de l'offre ; un tiret là où le tarif réglementé n'existe pas
WITH_DIFFERENCE = Columns(
    7, 6, 12, 6, 11, (*SIDE_BY_SIDE, "^HT TTC HT TTC HT HT TTC HT TTC HT TTC HT HT TTC HT TTC HT HT TTC$")
)
# Heures Pleines, Heures Creuses, puis Heures Super Creuses, que le catalogue ne sait pas représenter
SUPER_OFF_PEAK = Columns(
    None, 0, 8, 3, 5,
    (
        r"^Option tarifaire Heures Pleines \(HP\) / Heures Creuses \(HC\)$",
        "Heures Pleines Heures Creuses Heures Super Creuses$",
        "^HT TTC HT TTC HT TTC$",
    ),
)

INDEXED = "indexée sur le tarif réglementé"


class TotalEnergiesPriceScraper(BasePriceScraper):
    """Scraper for TotalEnergies market offers"""

    _GT = "https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT"
    _FR = (
        "https://www.totalenergies.fr/fileadmin/Digital/Groupe/PDF/Documents_contractuels/Particuliers"
        "/Tarifs_TotalEnergies/fr"
    )
    DEFAULT_URLS = (
        f"{_GT}/grille-tarifaire-offre-essentielle-souscrite-a-partir-du-03-03-2022-particuliers.pdf",
        f"{_GT}/grille-tarifaire-online-particuliers.pdf",
        f"{_FR}/grille-tarifaire-verte-fixe-particuliers.pdf",
        f"{_FR}/grille-tarifaire-standard-fixe-particuliers.pdf",
        f"{_FR}/grille-tarifaire-fixe-2ans-particuliers.pdf",
        f"{_FR}/grille-tarifaire-fixe-3ans-particuliers.pdf",
        f"{_FR}/grille-tarifaire-heures-eco-particuliers.pdf",
        f"{_FR}/grille-tarifaire-speciale-particuliers.pdf",
        f"{_FR}/grille-tarifaire-access-particuliers.pdf",
        f"{_FR}/grille-tarifaire-charge-heures-particuliers.pdf",
    )
    POWERS = range(3, 37)
    OFF_PEAK_POWERS = range(6, 37)

    # Nom écrit dans le titre -> offre au catalogue
    OFFERS = {
        "Essentielle souscrite après le 02/03/22": Offer(
            "Essentielle", "Offre Essentielle indexée TRV", WITH_DIFFERENCE
        ),
        "Online": Offer("Online (ancienne offre)", f"Offre Online {INDEXED}", WITH_DIFFERENCE),
        "Verte Fixe": Offer(
            "Verte Fixe Electricité", "Offre électricité verte à prix fixe pendant 1 an", OFFER_ONLY
        ),
        "Standard Fixe": Offer("Standard Fixe Electricité", "Offre à prix fixe pendant 1 an", OFFER_ONLY),
        "Fixe 2 ans": Offer("Fixe 2 ans Electricité", "Offre à prix fixe pendant 2 ans", OFFER_ONLY),
        "Fixe 3 ans": Offer("Fixe 3 ans Electricité", "Offre à prix fixe pendant 3 ans", OFFER_ONLY),
        "Heures Eco": Offer(
            "Heures Eco Electricité", f"Offre Heures Eco {INDEXED}", AFTER_REGULATED,
            ("Tarifs Réglementés Offre Heures Eco Tarifs Réglementés Offre Heures Eco$",),
            # En Base, les deux intitulés sont sur des lignes différentes : leur ordre ne se lit pas
            base_order_unknown=True,
        ),
        "Spéciale": Offer(
            "Spéciale Electricité", f"Offre Spéciale {INDEXED}", AFTER_REGULATED,
            (
                "^Puissance Tarifs Réglementés Offre Spéciale Puissance$",
                "Tarifs Réglementés Offre Spéciale Tarifs Réglementés Offre Spéciale$",
            ),
        ),
        # Le titre d'Access ne la nomme pas : ses intitulés la reconnaissent
        "": Offer(
            "Access", f"Offre Access {INDEXED}, remise de 10 % sur le kWh HT pendant 3 ans", AFTER_REGULATED,
            (
                "Offre Access Offre Access Offre Access$",
                r"\(prix HT identiques \(prix HT remisés mensuel",
                r"\(prix HT remisés pendant \(prix HT identiques \(prix HT remisés$",
            ),
        ),
        "Charge'Heures": Offer(
            "Charge'Heures", "Offre Charge'Heures, Heures Super Creuses non reprises", SUPER_OFF_PEAK
        ),
    }

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("TotalEnergies", scraper_urls)

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        lines = [FOOTNOTE.sub("", line).strip() for line in (pages[0] if pages else [])]
        titles = [match for line in lines if (match := TITLE.fullmatch(line))]
        if len(titles) != 1:
            raise GrilleInattendueError("titre et date de la grille introuvables")
        offer = self.OFFERS.get(titles[0]["name"] or "")
        if offer is None:
            raise GrilleInattendueError(f"offre TotalEnergies non reconnue : « {titles[0]['name']} »")
        valid_from = read_day(titles[0][2])
        columns = offer.columns
        require_headings(lines, *columns.headings, *offer.headings)

        offers: dict[tuple[str, int], OfferData] = {}
        for line in filter(is_price_row, lines):
            # Les deux options sont côte à côte, à des puissances différentes : le nombre de colonnes les distingue
            for power, values in read_cells(line):
                option = {columns.base_width: "BASE", columns.hc_width: "HC_HP"}.get(len(values))
                if option is None or power not in self.POWERS or (option, power) in offers:
                    raise unexpected(line)
                base = option == "BASE"
                ranks = (columns.base,) if base else (columns.peak, columns.off_peak)
                prices = [values[1], *(values[rank] for rank in ranks)]
                if None in prices:
                    raise unexpected(line)
                if base and offer.base_order_unknown and prices[1] != values[AFTER_REGULATED.base - 2]:
                    raise GrilleInattendueError(
                        f"le prix Base n'est plus celui du tarif réglementé ({power} kVA), et rien ne dit laquelle des"
                        " deux colonnes est celle de l'offre"
                    )
                offers[option, power] = OfferData(
                    name=offer.name,
                    offer_type=option,
                    description=f"{offer.description} - {'Option Base' if base else 'Heures Creuses'} - {power} kVA",
                    subscription_price=prices[0] or 0.0,
                    base_price=prices[1] if base else None,
                    hp_price=None if base else prices[1],
                    hc_price=None if base else prices[2],
                    power_kva=power,
                    valid_from=valid_from,
                )

        for option, label, expected in (("BASE", "Base", self.POWERS), ("HC_HP", "Heures Creuses", self.OFF_PEAK_POWERS)):
            if option == "BASE" and columns.base_width is None:
                continue
            read = [power for read_option, power in offers if read_option == option]
            if not read:
                raise GrilleInattendueError(f"option sans aucune ligne : {label}")
            self._report_missing(offer.name, option, label, read, expected)
        return list(offers.values())
