"""Route HTTP locale et passerelle en mémoire pour MED-294."""

import json
import shutil
from copy import deepcopy
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.adapters import myelectricaldata
from src.config import settings
from src.models import PDL, User
from src.models.base import Base
from src.routers import pdl as route
from src.services.enedis_contract import merge_offpeak_hours

PRM = "12345678901234"
LOCAL = "id-local"
DISTANT = "id-passerelle"
UTILISATEUR = "utilisateur-local"
LISTE = "/api/pdl"
CONTRAT = f"{LISTE}/{DISTANT}/contract"
PLAGES = ["22:30-06:30"]
SAISONS = {"summer": ["12:00-14:00"], "winter": PLAGES}
HC = {"ranges": PLAGES, "seasons": SAISONS, "full_offpeak_weekdays": [6]}


def hors_marques(contrat):
    """Même contrat sans les marques de saisie (clé « manual »), couvertes par les tests MED-295."""
    if isinstance(contrat, tuple):
        return tuple(hors_marques(champ) for champ in contrat)
    if not isinstance(contrat, dict):
        return contrat
    return {cle: hors_marques(valeur) for cle, valeur in contrat.items() if cle != "manual"}


@dataclass
class Appel:
    methode: str
    chemin: str
    corps: dict | None
    timeout: dict


class Passerelle:
    def __init__(self):
        self.pdl = {"id": DISTANT, "usage_point_id": PRM, "subscribed_power": 6, "offpeak_hours": deepcopy(HC)}
        self.liste = [self.pdl]
        self.appels = []
        self.pannes = {}
        self.observer = None
        self.surveiller = True  # à couper quand deux saisies se croisent : l'état local bouge alors légitimement

    def panne(self, methode, resultat, *, numero=1, apres=False):
        self.pannes[methode, numero] = (resultat, apres)

    async def recevoir(self, requete):
        methode, chemin = requete.method, requete.url.path
        corps = json.loads(requete.content) if requete.content else None
        self.appels.append(Appel(methode, chemin, corps, requete.extensions["timeout"]))
        if (methode, chemin) not in {("GET", LISTE), ("PATCH", CONTRAT)}:
            pytest.fail(f"Appel imprévu : {methode} {chemin}")
        if self.observer and self.surveiller:
            await self.observer()
        numero = sum(appel.methode == methode for appel in self.appels)
        panne, apres = self.pannes.get((methode, numero), (None, False))
        if methode == "PATCH" and (panne is None or apres):
            if "subscribed_power" in corps:
                self.pdl["subscribed_power"] = corps["subscribed_power"]
            if "offpeak_hours" in corps:
                # La passerelle 2.68.3 efface les plages omises.
                hc = {"ranges": [], **corps["offpeak_hours"]}
                self.pdl["offpeak_hours"] = merge_offpeak_hours(self.pdl["offpeak_hours"], hc)
        if isinstance(panne, httpx.RequestError):
            panne.request = requete
            raise panne
        if panne is not None:
            return panne
        return httpx.Response(200, json={"success": True, "data": self.liste if methode == "GET" else self.pdl})


@dataclass
class Banc:
    client: httpx.AsyncClient
    sessions: async_sessionmaker
    passerelle: Passerelle

    async def etat(self):
        async with self.sessions() as db:
            pdl = await db.get(PDL, LOCAL)
            return pdl.subscribed_power, pdl.offpeak_hours

    async def saisir(self, corps, identifiant=LOCAL):
        debut = len(self.passerelle.appels)
        reponse = await self.client.patch(f"/pdl/{identifiant}/contract", json=corps)
        for appel in self.passerelle.appels[debut:]:
            delai = appel.timeout.get("read")
            assert delai is not None and delai <= 15, f"Délai de lecture de {delai} s sur {appel.chemin}"
        return reponse

    def verifier_appels(self, *methodes):
        vus = [appel.methode for appel in self.passerelle.appels]
        assert vus == list(methodes), f"Appels sortants {vus}, attendus {list(methodes)}"

    async def partager(self, plages):
        async with self.sessions() as db:
            pdl = await db.get(PDL, LOCAL)
            pdl.shared_owner_id = "proprietaire"
            pdl.shared_owner_email = "proprietaire@example.invalid"
            pdl.offpeak_hours = plages
            await db.commit()


@pytest.fixture(scope="module")
def base_vide(tmp_path_factory):
    """Schéma créé une fois par module, puis copié : le recréer à chaque test coûte des secondes."""
    fichier = tmp_path_factory.mktemp("med294") / "vide.sqlite"
    engine = create_engine(f"sqlite:///{fichier}")
    Base.metadata.create_all(engine)
    engine.dispose()
    return fichier


@pytest.fixture
async def banc(monkeypatch, tmp_path, base_vide):
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    gw = Passerelle()
    adaptateur = myelectricaldata.MyElectricalDataAdapter()
    adaptateur.base_url = "https://passerelle.invalid/api"
    adaptateur.client_id = "client-fictif"
    adaptateur.client_secret = "secret-fictif"
    delai = (await adaptateur.get_client()).timeout
    await adaptateur.close()
    adaptateur._client = httpx.AsyncClient(transport=httpx.MockTransport(gw.recevoir), timeout=delai)
    monkeypatch.setattr(myelectricaldata, "myelectricaldata_adapter", adaptateur)
    # Le conftest du répertoire réinitialise le quota et le cache de SyncService.
    engine = create_async_engine(f"sqlite+aiosqlite:///{shutil.copy(base_vide, tmp_path)}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            user = User(id=UTILISATEUR, email="client@example.invalid", hashed_password="x", client_id="cid", client_secret="x")
            db.add(user)
            db.add(PDL(id=LOCAL, usage_point_id=PRM, user_id=UTILISATEUR, subscribed_power=6, offpeak_hours=deepcopy(HC)))
            await db.commit()

        app = FastAPI()

        async def session_route():
            async with sessions() as session:
                avant = await environnement.etat()

                async def observer():
                    assert not session.in_transaction(), "Transaction ouverte pendant un appel sortant"
                    assert await environnement.etat() == avant, "Contrat écrit avant confirmation"

                gw.observer = observer
                try:
                    yield session
                finally:
                    gw.observer = None

        app.include_router(route.router)
        app.dependency_overrides[route.get_db] = session_route
        app.dependency_overrides[route.require_not_demo] = lambda: user
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://client.invalid") as client:
            environnement = Banc(client, sessions, gw)
            yield environnement
    finally:
        await adaptateur.close()
        await engine.dispose()
