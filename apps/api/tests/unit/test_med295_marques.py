"""Lecture des marques de saisie : valeurs reçues d'un client, donc jamais supposées bien formées."""

import httpx
import pytest

from src.services.effective_contract import comparables, contract_sources, effective_values, read_marks, save_on_account
from src.services.exporters.tariff import parse_offpeak_ranges

from .med295_support import ENEDIS, H, P, contrat, export, marque

pytest_plugins = ("tests.unit.med294_support",)

PLAGES = {"ranges": ["20:00-08:00"]}
MINUTES = [[1200, 480]]


@pytest.mark.parametrize(
    "marques",
    [
        "texte",
        [],
        {P: 6, H: MINUTES},
        {P: marque(True), H: marque("20:00-08:00")},
        {P: marque("6"), H: marque([[1200]])},
        {P: marque(6, jour="hier"), H: marque([["1200", "480"]])},
        {P: {"value": 6}, H: {"value": MINUTES, "at": None}},
        {H: marque([[1200, 9999]])},
    ],
)
def test_marque_illisible_ignoree_sans_erreur(marques):
    heures = {**PLAGES, "manual": marques}
    assert read_marks(heures, comparables(6, heures)) == {}
    assert effective_values(6, heures, 9, {"ranges": ENEDIS}) == (9, [(1434, 534)])


def test_la_passerelle_ne_garde_pas_une_marque_illisible():
    """Valeur inchangée : la marque reçue est écartée, et rien ne devient une saisie."""
    heures = {**PLAGES, "manual": {H: marque("20:00-08:00"), "inconnu": marque(1)}}
    assert save_on_account(6, PLAGES, None, heures) == (6, PLAGES)


def test_reference_illisible_n_annule_pas_la_saisie():
    heures = {**PLAGES, "manual": {H: marque(MINUTES, "23:54-08:54"), P: marque(6, "neuf")}}
    assert read_marks(heures, comparables(6, heures)) == {H: marque(MINUTES), P: marque(6)}


def test_minuit_s_ecrit_de_deux_facons():
    """22:00-24:00 chez Enedis et 22:00-00:00 à l'écran sont la même plage, pas une saisie différente."""
    sources = contract_sources(6, {"ranges": ["22:00-00:00"]}, 6, {"ranges": ["22:00-24:00"]})
    assert sources[H]["differs"] is False
    assert comparables(None, ["00:00-24:00"])[H] == [[0, 1440]]


def test_la_marque_n_est_jamais_une_plage():
    assert parse_offpeak_ranges({"manual": {H: {"at": "2026-01-03", "value": ["20:00-08:00"]}}}) == []


async def test_passerelle_qui_perd_la_marque_n_est_pas_un_succes(banc):
    """La valeur serait juste, mais les exports suivraient Enedis alors que l'écran annonce une saisie."""
    await contrat(banc)
    reponse_sans_marque = {"success": True, "data": {**banc.passerelle.pdl, P: 12}}
    banc.passerelle.panne("PATCH", httpx.Response(200, json=reponse_sans_marque))
    avant = await banc.etat()
    assert (await banc.saisir({P: 12})).status_code == 502
    assert await banc.etat() == avant
    assert await export(banc) == (9, {(1434, 534)})
