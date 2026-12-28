"""Lecture des lignes d'une grille tarifaire (MED-283)

Règle commune : une ligne qui ressemble à une ligne de prix est lue en entier, ou la grille est refusée. L'ignorer
laisserait passer un prix rangé dans la mauvaise colonne.
"""
import itertools
import re
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime
from typing import NamedTuple

from ..offer_grids import start_of_day
from .base import GrilleInattendueError

DATE = r"(\d{1,2}/\d{1,2}/\d{4}|\d{1,2}(?: ?er)? [^\W\d]+\.? \d{4})(?!\d)"
DECIMAL = r"\d+,\d+"
CELL = rf"(\d+) kVA((?: (?:{DECIMAL}|-))+)"
ROW = re.compile(rf"{CELL}(?: {CELL})?")
# Deux nombres imprimés l'un sur l'autre (« 5393,,8718 » pour 53,88 et 39,71) : prix illisible, puissance connue
OVERPRINTED = re.compile(r"\d+ kVA .*,,")
MONTHS = (
    "janvier", "fevrier", "mars", "avril", "mai", "juin",
    "juillet", "aout", "septembre", "octobre", "novembre", "decembre",
)


class Tier(NamedTuple):
    """Prix d'une cellule fusionnée : son rang parmi les lignes de puissance, x,5 s'il tombe entre deux lignes"""

    position: float
    prices: list[float]


class Cell(NamedTuple):
    """Une puissance et les nombres qui la suivent ; None pour un tiret"""

    power: int
    values: list[float | None]


def number(text: str) -> float:
    return float(text.replace(",", "."))


def is_price_row(line: str) -> bool:
    """« kVA » suivi d'un prix, une puissance suivie d'un prix, ou rien que des nombres dont un prix"""
    if re.search(rf"kVA\s+[\d,]*,|^\s*\d+ {DECIMAL}", line):
        return True
    return bool(re.search(DECIMAL, line)) and all(re.fullmatch(r"[\d,]+|kVA|-", token) for token in line.split())


def unexpected(line: str) -> GrilleInattendueError:
    return GrilleInattendueError(f"ligne de prix inattendue : « {line} »")


def read_day(text: str) -> datetime:
    """Début d'une grille datée « 01/09/2026 », « 1er août 2026 » ou « 18 déc. 2026 »"""
    try:
        if "/" in text:
            day, month, year = map(int, text.split("/"))
        else:
            first, word, last = re.sub(r" ?er\b", "", text, count=1).split()
            plain = unicodedata.normalize("NFKD", word.lower()).encode("ascii", "ignore").decode().rstrip(".")
            # Une abréviation qui convient à deux mois (« jui ») échoue ici
            (month,) = [i for i, name in enumerate(MONTHS, 1) if len(plain) >= 3 and name.startswith(plain)]
            day, year = int(first), int(last)
        return start_of_day(date(year, month, day))
    except ValueError:
        raise GrilleInattendueError(f"date de la grille illisible : « {text} »") from None


def find_day(lines: Sequence[str], introduction: str) -> datetime:
    """Début de la grille, lu après la formule du document (expression régulière)"""
    days = {read_day(match[1]) for line in lines for match in re.finditer(f"{introduction} {DATE}", line, re.IGNORECASE)}
    if len(days) > 1:
        raise GrilleInattendueError("plusieurs dates de grille différentes")
    if not days:
        raise GrilleInattendueError("date de la grille introuvable")
    return days.pop()


def require_headings(lines: Sequence[str], *headings: str) -> None:
    """
    Refuse la grille s'il manque un intitulé de colonne (expressions régulières)

    Un prix est lu d'après son rang dans la ligne : seuls les intitulés disent que l'ordre des colonnes n'a pas changé.
    """
    for heading in headings:
        if not any(re.search(heading, line) for line in lines):
            raise GrilleInattendueError("les intitulés des colonnes ne sont pas ceux attendus")


def read_cells(line: str) -> list[Cell]:
    """Une ou deux puissances d'une ligne « 6 kVA 11,94 15,86 … », Base à gauche et Heures Creuses à droite"""
    match = ROW.fullmatch(line.strip())
    if match is None:
        raise unexpected(line)
    return [
        Cell(int(power), [None if value == "-" else number(value) for value in values.split()])
        for power, values in (match.group(1, 2), match.group(3, 4))
        if power is not None
    ]


def _spread(tiers: list[Tier], count: int) -> list[list[float]]:
    """
    Prix de chaque ligne de puissance, d'après la place de ceux des cellules fusionnées

    Le texte d'une cellule fusionnée est au milieu de ses lignes : un prix entre deux lignes l'est exactement, un prix
    posé sur une ligne à une demi-ligne près. Un seul découpage doit convenir.
    """
    found = []
    if 0 < len(tiers) <= 3:
        for cuts in itertools.combinations(range(1, count), len(tiers) - 1):
            bounds = list(itertools.pairwise((0, *cuts, count)))
            if all(
                abs((start + end - 1) / 2 - tier.position) <= (0 if tier.position % 1 else 0.5)
                for tier, (start, end) in zip(tiers, bounds, strict=True)
            ):
                found.append(bounds)
    if len(found) != 1:
        raise GrilleInattendueError("impossible de rattacher les prix du kWh aux puissances")
    return [tier.prices for tier, (start, end) in zip(tiers, found[0], strict=True) for _ in range(start, end)]


class MergedTable:
    """Un tableau dont le prix du kWh est commun à plusieurs puissances"""

    def __init__(self, width: int):
        self.width = width  # Nombre de prix du kWh d'une cellule
        self.powers: list[int] = []
        self.subscriptions: list[float | None] = []  # Abonnement TTC, None s'il est illisible
        self.tiers: list[Tier] = []

    def add_row(self, power: int, subscription: float | None) -> None:
        self.powers.append(power)
        self.subscriptions.append(subscription)

    def add_cell(self, power: int, subscription: float, prices: list[float]) -> None:
        """Une puissance, et les prix du kWh quand la cellule fusionnée tombe sur sa ligne"""
        self.add_row(power, subscription)
        if prices:
            self.tiers.append(Tier(len(self.powers) - 1, prices))

    def add_prices(self, prices: list[float]) -> None:
        self.tiers.append(Tier(len(self.powers) - 0.5, prices))

    def rows(self, ladder: Sequence[int]) -> dict[int, tuple[float, list[float]]]:
        """
        Abonnement et prix du kWh de chaque puissance lisible

        Toutes les puissances de la grille doivent être là : une ligne manquante décale le milieu des cellules.
        """
        if self.powers != list(ladder):
            raise GrilleInattendueError("la liste des puissances de la grille n'est pas celle attendue")
        prices = _spread(self.tiers, len(self.powers))
        return {
            power: (subscription, row)
            for power, subscription, row in zip(self.powers, self.subscriptions, prices, strict=True)
            if subscription is not None
        }


def read_merged_tables(lines: Sequence[str], base_width: int, hc_width: int) -> tuple[MergedTable, MergedTable]:
    """Tableaux Base et Heures Creuses côte à côte, aux prix du kWh en cellules fusionnées"""
    base, off_peak = MergedTable(base_width), MergedTable(hc_width)
    for line in lines:
        if not is_price_row(line):
            continue
        if OVERPRINTED.match(line.strip()):
            for table, power in zip((base, off_peak), re.findall(r"(\d+) kVA", line), strict=False):
                table.add_row(int(power), None)
        elif "kVA" in line:
            for table, cell in zip((base, off_peak), read_cells(line), strict=False):
                # Abonnement HT et TTC, puis les prix du kWh éventuels
                values = [value for value in cell.values if value is not None]
                if len(values) != len(cell.values) or len(values) not in (2, 2 + table.width):
                    raise unexpected(line)
                table.add_cell(cell.power, values[1], values[2:])
        else:
            if not re.fullmatch(rf"{DECIMAL}(?: {DECIMAL})*", line.strip()):
                raise unexpected(line)
            prices = [number(value) for value in line.split()]
            if len(prices) not in (base_width, hc_width, base_width + hc_width):
                raise unexpected(line)
            if len(prices) != hc_width:
                base.add_prices(prices[:base_width])
            if len(prices) != base_width:
                off_peak.add_prices(prices[-hc_width:])
    return base, off_peak
