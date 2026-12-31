"""Contrat HTTP des conventions tarifaires du catalogue d'électricité (MED-298)."""

from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import Base, EnergyOffer, EnergyProvider
from src.models.database import get_db
from src.routers import energy_offers
from src.services.exporters.home_assistant import TEMPO_DAY_START_HOUR, TEMPO_OFFPEAK_START_HOUR, TEMPO_TZ

CONVENTIONS = {
    "currency": "EUR",
    "price_basis": "TAX_INCLUDED",
    "subscription_price_period": "MONTH",
    "energy_price_unit": "kWh",
    "time_zone": "Europe/Paris",
    "tempo": {"day_starts_at": "06:00", "off_peak_hours": "22:00-06:00"},
}

CLES_OFFRE = {
    "base_price", "base_price_weekend", "created_at", "description", "ejp_normal", "ejp_peak",
    "hc_price", "hc_price_summer", "hc_price_weekend", "hc_price_winter", "hc_schedules",
    "hp_price", "hp_price_summer", "hp_price_weekend", "hp_price_winter", "id", "is_active",
    "name", "offer_type", "offer_url", "peak_day_price", "power_kva", "price_updated_at",
    "source_url", "source_read_on", "source_sha256",
    "provider_id", "subscription_price", "tempo_blue_hc", "tempo_blue_hp", "tempo_red_hc",
    "tempo_red_hp", "tempo_white_hc", "tempo_white_hp", "valid_from", "valid_to",
}

PRIX_TEMPO = {
    "subscription_price": Decimal("16.23"),
    "tempo_blue_hc": Decimal("0.11001"),
    "tempo_blue_hp": Decimal("0.12002"),
    "tempo_white_hc": Decimal("0.13003"),
    "tempo_white_hp": Decimal("0.14004"),
    "tempo_red_hc": Decimal("0.15005"),
    "tempo_red_hp": Decimal("0.76006"),
}
PRIX_HC_HP = {
    "subscription_price": Decimal("18.36"),
    "hc_price": Decimal("0.1493"),
    "hp_price": Decimal("0.1885"),
}


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(energy_offers.router)
    return application


@pytest.fixture
async def sessions(tmp_path):
    moteur = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'catalogue.db'}")
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(moteur, expire_on_commit=False)
    finally:
        await moteur.dispose()


@pytest.fixture
async def client(app, sessions, monkeypatch):
    async def connexion_db():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, connexion_db)
    # Sans filtre, la liste ouvre sa propre session (MED-74)
    monkeypatch.setattr(energy_offers, "async_session_maker", sessions)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client_http:
        yield client_http


@pytest.fixture
async def catalogue(sessions):
    """Deux fournisseurs et une ancienne grille rendent les effets des filtres observables."""
    async with sessions.begin() as db:
        db.add_all([EnergyProvider(id="edf", name="EDF"), EnergyProvider(id="autre", name="Autre")])
        await db.flush()
        db.add_all([
            EnergyOffer(id="tempo", provider_id="edf", name="Tempo", offer_type="TEMPO", **PRIX_TEMPO),
            EnergyOffer(id="hc-hp", provider_id="autre", name="Jour nuit", offer_type="HC_HP", **PRIX_HC_HP),
            EnergyOffer(id="archive", provider_id="edf", name="Ancienne grille", offer_type="BASE",
                        is_active=False, subscription_price=Decimal("10"), base_price=Decimal("0.18")),
        ])


async def lire_offres(client, params=None):
    reponse = await client.get("/energy/offers", params=params)
    assert reponse.status_code == 200, reponse.text
    corps = reponse.json()
    assert corps["success"] is True, corps
    return corps


def verifier_conventions(corps):
    assert set(corps) == {"success", "data", "error", "timestamp", "conventions"}
    assert corps["conventions"] == CONVENTIONS


@pytest.mark.parametrize(
    ("params", "identifiants"),
    [
        pytest.param({}, ["tempo", "hc-hp"], id="en-cours"),
        pytest.param({"include_history": "true"}, ["tempo", "hc-hp", "archive"], id="historique"),
        pytest.param({"provider_id": "edf"}, ["tempo"], id="fournisseur"),
    ],
)
async def test_conventions_du_catalogue(client, catalogue, params, identifiants):
    corps = await lire_offres(client, params)
    assert sorted(offre["id"] for offre in corps["data"]) == sorted(identifiants)
    verifier_conventions(corps)


async def test_conventions_du_catalogue_vide(client):
    corps = await lire_offres(client)
    assert corps["data"] == []
    verifier_conventions(corps)


async def test_cles_et_prix_des_offres_en_cours(client, catalogue):
    corps = await lire_offres(client)
    tarifs = {"tempo": PRIX_TEMPO, "hc-hp": PRIX_HC_HP}
    assert sorted(offre["id"] for offre in corps["data"]) == sorted(tarifs)
    for offre in corps["data"]:
        assert set(offre) == CLES_OFFRE
        for champ, prix in tarifs[offre["id"]].items():
            assert Decimal(str(offre[champ])) == prix, champ


async def test_horaires_tempo_coherents_avec_export_home_assistant(client):
    corps = await lire_offres(client)
    assert "conventions" in corps, "Les conventions Tempo doivent figurer dans la réponse HTTP"
    conventions = corps["conventions"]
    debut_jour = f"{TEMPO_DAY_START_HOUR:02d}:00"
    debut_hc = f"{TEMPO_OFFPEAK_START_HOUR:02d}:00"
    assert conventions["time_zone"] == TEMPO_TZ.key
    assert conventions["tempo"]["day_starts_at"] == debut_jour
    assert conventions["tempo"]["off_peak_hours"] == f"{debut_hc}-{debut_jour}"


def test_openapi_documente_les_conventions_du_catalogue(app):
    document = app.openapi()
    reponse = document["paths"]["/energy/offers"]["get"]["responses"]["200"]
    schema = reponse["content"]["application/json"]["schema"]
    while "$ref" in schema:
        reference = schema["$ref"]
        assert reference.startswith("#/"), reference
        schema = document
        for cle in reference[2:].split("/"):
            schema = schema[cle]
    assert "conventions" in schema.get("properties", {}), "La réponse 200 doit documenter conventions à la racine"


async def test_fournisseurs_sans_conventions(client):
    reponse = await client.get("/energy/providers")
    assert reponse.status_code == 200, reponse.text
    corps = reponse.json()
    assert corps["success"] is True, corps
    assert "conventions" not in corps
