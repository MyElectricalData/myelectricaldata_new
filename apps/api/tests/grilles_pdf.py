"""Grilles tarifaires réelles, rejouées en PDF fabriqués (MED-283).

Les documents des fournisseurs ne sont pas republiés : `fixtures/grilles_2026/<nom>.json` ne garde que la place de
leurs caractères. Chaque caractère est redessiné ici à sa place, dans un vrai PDF : la lecture passe donc par pdfminer,
avec les mêmes écarts, superpositions et colonnes que l'original.

Format : pages -> rangées [hauteur du milieu, texte, [écart avant le caractère, largeur, ...]], en centièmes de point.

Relever une nouvelle grille (depuis apps/api, 2 = nombre de pages que lit le scraper) :
  uv run python -m tests.grilles_pdf ~/grille.pdf 2
"""

import io
import json
import sys
from functools import cache
from pathlib import Path

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams

from src.services.price_scrapers.pdf_lines import _characters, _height

DOSSIER = Path(__file__).parent / "fixtures" / "grilles_2026"
CATALOGUE = json.loads((DOSSIER / "attendus.json").read_text(encoding="utf-8"))


def relever_positions(contenu, maxpages=0):
    """Pages d'un PDF au format des fixtures ; 0 = toutes"""
    pages = []
    for page in extract_pages(io.BytesIO(contenu), maxpages=maxpages, laparams=LAParams(all_texts=True)):
        rangees = {}
        for char in _characters(page):
            texte = char.get_text()
            assert len(texte) == 1, f"Caractère composé : {texte!r}"
            rangees.setdefault(round(_height(char) * 100), []).append((round(char.x0 * 100), round(char.x1 * 100), texte))
        pages.append([])
        for hauteur, chars in sorted(rangees.items(), reverse=True):
            droite, places = 0, []
            chars.sort(key=lambda char: char[0])
            for gauche, fin, _ in chars:
                places += [gauche - droite, fin - gauche]
                droite = fin
            pages[-1].append([hauteur, "".join(char[2] for char in chars), places])
    return pages


def _objet(numero, contenu, flux=None):
    corps = f"{numero} 0 obj\n{contenu}\n".encode("ascii")
    if flux is not None:
        corps += b"stream\n" + flux + b"\nendstream\n"
    return corps + b"endobj\n"


def fabriquer_pdf(pages):
    """PDF d'une police fictive de corps 1, dont chaque caractère est étiré à sa largeur d'origine"""
    codes = {caractere: code for code, caractere in enumerate(sorted({c for p in pages for r in p for c in r[1]}), 1)}
    assert len(codes) < 256, "Trop de caractères différents pour une police simple"

    table = "\n".join(f"<{code:02x}> <{c.encode('utf-16-be').hex()}>" for c, code in codes.items())
    unicode = f"begincmap\n1 begincodespacerange\n<00> <ff>\nendcodespacerange\n{len(codes)} beginbfchar\n{table}\nendbfchar\nendcmap"
    feuilles = [6 + 2 * i for i in range(len(pages))]
    objets = [
        _objet(1, "<< /Type /Catalog /Pages 2 0 R >>"),
        _objet(2, f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{n} 0 R' for n in feuilles)}] >>"),
        _objet(
            3,
            "<< /Type /Font /Subtype /Type1 /BaseFont /Grille /FirstChar 0 /LastChar 255 /ToUnicode 5 0 R "
            f"/FontDescriptor 4 0 R /Widths [{' '.join(['1000'] * 256)}] >>",
        ),
        _objet(4, "<< /Type /FontDescriptor /FontName /Grille /Flags 32 /Ascent 1000 /Descent 0 /FontBBox [0 0 1000 1000] >>"),
        _objet(5, f"<< /Length {len(unicode)} >>", unicode.encode("ascii")),
    ]
    for numero, page in zip(feuilles, pages, strict=True):
        dessin = ["BT /F 1 Tf"]
        for hauteur, texte, places in page:
            x = 0
            for i, caractere in enumerate(texte):
                ecart, largeur = places[2 * i : 2 * i + 2]
                x += ecart
                dessin.append(f"{largeur} Tz 1 0 0 1 {x / 100} {hauteur / 100 - 0.5} Tm <{codes[caractere]:02x}> Tj")
                x += largeur
        flux = "\n".join([*dessin, "ET"]).encode("ascii")
        objets += [
            _objet(
                numero,
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 2000 2000] /Resources << /Font << /F 3 0 R >> >> "
                f"/Contents {numero + 1} 0 R >>",
            ),
            _objet(numero + 1, f"<< /Length {len(flux)} >>", flux),
        ]

    contenu, adresses = b"%PDF-1.4\n", []
    for objet in objets:
        adresses.append(len(contenu))
        contenu += objet
    index = "".join(f"{adresse:010d} 00000 n \n" for adresse in adresses)
    fin = f"xref\n0 {len(objets) + 1}\n0000000000 65535 f \n{index}trailer\n<< /Size {len(objets) + 1} /Root 1 0 R >>\n"
    return contenu + f"{fin}startxref\n{len(contenu)}\n%%EOF\n".encode("ascii")


@cache
def grille_pdf(nom):
    """PDF fabriqué d'une grille réelle, d'après le nom de fichier de l'original"""
    return fabriquer_pdf(json.loads((DOSSIER / nom).with_suffix(".json").read_text(encoding="utf-8")))


@cache
def _lecture_pdf(fonction, contenu):
    return fonction(contenu)


def pages_pdf(fonction, contenu):
    """Chaque altération reçoit ses propres lignes, même si le PDF a déjà été lu."""
    return [page.copy() for page in _lecture_pdf(fonction, contenu)]


if __name__ == "__main__":
    source = Path(sys.argv[1]).expanduser()
    pages = relever_positions(source.read_bytes(), int(sys.argv[2]) if len(sys.argv) > 2 else 0)
    rangees = [",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in page) for page in pages]
    cible = (DOSSIER / source.name).with_suffix(".json")
    cible.write_text("[\n" + ",\n".join(f"[\n{page}\n]" for page in rangees) + "\n]\n", encoding="utf-8")
    print(cible)
