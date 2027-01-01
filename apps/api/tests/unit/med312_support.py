"""Banc HTTP pour les courses entre décisions de modération."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI, Request
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.config import settings
from src.models import Base, EnergyOffer, EnergyProvider, OfferContribution, Permission, Role, User
from src.models.database import get_db
from src.routers import energy_offers
from src.services.auth_cache import auth_cache
from src.services.cache import cache_service

from .test_med240_auth_cache_partage import FauxValkey

JANVIER = datetime(2026, 1, 1, tzinfo=UTC)
FEVRIER = datetime(2026, 2, 1, tzinfo=UTC)
FIN_JANVIER = datetime(2026, 1, 31, 22, 59, 59, tzinfo=UTC)
VARIANTES = [{"power_kva": kva, "subscription_price": kva + 10} for kva in (6, 9)]
FICHE = "https://example.test/tarifs.pdf"


class Pause:
    def __init__(self):
        self.entree = asyncio.Event()
        self.feu_vert = asyncio.Event()

    async def premier_appel(self):
        if not self.entree.is_set():
            self.entree.set()
            async with asyncio.timeout(10):
                await self.feu_vert.wait()


def contribution_touchee(session):
    return any(isinstance(obj, OfferContribution) for obj in (*session.dirty, *session.deleted))


class SessionRequete(AsyncSession):
    async def commit(self):
        pause = self.info.get("pause")
        if pause and (self.info.get("contribution_ecrite") or contribution_touchee(self)):
            await pause.premier_appel()
        await super().commit()


class Banc:
    def __init__(self, client, moteur, temoin):
        self.client = client
        self.moteur = moteur
        self.temoin = temoin
        self.sessions = async_sessionmaker(temoin, expire_on_commit=False)
        self.pause_commit = None
        self.sql = []

    async def proposer(self, identifiant="a", nom=None, debut=FEVRIER):
        async with self.sessions.begin() as db:
            db.add(OfferContribution(id=identifiant, contributor_user_id=self.auteur.id, contribution_type="NEW_OFFER",
                                     existing_provider_id=self.fournisseur.id, offer_name=nom or identifiant, offer_type="BASE",
                                     valid_from=debut, power_variants=VARIANTES, price_sheet_url=FICHE, status="pending"))
        return identifiant

    async def ancienne_grille(self):
        async with self.sessions.begin() as db:
            db.add(EnergyOffer(id="ancienne", provider_id=self.fournisseur.id, name="a", offer_type="BASE",
                               power_kva=6, subscription_price=5, valid_from=JANVIER))

    async def verifier(self, decisions, grilles):
        """Compare les lignes entières attendues dans la projection, doublons compris."""
        async with self.sessions() as db:
            lignes = await db.execute(select(OfferContribution.id, OfferContribution.offer_name, OfferContribution.status, OfferContribution.reviewed_by))
            assert sorted(map(tuple, lignes)) == sorted(decisions)
            lignes = await db.execute(select(EnergyOffer.name, EnergyOffer.power_kva, EnergyOffer.valid_from, EnergyOffer.valid_to))
            assert sorted(map(tuple, lignes), key=repr) == sorted(grilles, key=repr)

    async def appeler(self, operation, *ids, compte=None, precharger=False):
        compte = self.auteur if operation in ("PUT", "DELETE") else compte or self.admin
        headers = {"Authorization": f"Bearer {compte.client_secret}"}
        chemin = "/energy/contributions/"
        corps = None
        if precharger:
            headers["X-Precharger"] = ids[0]
        if operation.startswith("bulk-"):
            chemin += operation
            corps = {"contribution_ids": ids, "reason": "Tarif incorrect"}
        else:
            chemin += ids[0]
            if operation == "PUT":
                corps = dict(offer_name="Modifiée", offer_type="BASE", existing_provider_id=self.fournisseur.id,
                             power_variants=VARIANTES, price_sheet_url=FICHE, valid_from=FEVRIER.isoformat())
            elif operation != "DELETE":
                chemin += "/" + operation
                corps = {"reason": "Tarif incorrect"}
        methode = operation if operation in ("PUT", "DELETE") else "POST"
        async with asyncio.timeout(10):
            return await self.client.request(methode, chemin, headers=headers, json=corps)

    async def attendre_verrou(self, *taches):
        """Sonde les sessions HTTP depuis une transaction fraîche à chaque lecture."""
        sql = text("SELECT count(*) FROM pg_stat_activity WHERE application_name = 'med312-http' AND wait_event_type = 'Lock'")
        async with asyncio.timeout(10), self.temoin.connect() as conn:
            while not any(t.done() for t in taches):
                if await conn.scalar(sql) >= len(taches):
                    return
                await conn.rollback()

    def suspendre(self, monkeypatch, operation):
        pause = Pause()
        if operation in ("approve", "bulk-approve"):
            appliquer = energy_offers.apply_contribution_changes

            async def suspendue(*args, **kwargs):
                await pause.premier_appel()
                return await appliquer(*args, **kwargs)

            monkeypatch.setattr(energy_offers, "apply_contribution_changes", suspendue)
        else:
            self.pause_commit = pause
        return pause

    @asynccontextmanager
    async def verrou(self, identifiant):
        async with self.temoin.begin() as conn:
            await conn.execute(select(OfferContribution.id).where(OfferContribution.id == identifiant).with_for_update())
            yield


@asynccontextmanager
async def taches():
    """Annule et rejoint aussi les requêtes en cours si une assertion échoue."""
    actives = []

    def lancer(coroutine):
        tache = asyncio.create_task(coroutine)
        actives.append(tache)
        return tache

    async with asyncio.timeout(10):
        try:
            yield lancer
        finally:
            for tache in actives:
                tache.cancel()
            await asyncio.gather(*actives, return_exceptions=True)


@asynccontextmanager
async def ouvrir_banc(url, monkeypatch):
    postgres = url.startswith("postgresql")
    options = dict(pool_size=2, max_overflow=0, pool_timeout=3,
                   connect_args={"timeout": 10, "command_timeout": 10, "server_settings": {"application_name": "med312-http"}}) if postgres else {}
    moteur = create_async_engine(url, **options)
    temoin = create_async_engine(url, connect_args={"timeout": 10, "command_timeout": 10}) if postgres else moteur
    sessions = async_sessionmaker(moteur, class_=SessionRequete, expire_on_commit=False)
    monkeypatch.setattr(settings, "SERVER_MODE", postgres)
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    courriel_admin = "admin@example.test" if postgres else "local@localhost"
    monkeypatch.setattr(settings, "ADMIN_EMAILS", courriel_admin)
    monkeypatch.setattr(cache_service, "redis_client", FauxValkey())
    # La liste des offres ouvre sa propre session (MED-74)
    monkeypatch.setattr(energy_offers, "async_session_maker", sessions)
    for nom in ("send_contribution_notification", "send_batch_contribution_notification", "send_rejection_notification",
                "send_batch_approval_notification", "send_batch_rejection_notification", "send_info_request_notification"):
        monkeypatch.setattr(energy_offers, nom, AsyncMock())
    for nom in ("send_contribution_notification", "send_batch_contribution_notification"):
        monkeypatch.setattr(energy_offers.slack_service, nom, AsyncMock())

    async def session_de_requete(request: Request):
        async with sessions() as db:
            if identifiant := request.headers.get("X-Precharger"):
                # L'identity map garde des références faibles, la session doit retenir cet objet.
                objet = await db.get(OfferContribution, identifiant)
                assert objet.status == "pending"
                db.info["precharge"] = objet
            db.info["pause"] = banc.pause_commit

            # Un point de sauvegarde vide les objets modifiés avant le commit (lots, MED-314)
            @event.listens_for(db.sync_session, "before_flush")
            def relever_ecriture(session, *_):
                if contribution_touchee(session):
                    session.info["contribution_ecrite"] = True

            yield db

    app = FastAPI()
    app.include_router(energy_offers.router)
    app.dependency_overrides[get_db] = session_de_requete
    auth_cache.clear()
    try:
        async with temoin.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"User-Agent": "Mozilla/5.0"}) as client:
            banc = Banc(client, moteur, temoin)
            permission = Permission(name="moderation", resource="contributions", display_name="Modération")

            def compte(nom, email, permissions):
                role = Role(name=nom, display_name=nom, permissions=permissions)
                return User(role=role, email=email, hashed_password="hachage", client_id=nom, client_secret=f"secret-{nom}",
                            is_admin=nom == "admin", email_verified=True)

            banc.admin = compte("admin", courriel_admin, [])
            banc.moderateur = compte("moderator", "moderateur@example.test", [permission])
            auteur = compte("visitor", "auteur@example.test", [])
            banc.auteur = auteur if postgres else banc.admin
            banc.fournisseur = EnergyProvider(name="Fournisseur")
            async with banc.sessions.begin() as db:
                db.add_all([banc.admin, banc.moderateur, auteur, banc.fournisseur])

            @event.listens_for(moteur.sync_engine, "before_cursor_execute")
            def relever_sql(conn, cursor, statement, parameters, context, executemany):
                banc.sql.append(statement)

            yield banc
    finally:
        auth_cache.clear()
        await moteur.dispose()
        if postgres:
            await temoin.dispose()
