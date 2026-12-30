"""Banc HTTP isolé pour les régressions MED-307."""

import re
from dataclasses import dataclass
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config import settings
from src.models import Base, OfferContribution, Role, User
from src.models.database import get_db
from src.routers import enedis, energy_offers
from src.services.auth_cache import auth_cache
from src.services.cache import cache_service

from .test_med240_auth_cache_partage import FauxValkey

PROFILS = ("moderator", "visitor", "admin", "inconnu", "orphelin", "sans_role", "is_admin")
PRIVILEGIES = {"moderator", "admin", "is_admin"}
GRILLE = "https://example.test/grille.pdf"
OFFRE = {"offer_name": "Offre proposée", "offer_type": "BASE", "power_kva": 6}


def autorisation(compte):
    return {"Authorization": f"Bearer {compte.client_secret}"}


@dataclass
class Banc:
    sessions: async_sessionmaker
    client: httpx.AsyncClient
    requetes: list[str]

    async def compte(self, profil, *, partage=False, nom=None, administrateur=False):
        """Crée le compte dans une session fermée avant la requête."""
        nom = nom or profil
        user = User(email=f"{nom}@example.test", hashed_password="hachage", client_id=nom,
                    client_secret=f"secret-{nom}", is_admin=administrateur or profil == "is_admin",
                    admin_data_sharing=partage, email_verified=True)
        async with self.sessions() as db:
            if profil == "orphelin":
                user.role_id = "role-absent"
            elif profil != "sans_role":
                # is_admin porte un rôle sans droit : une lecture de rôle superflue devient visible
                nom_role = "visitor" if profil == "is_admin" else profil
                user.role = Role(name=nom_role, display_name=nom_role)
            db.add(user)
            await db.commit()
            if profil == "orphelin":
                assert user.role_id and await db.get(Role, user.role_id) is None
        return user

    async def rejetee(self, compte):
        async with self.sessions() as db:
            offre = OfferContribution(contributor_user_id=compte.id, contribution_type="NEW_OFFER",
                                      status="rejected", offer_name="Avant", offer_type="BASE",
                                      power_kva=3, price_sheet_url="https://example.test/avant.pdf")
            db.add(offre)
            await db.commit()
            return offre.id

    async def contributions(self):
        """Relit toutes les colonnes pour détecter aussi une écriture partielle."""
        async with self.sessions() as db:
            return [dict(ligne) for ligne in (await db.execute(select(OfferContribution.__table__))).mappings()]

    def verifier_lectures_roles(self, maximum):
        lectures = [sql for sql in self.requetes if re.search(r'\broles\b', sql, re.I)]
        assert len(lectures) <= maximum, lectures


@pytest.fixture
async def banc(monkeypatch):
    monkeypatch.setattr(cache_service, "redis_client", FauxValkey())
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "")
    for cible in (energy_offers, energy_offers.slack_service):
        for nom in ("send_contribution_notification", "send_batch_contribution_notification"):
            monkeypatch.setattr(cible, nom, AsyncMock())

    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(moteur, expire_on_commit=False)
    requetes = []

    async def session_de_requete():
        async with sessions() as db:
            yield db

    app = FastAPI(debug=True)
    app.include_router(energy_offers.router)
    app.include_router(enedis.router)
    app.dependency_overrides[get_db] = session_de_requete
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    auth_cache.clear()
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)

        @event.listens_for(moteur.sync_engine, "before_cursor_execute")
        def relever_sql(conn, cursor, statement, parameters, context, executemany):
            requetes.append(statement)

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield Banc(sessions, client, requetes)
    finally:
        auth_cache.clear()
        await moteur.dispose()


async def verifier_contribution(banc, profil, operation, fiche, *, automatique=False, autrui=False):
    """Exerce une écriture et compare sa réponse à la contribution effectivement stockée."""
    compte = await banc.compte(profil)
    headers = autorisation(compte)
    chemin = "/energy/contribute"
    methode = "POST"
    corps = {**OFFRE, **fiche}
    if operation == "lot":
        chemin += "/batch"
        corps = {"contributions": [OFFRE], **fiche}
        if automatique:
            corps["auto_approve"] = True
    elif operation == "modifier":
        proprietaire = await banc.compte("sans_role", nom="autre") if autrui else compte
        identifiant = await banc.rejetee(proprietaire)
        chemin = f"/energy/contributions/{identifiant}"
        methode = "PUT"

    avant = await banc.contributions()
    banc.requetes.clear()
    reponse = await banc.client.request(methode, chemin, headers=headers, json=corps)
    attendu = 403 if autrui else (200 if methode == "PUT" else 201)
    assert reponse.status_code == attendu, reponse.text
    banc.verifier_lectures_roles(0 if profil in ("sans_role", "is_admin") else 1)
    apres = await banc.contributions()
    if autrui:
        assert apres == avant
        return

    resultat = reponse.json()
    lien = fiche.get("price_sheet_url") or ""
    if profil not in PRIVILEGIES and (automatique or not lien):
        assert resultat["success"] is False
        assert resultat["error"]["code"] == ("FORBIDDEN" if automatique else "MISSING_FIELD")
        assert apres == avant
        return

    assert resultat["success"] is True, resultat
    ligne, = apres
    if operation == "lot":
        assert resultat["data"]["created"] == 1
        assert resultat["data"]["contribution_ids"] == [ligne["id"]]
    else:
        assert resultat["data"]["id"] == ligne["id"]
    if operation == "modifier":
        assert ligne["id"] == avant[0]["id"]
    assert ligne["contributor_user_id"] == compte.id
    if not automatique:
        assert ligne["status"] == "pending"
    assert ligne["offer_name"] == OFFRE["offer_name"]
    assert ligne["price_sheet_url"] == lien
