"""Écriture locale confirmée par la passerelle en mémoire."""

from datetime import date

import httpx
import pytest

from .med294_support import HC, PLAGES
from .med295_support import (
    ENEDIS,
    H,
    MIN_COMPTE,
    MIN_ENEDIS,
    P,
    compte,
    contrat,
    donnees,
    marque,
)

pytest_plugins = ("tests.unit.med294_support",)


async def test_saisie_transmet_et_stocke_les_deux_marques(banc):
    await contrat(banc)
    jour = date.today().isoformat()
    plages = ["20:00-08:00"]
    donnees(await banc.saisir({P: 12, H: plages}))
    banc.verifier_appels("GET", "PATCH")
    marques = {P: marque(12, 9, jour), H: marque([[1200, 480]], MIN_ENEDIS, jour)}
    envoi = banc.passerelle.appels[-1].corps
    assert envoi.get(P) == 12
    assert envoi[H].get("manual") == marques
    assert envoi[H]["ranges"] == plages
    attendu = {**HC, "ranges": plages, "manual": marques}
    assert banc.passerelle.pdl[H] == attendu
    assert await banc.etat() == (12, attendu)


@pytest.mark.parametrize("champ", [P, H])
async def test_revenir_a_enedis_retire_seulement_la_marque_du_champ(banc, champ):
    marques = {P: marque(6, 9), H: marque(MIN_COMPTE, MIN_ENEDIS)}
    await compte(banc, heures={**HC, "manual": marques})
    await contrat(banc)
    donnees(await banc.saisir({champ: 9 if champ == P else ENEDIS}))
    attendu = {cle: valeur for cle, valeur in marques.items() if cle != champ}
    envoi = banc.passerelle.appels[-1].corps
    assert envoi.get(H, {}).get("manual") == attendu
    assert envoi[H]["ranges"] == (PLAGES if champ == P else ENEDIS)
    assert (await banc.etat())[1]["manual"] == attendu


@pytest.mark.parametrize("extra", [{"seasons": None}, {"full_offpeak_weekdays": [0]}])
@pytest.mark.parametrize("marques", [{}, {P: marque(6), H: marque(MIN_COMPTE)}], ids=["sans-marque", "avec-marques"])
async def test_modifier_le_calendrier_transmet_les_marques_et_les_plages(banc, extra, marques):
    await compte(banc, heures={**HC, **({"manual": marques} if marques else {})})
    donnees(await banc.saisir({H: {"ranges": PLAGES, **extra}}))
    envoi = banc.passerelle.appels[-1].corps[H]
    assert envoi.get("manual") == marques
    assert envoi["ranges"] == PLAGES
    assert (await banc.etat())[1].get("manual", {}) == marques


async def test_renvoi_identique_sans_keep_ne_touche_pas_au_contrat(banc):
    plages = ["20:00-08:00", "12:00-13:00"]
    await compte(banc, heures={"ranges": plages})
    await contrat(banc)
    donnees(await banc.saisir({P: 6, H: plages[::-1]}))
    banc.verifier_appels()
    assert await banc.etat() == (6, {"ranges": plages})


@pytest.mark.parametrize("champ", [P, H])
async def test_garder_une_valeur_partagee_est_interdit(banc, champ):
    await banc.partager(HC)
    reponse = await banc.saisir({"keep": [champ]})
    banc.verifier_appels()
    assert reponse.status_code == 403


@pytest.mark.parametrize("applique", [False, True], ids=["marque-absente", "marque-retrouvee"])
async def test_reponse_perdue_la_valeur_seule_ne_confirme_pas_keep(banc, applique):
    await contrat(banc)
    banc.passerelle.panne("PATCH", httpx.ReadTimeout("Délai fictif"), apres=applique)
    reponse = await banc.saisir({"keep": [P]})
    banc.verifier_appels("GET", "PATCH", "GET")
    assert reponse.status_code == (200 if applique else 504)
    marque_locale = (await banc.etat())[1].get("manual", {}).get(P)
    assert marque_locale == (marque(6, 9, date.today().isoformat()) if applique else None)


@pytest.mark.parametrize("champ", [P, H])
async def test_garder_un_seul_champ_envoie_sa_reference_et_les_plages(banc, champ):
    await contrat(banc)
    donnees(await banc.saisir({"keep": [champ]}))
    banc.verifier_appels("GET", "PATCH")
    valeur, reference = (6, 9) if champ == P else (MIN_COMPTE, MIN_ENEDIS)
    marques = {champ: marque(valeur, reference, date.today().isoformat())}
    heures = banc.passerelle.appels[-1].corps.get(H, {})
    assert heures.get("manual") == marques
    assert heures["ranges"] == PLAGES
    assert banc.passerelle.pdl[H] == {**HC, "manual": marques}
    assert await banc.etat() == (6, {**HC, "manual": marques})


async def test_garder_un_champ_inconnu_est_refuse(banc):
    reponse = await banc.saisir({"keep": ["seasons"]})
    banc.verifier_appels()
    assert 400 <= reponse.status_code < 500


async def test_premiere_saisie_sans_contrat_ni_plages(banc):
    await compte(banc, heures=None)
    donnees(await banc.saisir({P: 12}))
    assert await banc.etat() == (12, {"manual": {P: marque(12, jour=date.today().isoformat())}})


async def test_plages_enedis_dans_un_autre_ordre_effacent_la_derniere_marque(banc):
    plages = [*ENEDIS, "12:00-14:00"]
    await compte(banc, heures={**HC, "manual": {H: marque(MIN_COMPTE)}})
    await contrat(banc, plages=plages)
    donnees(await banc.saisir({H: plages[::-1]}))
    envoi = banc.passerelle.appels[-1].corps[H]
    assert envoi.get("manual") == {}
    assert set(envoi["ranges"]) == set(plages)
    heures = (await banc.etat())[1]
    assert set(heures["ranges"]) == set(plages)
    assert not heures.get("manual")


async def test_saisons_d_un_pdl_partage_la_marque_du_titulaire_reste(banc):
    marques = {P: marque(6), H: marque(MIN_COMPTE)}
    await banc.partager({**HC, "manual": marques})
    donnees(await banc.saisir({H: {"ranges": PLAGES, "seasons": None}}))
    banc.verifier_appels()
    heures = (await banc.etat())[1]
    assert "seasons" not in heures
    assert heures["manual"] == marques
