"""Banc HTTP de MED-282 avec un catalogue isolé et des lectures locales déterministes."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config import settings
from src.middleware.auth import get_current_user
from src.models import PDL, EnergyOffer, EnergyProvider, User
from src.models.base import Base
from src.models.database import get_db
from src.routers import admin
from src.services.price_scrapers.base import OfferData
from src.services.price_update_service import PriceUpdateService

PARIS = ZoneInfo("Europe/Paris")
FEVRIER = datetime(2026, 1, 31, 23, tzinfo=UTC)
DECEMBRE = datetime(2026, 12, 1, tzinfo=UTC)
URLS = ["https://example.org/tarif.pdf"]


def lue(**champs):
    return OfferData(
        **{
            "name": "Tarif Bleu",
            "offer_type": "BASE",
            "power_kva": 6,
            "valid_from": DECEMBRE,
            "subscription_price": 15,
            "base_price": 0.2,
            **champs,
        }
    )


def grille(identifiant, **champs):
    return EnergyOffer(id=identifiant, **(lue(valid_from=FEVRIER).to_dict() | champs))


class Cache(dict):
    """Redis en mémoire, que le test peut vider pour simuler l'expiration."""

    async def get(self, cle):
        return super().get(cle)

    async def setex(self, cle, duree, valeur):
        self[cle] = valeur

    async def delete(self, cle):
        self.pop(cle, None)

    async def close(self):
        pass


class Banc:
    def __init__(self, client, sessions, cache, fournisseur, utilisateur, monkeypatch):
        self.client = client
        self.sessions = sessions
        self.cache = cache
        self.fournisseur = fournisseur
        self.utilisateur = utilisateur
        self.monkeypatch = monkeypatch
        self.urls_lues = []

    def simuler(self, offres, non_lus=(), fournisseur=None, echec=None, puissances_non_lues=()):
        """Enregistre les URL à la lecture effective, même si le service construit plusieurs scrapers."""

        class Scraper:
            def __init__(instance, scraper_urls=None):
                instance.scraper_urls = scraper_urls
                instance.unread = list(non_lus)
                instance.unread_powers = set(puissances_non_lues)
                instance.failure_reason = echec

            async def scrape(instance):
                self.urls_lues.append(instance.scraper_urls)
                return offres

        self.monkeypatch.setitem(PriceUpdateService.SCRAPERS, fournisseur or self.fournisseur.name, Scraper)

    async def semer(self, *offres):
        async with self.sessions.begin() as db:
            lignes = [EnergyOffer(provider_id=self.fournisseur.id, **offre) for offre in offres]
            db.add_all(lignes)
            await db.flush()
            return [ligne.id for ligne in lignes]

    async def offre(self, **champs):
        valeurs = lue(valid_from=FEVRIER).to_dict() | champs
        return (await self.semer(valeurs))[0]

    async def pdl(self, offre_id):
        async with self.sessions.begin() as db:
            pdl = PDL(
                user_id=self.utilisateur.id,
                usage_point_id="00000000000000",
                selected_offer_id=offre_id,
                pricing_option="BASE",
            )
            db.add(pdl)
            await db.flush()
            return pdl.id

    async def selection(self, pdl_id):
        async with self.sessions() as db:
            return await db.scalar(select(PDL.selected_offer_id).where(PDL.id == pdl_id))

    async def photo(self):
        """Relit toutes les colonnes, y compris les horodatages, dans une nouvelle transaction."""
        async with self.sessions() as db:
            lignes = (await db.execute(select(EnergyOffer.__table__))).mappings()
            return {ligne.id: dict(ligne) for ligne in lignes}

    async def apercu(self):
        nom = self.fournisseur.name
        rep = await self.client.get("/admin/offers/preview", params={"provider": nom})
        assert rep.status_code == 200, rep.text
        corps = rep.json()
        assert corps.get("success") is True, corps
        plan = (corps.get("data") or {}).get("preview", {}).get(nom)
        assert isinstance(plan, dict), corps
        return plan

    async def appliquer(self, corps, tous=False):
        params = {} if tous else {"provider": self.fournisseur.name}
        rep = await self.client.post("/admin/offers/apply", params=params, json=corps)
        assert rep.status_code == 200, rep.text
        return rep.json()

    async def synchroniser(self, creer=(), fermer=()):
        plan = await self.apercu()
        cles = [o.get("key") for o in plan.get("offers_to_create", []) if o.get("name") in creer]
        rep = await self.appliquer({"fingerprint": plan.get("fingerprint"), "create": cles, "close": list(fermer)})
        return plan, rep


@asynccontextmanager
async def ouvrir_banc(monkeypatch, nom="EDF", url="sqlite+aiosqlite:///:memory:"):
    moteur = create_async_engine(url)
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(moteur, expire_on_commit=False)
        async with sessions.begin() as db:
            utilisateur = User(
                email=f"{nom.replace(' ', '')}@example.org",
                hashed_password="x",
                client_id=nom,
                client_secret="s",
                is_admin=True,
            )
            fournisseur = EnergyProvider(name=nom, scraper_urls=URLS, website="https://example.org")
            db.add_all([utilisateur, fournisseur])
        app = FastAPI()
        app.include_router(admin.router)
        cache = Cache()

        async def connexion_cache():
            return cache

        async def connexion_db():
            async with sessions() as db:
                yield db

        monkeypatch.setattr(admin, "_get_redis_client", connexion_cache)
        monkeypatch.setattr(settings, "ADMIN_EMAILS", utilisateur.email)
        app.dependency_overrides[get_current_user] = lambda: utilisateur
        app.dependency_overrides[get_db] = connexion_db
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield Banc(client, sessions, cache, fournisseur, utilisateur, monkeypatch)
    finally:
        await moteur.dispose()


@pytest.fixture
async def banc(monkeypatch):
    async with ouvrir_banc(monkeypatch) as instance:
        yield instance


def totaux(rep, creees=0, corrigees=0, closes=0):
    assert rep.get("success") is True, rep
    resultat = (rep.get("data") or {}).get("result") or {}
    assert [resultat.get(k) for k in ("offers_created", "offers_updated", "offers_closed")] == [
        creees,
        corrigees,
        closes,
    ], resultat


def refus(rep, code):
    assert rep.get("success") is False, rep
    assert (rep.get("error") or {}).get("code") == code, rep


def ouvertes(photo):
    return {i: o for i, o in photo.items() if o["is_active"] and o["valid_to"] is None}


def debut_paris(date):
    return date.astimezone(PARIS).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def verifier_remplacement(photo, ancienne, date, prix):
    debut = debut_paris(date)
    assert photo[ancienne]["valid_to"] == debut - timedelta(seconds=1), "Clôture attendue la veille à Paris"
    assert photo[ancienne]["is_active"] is True
    candidates = [
        o
        for o in ouvertes(photo).values()
        if all(o[k] == photo[ancienne][k] for k in ("provider_id", "name", "offer_type", "power_kva"))
    ]
    assert len(candidates) == 1, "Une seule grille doit être ouverte pour cette puissance"
    nouvelle = candidates[0]
    assert nouvelle["id"] != ancienne
    assert nouvelle["valid_from"] == debut
    assert nouvelle["base_price"] == Decimal(str(prix))
    return nouvelle
