"""Partage avec un administrateur depuis le client (MED-251).

`accounts/toggle-admin-sharing` de la passerelle INVERSE l'état : « activer » ne doit donc envoyer
la bascule que si l'état lu juste avant diffère de celui voulu (sinon on désactive un partage
que l'utilisateur voulait garder, ou l'inverse).
"""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from src.adapters.myelectricaldata import AdminSharingUnreadableError, MyElectricalDataAdapter
from src.middleware import get_current_user
from src.routers import accounts_client


def adapter_avec(*reponses):
    """Adaptateur sans réseau : `_make_request` rend les réponses dans l'ordre."""
    adapter = MyElectricalDataAdapter.__new__(MyElectricalDataAdapter)
    adapter._make_request = AsyncMock(side_effect=list(reponses))
    return adapter


def me(partage: bool):
    return {"success": True, "data": {"id": "1", "email": "moi@example.test", "admin_data_sharing": partage}}


def bascule(partage: bool):
    return {"success": True, "data": {"admin_data_sharing": partage, "admin_data_sharing_enabled_at": None}}


class TestAdapterLecture:
    async def test_etat_lu_sur_accounts_me(self):
        adapter = adapter_avec(me(True))
        assert await adapter.get_admin_sharing() is True
        adapter._make_request.assert_awaited_once()
        assert adapter._make_request.await_args.args[:2] == ("GET", "/accounts/me")

    async def test_etat_desactive(self):
        assert await adapter_avec(me(False)).get_admin_sharing() is False

    @pytest.mark.parametrize(
        "reponse",
        [
            {"success": False, "error": {"code": "MAINTENANCE"}},
            {"success": True, "data": {}},  # champ absent : jamais lu comme « désactivé »
            {"success": True, "data": {"admin_data_sharing": "oui"}},
            {"success": True, "data": None},
            {},
        ],
    )
    async def test_reponse_illisible_leve_au_lieu_de_dire_desactive(self, reponse):
        with pytest.raises(AdminSharingUnreadableError):
            await adapter_avec(reponse).get_admin_sharing()


class TestAdapterEcriture:
    async def test_active_quand_desactive_envoie_une_bascule(self):
        adapter = adapter_avec(me(False), bascule(True))

        assert await adapter.set_admin_sharing(True) is True

        appels = [c.args[:2] for c in adapter._make_request.await_args_list]
        assert appels == [("GET", "/accounts/me"), ("POST", "/accounts/toggle-admin-sharing")]

    async def test_active_quand_deja_actif_n_envoie_rien(self):
        adapter = adapter_avec(me(True))

        assert await adapter.set_admin_sharing(True) is True

        assert adapter._make_request.await_count == 1  # la lecture seule, jamais de POST

    async def test_desactive_quand_actif_envoie_une_bascule(self):
        adapter = adapter_avec(me(True), bascule(False))
        assert await adapter.set_admin_sharing(False) is False
        assert adapter._make_request.await_args.args[:2] == ("POST", "/accounts/toggle-admin-sharing")

    async def test_desactive_quand_deja_desactive_n_envoie_rien(self):
        adapter = adapter_avec(me(False))
        assert await adapter.set_admin_sharing(False) is False
        assert adapter._make_request.await_count == 1

    async def test_rend_l_etat_reel_si_la_passerelle_a_bascule_autrement(self):
        # course : un autre appareil a changé l'état entre la lecture et la bascule
        adapter = adapter_avec(me(False), bascule(False))
        assert await adapter.set_admin_sharing(True) is False

    async def test_lecture_illisible_n_envoie_aucune_bascule(self):
        adapter = adapter_avec({"success": True, "data": {}})
        with pytest.raises(AdminSharingUnreadableError):
            await adapter.set_admin_sharing(True)
        assert adapter._make_request.await_count == 1

    async def test_bascule_illisible_leve(self):
        adapter = adapter_avec(me(False), {"success": False, "error": {"code": "X"}})
        with pytest.raises(AdminSharingUnreadableError):
            await adapter.set_admin_sharing(True)


# --- Routes /accounts/admin-sharing -----------------------------------------------------------


@pytest.fixture
async def client(monkeypatch) -> AsyncIterator[tuple[httpx.AsyncClient, SimpleNamespace]]:
    passerelle = SimpleNamespace(
        get_admin_sharing=AsyncMock(return_value=False),
        set_admin_sharing=AsyncMock(return_value=True),
    )
    monkeypatch.setattr(accounts_client, "get_med_adapter", lambda: passerelle)
    app = FastAPI()
    app.include_router(accounts_client.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="local", email="local@example.test")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        yield http, passerelle


async def test_lecture_de_l_etat(client):
    http, passerelle = client
    passerelle.get_admin_sharing.return_value = True

    reponse = await http.get("/accounts/admin-sharing")

    assert reponse.status_code == 200
    assert reponse.json()["data"] == {"enabled": True}
    passerelle.set_admin_sharing.assert_not_awaited()


@pytest.mark.parametrize("voulu", [True, False])
async def test_ecriture_de_l_etat_voulu(client, voulu):
    http, passerelle = client
    passerelle.set_admin_sharing.return_value = voulu

    reponse = await http.put("/accounts/admin-sharing", json={"enabled": voulu})

    assert reponse.status_code == 200
    assert reponse.json()["data"] == {"enabled": voulu}
    passerelle.set_admin_sharing.assert_awaited_once_with(voulu)


async def test_ecriture_rend_l_etat_reel_de_la_passerelle(client):
    http, passerelle = client
    passerelle.set_admin_sharing.return_value = False  # course côté passerelle

    reponse = await http.put("/accounts/admin-sharing", json={"enabled": True})

    assert reponse.json()["data"] == {"enabled": False}


@pytest.mark.parametrize("corps", [{}, {"enabled": "peut-etre"}, {"enabled": None}])
async def test_corps_invalide_refuse_sans_toucher_la_passerelle(client, corps):
    http, passerelle = client

    reponse = await http.put("/accounts/admin-sharing", json=corps)

    assert reponse.status_code == 422
    passerelle.set_admin_sharing.assert_not_awaited()


async def test_passerelle_illisible_donne_502_pas_un_faux_etat(client):
    http, passerelle = client
    passerelle.get_admin_sharing.side_effect = AdminSharingUnreadableError("Réponse inattendue de /accounts/me")
    passerelle.set_admin_sharing.side_effect = AdminSharingUnreadableError("Réponse inattendue")

    assert (await http.get("/accounts/admin-sharing")).status_code == 502
    assert (await http.put("/accounts/admin-sharing", json={"enabled": True})).status_code == 502


async def test_passerelle_injoignable_donne_502(client):
    http, passerelle = client
    passerelle.get_admin_sharing.side_effect = httpx.ConnectError("connexion refusée")

    assert (await http.get("/accounts/admin-sharing")).status_code == 502
