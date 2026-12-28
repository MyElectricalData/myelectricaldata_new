"""Synchronisation du catalogue EDF avec les grilles publiques."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from src.models import Base
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.services.price_scrapers.edf_scraper import EDFPriceScraper
from src.services.price_update_service import PriceUpdateService


@pytest.fixture
async def catalogue(grilles_edf):
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with moteur.begin() as connexion:
        await connexion.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
        fournisseur = EnergyProvider(name="EDF", scraper_urls=PriceUpdateService.get_default_scraper_urls("EDF"))
        session.add(fournisseur)
        await session.flush()
        for option in ("BASE", "HC_HP"):
            for puissance, abonnement, base in [(3, "12.13", "0.20010"), (36, "53.88", "0.19850")]:
                description = None
                if (option, puissance) == ("HC_HP", 3):
                    description = "Ajout de la puissance 3 kVA pour EDF (HC_HP)"
                session.add(EnergyOffer(
                    provider_id=fournisseur.id, name="Tarif Bleu", offer_type=option, power_kva=puissance,
                    description=description, is_active=True, valid_from=datetime(2026, 7, 31, 22, tzinfo=UTC),
                    valid_to=None, subscription_price=Decimal(abonnement),
                    base_price=Decimal(base) if option == "BASE" else None,
                    hp_price=Decimal("0.21420") if option == "HC_HP" else None,
                    hc_price=Decimal("0.15890") if option == "HC_HP" else None,
                ))
        await session.commit()
        yield session
    await moteur.dispose()


async def test_apercu_conserve_les_quatre_tarifs(catalogue):
    apercu = await PriceUpdateService(catalogue).preview_provider_update("EDF")
    assert apercu["success"] is True
    cles = {("Tarif Bleu", option, puissance) for option in ("BASE", "HC_HP") for puissance in (3, 36)}

    def cle(offre):
        return offre["name"], offre["offer_type"], offre["power_kva"]

    for rubrique in ("offers_to_deactivate", "offers_to_create"):
        assert cles.isdisjoint(cle(offre) for offre in apercu[rubrique])
    for offre in apercu["offers_to_update"]:
        if cle(offre) in cles:
            assert offre["changes"].keys() <= {"description"}


@pytest.fixture
def grille_invalide(grilles_edf):
    url = EDFPriceScraper.TARIFF_BLEU_URL
    ligne = "36 53,88 21,42 15,89"
    assert ligne in grilles_edf[url].splitlines()
    grilles_edf[url] = grilles_edf[url].replace(ligne, "36 53,88")


async def test_synchro_invalide_preserve_le_catalogue(catalogue, grille_invalide):
    champs = (
        EnergyOffer.id, EnergyOffer.is_active, EnergyOffer.valid_to, EnergyOffer.subscription_price,
        EnergyOffer.base_price, EnergyOffer.hp_price, EnergyOffer.hc_price,
    )
    requete = select(*champs).order_by(EnergyOffer.id)
    avant = (await catalogue.execute(requete)).all()
    service = PriceUpdateService(catalogue)
    apercu = await service.preview_provider_update("EDF")
    assert apercu["success"] is True
    resultat = await service.update_provider("EDF", fingerprint=apercu["fingerprint"], close=[avant[0].id])
    apres = (await catalogue.execute(requete)).all()
    assert resultat["success"] is False
    assert resultat.get("code") == "INVALID_CHOICE"
    assert apres == avant


async def test_apercu_invalide_sans_desactivation(catalogue, grille_invalide):
    apercu = await PriceUpdateService(catalogue).preview_provider_update("EDF")
    assert apercu["success"] is True
    assert apercu["offers_to_update"] == []
    offres = (await catalogue.scalars(select(EnergyOffer))).all()
    assert {(o["id"], o["name"], o["offer_type"], o["power_kva"]) for o in apercu.get("offers_untracked", [])} == {
        (o.id, o.name, o.offer_type, o.power_kva) for o in offres
    }
    assert apercu["summary"].get("untracked") == len(offres)
    assert apercu["offers_to_deactivate"] == []
