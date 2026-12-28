"""Le regroupement de pdfminer en blocs de texte est coupé (MED-290) : moitié moins de calcul, mêmes lignes."""

import pytest
from pdfminer.layout import LAParams, LTLayoutContainer

from src.services.price_scrapers import pdf_lines
from tests.grilles_pdf import CATALOGUE, grille_pdf

FICHIERS = sorted({doc["file"] for doc in CATALOGUE["documents"] + CATALOGUE["refused"]})


@pytest.mark.parametrize("fichier", FICHIERS)
def test_memes_lignes_avec_et_sans_regroupement(monkeypatch, fichier):
    """Une montée de pdfminer ne doit pas changer les lignes lues sans que ce test le dise."""
    contenu = grille_pdf(fichier)
    sans = pdf_lines.read_lines(contenu)
    appels = []
    regrouper = LTLayoutContainer.group_textboxes

    def releve(conteneur, laparams, boites):
        appels.append(len(boites))
        return regrouper(conteneur, laparams, boites)

    monkeypatch.setattr(LTLayoutContainer, "group_textboxes", releve)
    assert pdf_lines.read_lines(contenu) == sans
    assert not appels, "regroupement en blocs toujours actif"

    defaut = LAParams().boxes_flow
    assert defaut is not None
    monkeypatch.setattr(pdf_lines, "LAParams", lambda **options: LAParams(**{**options, "boxes_flow": defaut}))
    assert pdf_lines.read_lines(contenu) == sans and any(sans)
    assert appels
