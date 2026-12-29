"""Marquage des modifications reçues directement sur le compte."""

from datetime import date

import pytest

from src.config import settings

from .med294_support import HC, PLAGES
from .med295_support import H, MIN_COMPTE, P, compte, donnees, marque, page

pytest_plugins = ("tests.unit.med294_support",)


@pytest.mark.parametrize("champ", [P, H])
@pytest.mark.parametrize("cas", ["implicite", "valide", "perimee", "retrait"])
async def test_marque_du_champ_modifie_sur_la_passerelle(banc, monkeypatch, champ, cas):
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    autre = {H: marque(MIN_COMPTE)} if champ == P else {P: marque(6)}
    initiales = {**autre, champ: marque(6 if champ == P else MIN_COMPTE)}
    await compte(banc, heures={**HC, "manual": initiales})
    valeur = 12 if champ == P else [[1200, 480]]
    plages = PLAGES if champ == P else ["20:00-08:00"]
    corps = {H: {"ranges": plages}}
    if champ == P:
        corps[P] = valeur
    ancienne = 3 if champ == P else [[60, 120]]
    valide = marque(valeur, ancienne)
    perimee = marque(ancienne, ancienne)
    neuve = marque(valeur, jour=date.today().isoformat())
    recue, attendue = {
        "implicite": (None, neuve),
        "valide": (valide, valide),
        "perimee": (perimee, neuve),
        "retrait": (None, None),
    }[cas]
    if cas != "implicite":
        corps[H]["manual"] = {**autre, **({champ: recue} if recue else {})}
    attendues = {**autre, **({champ: attendue} if attendue else {})}
    reponse = donnees(await banc.saisir(corps))
    for vue in (reponse, await page(banc), await page(banc, liste=True)):
        assert vue[H].get("manual") == attendues
        assert vue.get("contract_sources") is None
    assert (await banc.etat())[1]["manual"] == attendues
    banc.verifier_appels()


async def test_puissance_sans_plages_stocke_uniquement_la_marque(banc, monkeypatch):
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    await compte(banc, heures=None)
    donnees(await banc.saisir({P: 12}))
    assert await banc.etat() == (12, {"manual": {P: marque(12, jour=date.today().isoformat())}})


async def test_champs_inchanges_sans_marque_sur_le_serveur(banc, monkeypatch):
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    donnees(await banc.saisir({P: 6, H: PLAGES}))
    assert not (await banc.etat())[1].get("manual")


@pytest.mark.parametrize("illisible", [False, 5, "x", [], [P]], ids=str)
async def test_cle_manual_illisible_vaut_cle_absente(banc, monkeypatch, illisible):
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    await compte(banc, heures={**HC, "manual": {H: marque(MIN_COMPTE)}})
    donnees(await banc.saisir({P: 12, H: {"ranges": PLAGES, "manual": illisible}}))
    puissance, heures = await banc.etat()
    neuve = marque(12, jour=date.today().isoformat())
    assert (puissance, heures["manual"]) == (12, {P: neuve, H: marque(MIN_COMPTE)})
