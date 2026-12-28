"""EDF price scraper - Fetches tariffs from EDF (Tarif Bleu réglementé and the market offers)"""
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any, List

from .base import STANDARD_POWERS, BasePriceScraper, GrilleInattendueError, OfferData
from .grid_rows import DECIMAL, MergedTable, find_day, is_price_row, number, require_headings, unexpected
from .pdf_lines import read_lines

# Ligne de tarif : une puissance entière suivie d'un abonnement décimal (« 6 15,86 … »)
LIGNE_TARIF = re.compile(r"(?<!\S)\d+\s+\d+[.,]\d")
NOMBRE = re.compile(r"\d+(?:[.,]\d+)?")

# Intitulés des grilles à deux options, Base et Heures Creuses
BASE_AND_OFF_PEAK = (r"^Option Base \(TTC\) Option Heures Creuses \(TTC\)$", r"\bPleines Creuses$")

# Zen Fixe : puissance et abonnement de chaque option, le prix du kWh n'étant que sur l'une des lignes de sa cellule
LIGNE_FUSIONNEE = re.compile(
    rf"(\d+) ({DECIMAL})(?: ({DECIMAL}))?(?: (\d+) ({DECIMAL})(?: ({DECIMAL}) ({DECIMAL}))?)?"
)
PRIX_FUSIONNES = re.compile(rf"{DECIMAL}(?: {DECIMAL}){{0,2}}")

# La référence imprimée de bas en haut dans la marge (x = 29,7) se mêle aux lignes du tableau ; le texte commence à 35,4
MARGE_GAUCHE = 32.0

# Prix du kWh par puissance : abonnement mensuel, puis prix en euros dans l'ordre des colonnes
Rows = dict[int, tuple[float, list[float]]]


class EDFPriceScraper(BasePriceScraper):
    """Scraper for EDF regulated tariffs (Tarif Bleu) and market offers"""

    DOCUMENTS_URL = "https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres"
    TARIFF_BLEU_URL = f"{DOCUMENTS_URL}/Grille_prix_Tarif_Bleu.pdf"
    ZEN_WEEKEND_URL = f"{DOCUMENTS_URL}/grille-prix-zen-week-end.pdf"
    DEFAULT_URLS = (
        TARIFF_BLEU_URL,
        ZEN_WEEKEND_URL,
        f"{DOCUMENTS_URL}/grille-prix-zen-week-end-plus.pdf",
        f"{DOCUMENTS_URL}/grille-prix-vert-electrique.pdf",
        f"{DOCUMENTS_URL}/grille-prix-zen-online.pdf",
        f"{DOCUMENTS_URL}/Grille-prix-zen-fixe.pdf",  # G majuscule : l'autre écriture est en 404
    )

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("EDF", scraper_urls)

    @staticmethod
    def read_document(content: bytes) -> list[list[str]]:
        try:
            return read_lines(content, MARGE_GAUCHE)
        except Exception as error:
            raise GrilleInattendueError("le document n'est pas un PDF lisible") from error

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]:
        lines = [line for page in pages for line in page]
        parsers = {
            "« Tarif Bleu »": self._parse_tarif_bleu,
            "« Zen Week-End »": self._parse_zen_weekend,
            "« Zen Week-End Plus »": self._parse_zen_weekend_plus,
            "« Vert Électrique »": self._parse_vert_electrique,
            "« Zen Online »": self._parse_zen_online,
            "« Zen Fixe »": self._parse_zen_fixe,
        }
        titles = [title for title in parsers if title in lines]
        if len(titles) != 1:
            raise GrilleInattendueError("ce n'est pas la grille d'une offre EDF connue")
        return parsers[titles[0]](lines)

    def _parse_tarif_bleu(self, lines: Sequence[str]) -> List[OfferData]:
        base, off_peak = self._read_side_by_side(
            lines, opening=("Option Base", "Option Heures Creuses"), closing=("Option Tempo",), widths=(3, 4)
        )
        tempo = self._read_table(lines, opening="Option Tempo", closing=("Majoration", "EDF SA"), width=8)
        self._require({"Base": base, "Heures Creuses": off_peak, "Tempo": tempo})
        require_headings(lines, r"\bPleines Creuses$", "^Bleu Bleu Blanc Blanc Rouge Rouge$", "^HC HP HC HP HC HP$")
        valid_from = find_day(lines, "Applicable au")
        name, regulated = "Tarif Bleu", "Tarif réglementé EDF option"
        self._report_missing(name, "BASE", "Base", base, STANDARD_POWERS)
        self._report_missing(name, "HC_HP", "Heures Creuses", off_peak, STANDARD_POWERS)
        self._report_missing(name, "TEMPO", "Tempo", tempo, STANDARD_POWERS[1:])
        return [
            *self._offers(name, "BASE", f"{regulated} base", base, ("base_price",), valid_from),
            *self._offers(name, "HC_HP", f"{regulated} heures creuses", off_peak, ("hp_price", "hc_price"), valid_from),
            *self._offers(
                name,
                "TEMPO",
                f"{regulated} Tempo",
                tempo,
                (
                    "tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp",
                ),
                valid_from,
            ),
        ]

    def _parse_zen_weekend(self, lines: Sequence[str]) -> List[OfferData]:
        weekend, off_peak = self._read_side_by_side(
            lines, opening=("Option Week-End", "Option Heures Creuses"), closing=("Option Flex",), widths=(4, 6)
        )
        flex = self._read_table(lines, opening="Option Flex", closing=("Majoration", "EDF SA"), width=6)
        self._require({"Week-End": weekend, "Heures Creuses + WE": off_peak, "Flex": flex})
        require_headings(
            lines,
            r"\bPleines Creuses Pleines Creuses$",
            r"\bSemaine Semaine Week-End Week-End$",
            r"\bHeures Creuses Heures Pleines Heures Creuses Heures Pleines$",
            "^Jour Éco Jour Éco Jour Sobriété Jour Sobriété$",
        )
        valid_from = find_day(lines, "Applicable à compter du")
        name, flex_name = "Zen Week-End", "Zen Week-End - Option Flex"
        self._report_missing(name, "BASE_WEEKEND", "Week-End", weekend, STANDARD_POWERS)
        self._report_missing(name, "HC_WEEKEND", "Heures Creuses + WE", off_peak, STANDARD_POWERS[1:])
        self._report_missing(flex_name, "SEASONAL", "Flex", flex, STANDARD_POWERS[1:])
        return [
            *self._offers(
                name, "BASE_WEEKEND", "EDF Zen Week-End - Tarif réduit le week-end", weekend,
                ("base_price", "base_price_weekend"), valid_from,
            ),
            *self._offers(
                name, "HC_WEEKEND", "EDF Zen Week-End - Heures Creuses avec tarif week-end", off_peak,
                ("hp_price", "hc_price", "hp_price_weekend", "hc_price_weekend"), valid_from,
            ),
            # Option Flex : jours Éco, Sobriété (une vingtaine, publiés par EDF) et Bonus.
            # Type SEASONAL comme les offres de la base (MED-33) : price_update_service rapproche par
            # nom + type + puissance, un type ZEN_FLEX créerait des doublons des offres existantes.
            # Zen Flex est reconnu par le nom « Option Flex » (tariff.is_zen_flex_offer, utils/zenFlex.ts).
            # Convention de la prod et du prompt IA (MED-33) : Éco dans *_summer, Sobriété dans *_winter
            *self._offers(
                flex_name, "SEASONAL",
                "EDF Zen Week-End - jours Éco, Sobriété (fixés par EDF) et Bonus", flex,
                ("hc_price_summer", "hp_price_summer", "hc_price_winter", "hp_price_winter"), valid_from,
            ),
        ]

    def _parse_zen_weekend_plus(self, lines: Sequence[str]) -> List[OfferData]:
        weekend, off_peak = self._read_side_by_side(
            lines,
            opening=("Option WE + jour choisi", "Option Heures Creuses + WE + jour choisi"),
            closing=("Majoration", "EDF SA"),
            widths=(5, 8),
        )
        self._require({"WE + jour choisi": weekend, "Heures Creuses + WE + jour choisi": off_peak})
        require_headings(
            lines,
            r"^Semaine « jour\* » .*\bPleines Creuses Pleines Creuses$",
            r"^Semaine Semaine « jour\* » « jour\* »$",
        )
        valid_from = find_day(lines, "Applicable à compter du")
        # Le catalogue n'a qu'un prix réduit : le jour choisi doit être au prix du week-end
        for rows, reduced in ((weekend, 1), (off_peak, 2)):
            for power, (subscription, prices) in rows.items():
                if prices[-reduced:] != prices[-2 * reduced : -reduced]:
                    raise GrilleInattendueError(f"le jour choisi n'est plus au prix du week-end ({power} kVA)")
                rows[power] = subscription, prices[:-reduced]
        name, description = "Zen Week-End Plus", "EDF Zen Week-End Plus - Tarif réduit le week-end et un jour choisi"
        self._report_missing(name, "BASE_WEEKEND", "WE + jour choisi", weekend, STANDARD_POWERS[1:])
        self._report_missing(name, "HC_WEEKEND", "Heures Creuses + WE + jour choisi", off_peak, STANDARD_POWERS[1:])
        return [
            *self._offers(
                name, "BASE_WEEKEND", description, weekend, ("base_price", "base_price_weekend"), valid_from
            ),
            *self._offers(
                name, "HC_WEEKEND", f"{description}, Heures Creuses", off_peak,
                ("hp_price", "hc_price", "hp_price_weekend", "hc_price_weekend"), valid_from,
            ),
        ]

    def _parse_vert_electrique(self, lines: Sequence[str]) -> List[OfferData]:
        return self._parse_base_and_off_peak(lines, "Vert électrique")

    def _parse_zen_online(self, lines: Sequence[str]) -> List[OfferData]:
        return self._parse_base_and_off_peak(lines, "Zen Online")

    def _parse_base_and_off_peak(self, lines: Sequence[str], name: str) -> List[OfferData]:
        require_headings(lines, *BASE_AND_OFF_PEAK)
        base, off_peak = self._read_side_by_side(
            lines, opening=("Option Base", "Option Heures Creuses"), closing=("Majoration", "EDF SA"), widths=(3, 4)
        )
        return self._base_and_off_peak_offers(lines, name, base, off_peak)

    def _parse_zen_fixe(self, lines: Sequence[str]) -> List[OfferData]:
        """
        Zen Fixe 2 ans : le prix du kWh est écrit une seule fois, au milieu des puissances qu'il couvre

        EDF vend sous le même nom une offre à prix fixe 3 ans, à d'autres prix : sa grille annonce sa durée sous le
        titre, celle des 2 ans n'en annonce aucune.
        """
        if any(re.search(r"(?i)prix fixe.* pendant", line) for line in lines):
            raise GrilleInattendueError("grille d'une autre offre Zen Fixe, qui annonce la durée de son prix fixe")
        require_headings(lines, *BASE_AND_OFF_PEAK)
        base, off_peak = MergedTable(1), MergedTable(2)
        in_table = False
        for line in lines:
            if "Option Base" in line:
                in_table = True
            elif in_table and "Majoration" in line:
                break
            elif in_table and is_price_row(row := line.removesuffix(" Pleines Creuses")):
                self._add_merged_row(base, off_peak, row)
        return self._base_and_off_peak_offers(
            lines, "Zen Fixe", self._in_euros(base, STANDARD_POWERS), self._in_euros(off_peak, STANDARD_POWERS[1:])
        )

    @staticmethod
    def _add_merged_row(base: MergedTable, off_peak: MergedTable, line: str) -> None:
        """Ligne de puissances « 18 31,14 20,65 18 31,14 », ou prix entre deux lignes « 20,82 », « 22,31 16,50 »"""
        if PRIX_FUSIONNES.fullmatch(line):
            prices = [number(value) for value in line.split()]
            if len(prices) != 2:
                base.add_prices(prices[:1])
            if len(prices) != 1:
                off_peak.add_prices(prices[-2:])
            return
        match = LIGNE_FUSIONNEE.fullmatch(line)
        if match is None:
            raise unexpected(line)
        power, subscription, price, off_peak_power, off_peak_subscription, peak, off_peak_price = match.groups()
        base.add_cell(int(power), number(subscription), [number(price)] if price else [])
        if off_peak_power:
            prices = [number(peak), number(off_peak_price)] if peak else []
            off_peak.add_cell(int(off_peak_power), number(off_peak_subscription), prices)

    @staticmethod
    def _in_euros(table: MergedTable, ladder: Sequence[int]) -> Rows:
        return {
            power: (subscription, [round(cents / 100, 6) for cents in prices])
            for power, (subscription, prices) in table.rows(ladder).items()
        }

    def _base_and_off_peak_offers(self, lines: Sequence[str], name: str, base: Rows, off_peak: Rows) -> List[OfferData]:
        self._require({"Base": base, "Heures Creuses": off_peak})
        valid_from = find_day(lines, "Applicable (?:au|à compter du)")
        self._report_missing(name, "BASE", "Base", base, STANDARD_POWERS)
        self._report_missing(name, "HC_HP", "Heures Creuses", off_peak, STANDARD_POWERS[1:])
        return [
            *self._offers(name, "BASE", f"EDF {name} - Option Base", base, ("base_price",), valid_from),
            *self._offers(
                name, "HC_HP", f"EDF {name} - Option Heures Creuses", off_peak, ("hp_price", "hc_price"), valid_from
            ),
        ]

    @staticmethod
    def _offers(
        name: str, offer_type: str, description: str, rows: Rows, fields: tuple[str, ...], valid_from: datetime
    ) -> List[OfferData]:
        offers = []
        for power, (subscription, values) in rows.items():
            prices: dict[str, Any] = dict(zip(fields, values, strict=True))
            offers.append(
                OfferData(
                    name=name,
                    offer_type=offer_type,
                    description=f"{description} - {power} kVA",
                    subscription_price=subscription,
                    power_kva=power,
                    valid_from=valid_from,
                    **prices,
                )
            )
        return offers

    @staticmethod
    def _require(options: dict[str, Rows]) -> None:
        missing = [option for option, rows in options.items() if not rows]
        if missing:
            raise GrilleInattendueError(f"Option sans aucune ligne dans la grille : {', '.join(missing)}")

    @staticmethod
    def _read_row(line: str) -> list[float] | None:
        """
        Nombres d'une ligne de tarif, mots collés par l'extraction ignorés ; None si ce n'en est pas une

        Une ligne faite uniquement de nombres en est toujours une, même réduite à sa puissance (« 36 »).
        """
        tokens = line.split()
        numbers = [number(token) for token in tokens if NOMBRE.fullmatch(token)]
        only_numbers = bool(numbers) and len(numbers) == len(tokens)
        return numbers if only_numbers or LIGNE_TARIF.search(line) else None

    @staticmethod
    def _add_row(rows: Rows, values: list[float], line: str) -> None:
        """
        Add one table row (power, monthly subscription, then prices in cents) to rows

        Une puissance inconnue ou déjà lue est refusée : une ligne HC/HP amputée d'un prix a autant
        de valeurs qu'une ligne Base et écraserait le vrai prix Base.
        """
        power, subscription, *cents = values
        if power not in STANDARD_POWERS or power in rows:
            raise GrilleInattendueError(f"Puissance inconnue ou en double dans la grille : « {line} »")
        rows[int(power)] = subscription, [round(value / 100, 6) for value in cents]

    def _section(
        self, lines: Sequence[str], opening: tuple[str, ...], closing: tuple[str, ...]
    ) -> List[tuple[str, list[float]]]:
        """Lignes de tarif entre un intitulé d'option et la suite du document"""
        found = []
        in_section = False
        for line in lines:
            if any(title in line for title in opening):
                in_section = True
            elif in_section and any(title in line for title in closing):
                break
            elif in_section and (values := self._read_row(line)) is not None:
                found.append((line, values))
        return found

    def _read_side_by_side(
        self, lines: Sequence[str], opening: tuple[str, ...], closing: tuple[str, ...], widths: tuple[int, int]
    ) -> tuple[Rows, Rows]:
        """
        Deux tableaux côte à côte, qui n'ont pas forcément les mêmes puissances

        Le nombre de valeurs d'une ligne dit ce qu'elle porte, ici pour le Tarif Bleu (3 et 4 colonnes) :
          3 = Base                "36 53,88 19,85"
          4 = Heures Creuses      "36 53,88 21,42 15,89"
          7 = Base puis HC        "9 19,88 19,85 6 15,86 21,42 15,89"
        Un seul des deux intitulés suffit à ouvrir la lecture : l'autre peut changer de libellé.
        """
        left: Rows = {}
        right: Rows = {}
        left_width, right_width = widths
        for line, values in self._section(lines, opening, closing):
            if len(values) not in (left_width, right_width, left_width + right_width):
                raise GrilleInattendueError(f"Ligne inattendue dans la grille : « {line} »")
            if len(values) != right_width:
                self._add_row(left, values[:left_width], line)
            if len(values) != left_width:
                self._add_row(right, values[-right_width:], line)
        return left, right

    def _read_table(self, lines: Sequence[str], opening: str, closing: tuple[str, ...], width: int) -> Rows:
        rows: Rows = {}
        for line, values in self._section(lines, (opening,), closing):
            if len(values) != width:
                raise GrilleInattendueError(f"Ligne {opening} inattendue dans la grille : « {line} »")
            self._add_row(rows, values, line)
        return rows
