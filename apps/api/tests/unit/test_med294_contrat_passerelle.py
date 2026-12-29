"""Écriture du contrat et conservation des saisies après synchronisation."""

import asyncio
from copy import deepcopy

import httpx
import pytest

from src.adapters import myelectricaldata
from src.config import settings
from src.services.exporters.tariff import parse_offpeak_ranges
from src.services.sync import SyncService

from .med294_support import HC, PLAGES, SAISONS, UTILISATEUR, hors_marques

pytest_plugins = ("tests.unit.med294_support",)

NOUVELLES_PLAGES = ["01:00-07:00"]
SAISIE = {"subscribed_power": 9, "offpeak_hours": {"ranges": NOUVELLES_PLAGES}}


def succes(reponse):
    assert reponse.status_code == 200
    assert reponse.json()["success"] is True


async def test_contrat_confirme_puis_synchronise(banc):
    gw = banc.passerelle
    gw.liste.insert(0, {**gw.pdl, "id": "autre-id", "usage_point_id": "12345678901235"})
    # Les jours changent entre la liste initiale et la confirmation du PATCH.
    gw.panne("GET", httpx.Response(200, json={"success": True, "data": gw.liste}))
    gw.pdl["offpeak_hours"]["full_offpeak_weekdays"] = [2]
    reponse = await banc.saisir(SAISIE)
    succes(reponse)
    attendu = (9, {**HC, "ranges": NOUVELLES_PLAGES, "full_offpeak_weekdays": [2]})
    avant_sync = hors_marques(await banc.etat())
    async with banc.sessions() as db:
        await SyncService(db).sync_pdl_list(UTILISATEUR)
    assert hors_marques(await banc.etat()) == attendu
    assert avant_sync == attendu
    banc.verifier_appels("GET", "PATCH", "GET")
    assert hors_marques(gw.appels[1].corps) == SAISIE


async def test_deux_onglets_reponses_dans_le_desordre(banc, monkeypatch):
    """La réponse tardive d'une première saisie ne remet pas l'ancienne puissance par-dessus la seconde."""
    gw = banc.passerelle
    gw.surveiller = False
    adaptateur = myelectricaldata.myelectricaldata_adapter
    envoyer = adaptateur.update_pdl_contract
    premiere_recue = asyncio.Event()

    async def reponse_tardive(remote_id, contrat, timeout=None):
        reponse = deepcopy(await envoyer(remote_id, contrat, timeout=timeout))
        if contrat["subscribed_power"] == 9:
            premiere_recue.set()
            await asyncio.sleep(0.3)  # assez pour que la seconde aboutisse, si rien ne la retient
        return reponse

    monkeypatch.setattr(adaptateur, "update_pdl_contract", reponse_tardive)
    premiere = asyncio.create_task(banc.saisir({"subscribed_power": 9}))
    await asyncio.wait_for(premiere_recue.wait(), 5)
    succes(await banc.saisir({"subscribed_power": 12}))
    succes(await premiere)
    assert gw.pdl["subscribed_power"] == 12
    assert hors_marques(await banc.etat()) == (12, HC)


async def test_liste_de_plages_de_la_carte(banc):
    """La carte du PDL envoie une simple liste de plages, pas un objet."""
    gw = banc.passerelle
    succes(await banc.saisir({"offpeak_hours": NOUVELLES_PLAGES}))
    banc.verifier_appels("GET", "PATCH")
    attendu = {**HC, "ranges": NOUVELLES_PLAGES}
    assert hors_marques(gw.pdl["offpeak_hours"]) == attendu
    assert hors_marques(await banc.etat()) == (6, attendu)


async def test_saisons_connues_du_client_seul_conservees(banc):
    gw = banc.passerelle
    gw.pdl["offpeak_hours"] = {"ranges": PLAGES}
    succes(await banc.saisir({"offpeak_hours": NOUVELLES_PLAGES}))
    assert gw.pdl["offpeak_hours"]["ranges"] == NOUVELLES_PLAGES
    async with banc.sessions() as db:
        await SyncService(db).sync_pdl_list(UTILISATEUR)
    assert hors_marques(await banc.etat()) == (6, {**HC, "ranges": NOUVELLES_PLAGES})


async def test_plages_connues_du_client_seul_conservees(banc):
    """Sans plage sur la passerelle, cocher un jour ne vide pas celles du client."""
    gw = banc.passerelle
    gw.pdl["offpeak_hours"] = None
    succes(await banc.saisir({"offpeak_hours": {**HC, "full_offpeak_weekdays": [5]}}))
    assert hors_marques(gw.appels[1].corps) == {"offpeak_hours": {"ranges": PLAGES, "full_offpeak_weekdays": [5]}}
    async with banc.sessions() as db:
        await SyncService(db).sync_pdl_list(UTILISATEUR)
    assert hors_marques(await banc.etat()) == (6, {**HC, "full_offpeak_weekdays": [5]})


async def test_puissance_seule_malgre_les_heures_renvoyees(banc):
    reponse = await banc.saisir({"subscribed_power": 12, "offpeak_hours": HC})
    succes(reponse)
    banc.verifier_appels("GET", "PATCH")
    # Les plages accompagnent la marque de la puissance : la passerelle les effacerait sans elles (MED-295)
    envoye = hors_marques(banc.passerelle.appels[1].corps)
    assert envoye == {"subscribed_power": 12, "offpeak_hours": {"ranges": PLAGES}}
    assert hors_marques(await banc.etat()) == (12, HC)


async def test_seuls_les_jours_modifies_partent_avec_les_plages(banc):
    nouvelles_saisons = {"summer": ["14:00-17:00"], "winter": PLAGES}
    gw = banc.passerelle
    gw.pdl["offpeak_hours"]["seasons"] = nouvelles_saisons
    saisie_hc = {**HC, "full_offpeak_weekdays": [1, 2]}
    succes(await banc.saisir({"offpeak_hours": saisie_hc}))
    banc.verifier_appels("GET", "PATCH")
    assert hors_marques(gw.appels[1].corps) == {"offpeak_hours": {"ranges": PLAGES, "full_offpeak_weekdays": [1, 2]}}
    assert hors_marques(await banc.etat()) == (6, {**saisie_hc, "seasons": nouvelles_saisons})


@pytest.mark.parametrize("renvoyer_plages", [False, True], ids=["omises", "identiques"])
@pytest.mark.parametrize("suppression", [
    {"seasons": None}, {"seasons": {}}, {"full_offpeak_weekdays": []},
], ids=["saisons-null", "saisons-vides", "jours-vides"])
async def test_retrait_explicite_preserve_les_plages_distantes(banc, renvoyer_plages, suppression):
    gw = banc.passerelle
    gw.pdl["offpeak_hours"]["ranges"] = NOUVELLES_PLAGES
    saisie_hc = {"ranges": PLAGES, **suppression} if renvoyer_plages else suppression
    succes(await banc.saisir({"subscribed_power": 6, "offpeak_hours": saisie_hc}))
    banc.verifier_appels("GET", "PATCH")
    envoye = hors_marques(gw.appels[1].corps)
    assert set(envoye) == {"offpeak_hours"}
    hc = envoye["offpeak_hours"]
    assert set(hc) == {"ranges", *suppression}
    assert hc["ranges"] == NOUVELLES_PLAGES
    attendu = {**HC, "ranges": NOUVELLES_PLAGES}
    if "seasons" in suppression:
        assert hc["seasons"] in (None, {})
        del attendu["seasons"]
    else:
        assert hc["full_offpeak_weekdays"] == []
        attendu["full_offpeak_weekdays"] = []
    assert hors_marques(gw.pdl["offpeak_hours"]) == attendu
    assert hors_marques(await banc.etat()) == (6, attendu)


@pytest.mark.parametrize("corps", [{}, {"subscribed_power": None, "offpeak_hours": None}])
async def test_saisie_vide(banc, corps):
    """Témoin, une saisie vide conserve le contrat."""
    succes(await banc.saisir(corps))
    banc.verifier_appels()
    assert hors_marques(await banc.etat()) == (6, HC)


async def test_mode_serveur(banc, monkeypatch):
    """Témoin, le serveur enregistre directement le contrat."""
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    succes(await banc.saisir(SAISIE))
    banc.verifier_appels()
    assert hors_marques(await banc.etat()) == (9, {**HC, "ranges": NOUVELLES_PLAGES})


@pytest.mark.parametrize("serveur", [False, True], ids=["client", "serveur"])
async def test_pdl_local_introuvable(banc, monkeypatch, serveur):
    """Témoin, le PDL absent conserve la réponse métier historique."""
    monkeypatch.setattr(settings, "SERVER_MODE", serveur)
    reponse = await banc.saisir(SAISIE, "inconnu")
    assert reponse.status_code == 200
    assert reponse.json()["success"] is False
    assert reponse.json()["error"]["code"] == "PDL_NOT_FOUND"
    banc.verifier_appels()
    assert hors_marques(await banc.etat()) == (6, HC)


@pytest.mark.parametrize("modification", [
    {"subscribed_power": 9}, {"offpeak_hours": {"ranges": NOUVELLES_PLAGES}},
    {"subscribed_power": 9, "offpeak_hours": {"seasons": None}},
    {"offpeak_hours": {"ranges": NOUVELLES_PLAGES, "seasons": None}}, {"offpeak_hours": NOUVELLES_PLAGES},
])
async def test_partage_interdit_de_modifier_le_contrat(banc, modification):
    await banc.partager(HC)
    reponse = await banc.saisir(modification)
    etat = await banc.etat()
    assert reponse.status_code == 403
    assert isinstance(reponse.json()["detail"], str) and reponse.json()["detail"].strip()
    banc.verifier_appels()
    assert etat == (6, HC)


@pytest.mark.parametrize(("stockage", "renvoi"), [
    ({"ranges": PLAGES}, {}), ({"ranges": PLAGES}, {"ranges": PLAGES}),
    ({"default": "22h30-06h30"}, {"default": "22h30-06h30"}),
    ({"default": "22h30-06h30"}, {"ranges": PLAGES}),
    ({"ranges": PLAGES}, {"default": "22h30-06h30"}),
])
async def test_partage_saisit_saisons_et_jours_localement(banc, stockage, renvoi):
    """Les plages renvoyées à l'identique servent de témoins pour les deux formats."""
    await banc.partager(stockage)
    succes(await banc.saisir({"subscribed_power": 6, "offpeak_hours": {
        **renvoi, "seasons": SAISONS, "full_offpeak_weekdays": [1],
    }}))
    banc.verifier_appels()
    puissance, hc = await banc.etat()
    assert puissance == 6 and parse_offpeak_ranges(hc) == [(1350, 390)]
    assert hc["seasons"] == SAISONS
    assert hc["full_offpeak_weekdays"] == [1]
