"""Lecture d'un PDF ligne par ligne, d'après la position des caractères (MED-283)

Le texte brut de pdfminer suit l'ordre d'écriture du document et mélange les colonnes d'un tableau : un prix peut
changer de ligne ou de puissance. Ici, une ligne réunit les caractères de même hauteur, lus de gauche à droite.
"""
import io
import logging
import re
from collections.abc import Iterator

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTChar, LTContainer

# Un avertissement par couleur illisible, sans effet sur le texte : des dizaines par document
logging.getLogger("pdfminer").setLevel(logging.ERROR)

SAME_LINE = 2.5  # Écart de hauteur maximal, en points, entre deux caractères d'une même ligne
WORD_GAP = 1.5  # Écart horizontal, en points, au-delà duquel deux caractères sont séparés par une espace


def _characters(item: object) -> Iterator[LTChar]:
    if isinstance(item, LTChar):
        yield item
    elif isinstance(item, LTContainer):
        for child in item:
            yield from _characters(child)


def _height(char: LTChar) -> float:
    return (char.y0 + char.y1) / 2


def _join(chars: list[LTChar]) -> str:
    text, right = "", None
    for char in sorted(chars, key=lambda char: char.x0):
        if right is not None and char.x0 - right > WORD_GAP:
            text += " "
        text += char.get_text()
        right = char.x1
    return re.sub(r"\s+", " ", text).strip()


def read_lines(content: bytes, left_margin: float = 0) -> list[list[str]]:
    """Lignes non vides de chaque page, de haut en bas, sans les caractères qui commencent avant `left_margin` (points)"""
    pages = []
    # Sans `boxes_flow`, pdfminer ne regroupe pas le texte en blocs : la moitié du calcul, pour un ordre refait ici
    for page in extract_pages(io.BytesIO(content), laparams=LAParams(all_texts=True, boxes_flow=None)):
        rows: list[tuple[float, list[LTChar]]] = []
        chars_read = (char for char in _characters(page) if char.x0 >= left_margin)
        for char in sorted(chars_read, key=_height, reverse=True):
            if rows and rows[-1][0] - _height(char) < SAME_LINE:
                rows[-1][1].append(char)
            else:
                rows.append((_height(char), [char]))
        pages.append([line for _, chars in rows if (line := _join(chars))])
    return pages
