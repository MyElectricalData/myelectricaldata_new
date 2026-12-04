"""Mise à jour des prix, des métadonnées et des dates d'une offre."""
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models import EnergyOffer, EnergyProvider, OfferContribution, User
from src.models.base import Base
from src.routers import energy_offers

ANCIEN_PRIX = datetime(2026, 1, 1, tzinfo=UTC)
CHAMPS_PRIX = [
    "subscription_price", "base_price", "hc_price", "hp_price", "base_price_weekend",
    "hc_price_weekend", "hp_price_weekend", "tempo_blue_hc", "tempo_blue_hp",
    "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp", "ejp_normal",
    "ejp_peak", "hc_price_winter", "hp_price_winter", "hc_price_summer", "hp_price_summer",
    "peak_day_price",
]


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [User.__table__, EnergyProvider.__table__, EnergyOffer.__table__, OfferContribution.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def sans_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    async def rien(*_args: object, **_kwargs: object) -> None:
        return None
    monkeypatch.setattr(energy_offers, "send_batch_approval_notification", rien)


@pytest.fixture
async def offre(db: AsyncSession) -> str:
    """Une offre dont l'horodatage des prix précède les mises à jour."""
    fournisseur = EnergyProvider(name="Enercoop")
    db.add(fournisseur)
    await db.flush()
    ligne = EnergyOffer(provider_id=fournisseur.id, name="BasicWatt", offer_type="BASE", power_kva=6,
        subscription_price=Decimal("16.00"), base_price=Decimal("0.25000"),
        valid_from=datetime(2026, 1, 1, tzinfo=UTC), price_updated_at=ANCIEN_PRIX)
    db.add(ligne)
    await db.commit()
    return ligne.id


async def modifier(db: AsyncSession, identifiant: str, donnees: dict) -> EnergyOffer:
    """Applique le PUT puis relit la ligne."""
    reponse = await energy_offers.update_offer(identifiant, donnees, current_user=SimpleNamespace(id=None), db=db)
    assert reponse.success, reponse.error
    db.expire_all()
    return await db.get(EnergyOffer, identifiant)


@pytest.mark.asyncio
@pytest.mark.parametrize("champ", CHAMPS_PRIX)
async def test_changement_de_chaque_prix_est_persiste_et_date(db, offre, champ):
    """Chaque champ tarifaire modifié rafraîchit l'horodatage des prix."""
    ligne = await modifier(db, offre, {champ: 0.37})
    assert getattr(ligne, champ) == Decimal("0.37")
    assert ligne.price_updated_at > ANCIEN_PRIX


@pytest.mark.asyncio
async def test_modification_des_dates_seules_ne_date_pas_les_prix(db, offre):
    """Les dates seules utilisent les bornes du jour à Paris."""
    ligne = await modifier(db, offre, {"valid_from": "2026-08-01", "valid_to": "2026-07-31"})
    assert ligne.valid_from == datetime(2026, 7, 31, 22, tzinfo=UTC)
    assert ligne.valid_to == datetime(2026, 7, 31, 21, 59, 59, tzinfo=UTC)
    assert ligne.price_updated_at == ANCIEN_PRIX


@pytest.mark.asyncio
async def test_prix_identiques_en_float_ne_sont_pas_des_changements(db, offre):
    """La comparaison des prix tient compte de leur valeur décimale."""
    ligne = await modifier(db, offre, {"subscription_price": 16.0, "base_price": 0.25, "valid_from": "2026-08-01"})
    assert ligne.base_price == Decimal("0.25000")
    assert ligne.price_updated_at == ANCIEN_PRIX


@pytest.mark.asyncio
@pytest.mark.parametrize("champ,valeur", [
    ("description", "Une description"), ("is_active", False),
    ("offer_url", "https://example.org/offre"),
    ("hc_schedules", {"lundi": ["22:00-06:00"]}),
])
async def test_metadonnees_persistees_sans_changer_la_date_des_prix(db, offre, champ, valeur):
    """Les métadonnées n'annoncent pas une modification tarifaire."""
    ligne = await modifier(db, offre, {champ: valeur})
    assert getattr(ligne, champ) == valeur
    assert ligne.price_updated_at == ANCIEN_PRIX


@pytest.mark.asyncio
async def test_instants_avec_fuseau_sont_conserves(db, offre):
    """Les dates ISO avec fuseau conservent leur instant."""
    ligne = await modifier(db, offre, {"valid_from": "2026-08-01T00:00:00Z", "valid_to": "2026-11-01T01:00:00+01:00"})
    assert ligne.valid_from == datetime(2026, 8, 1, tzinfo=UTC)
    assert ligne.valid_to == datetime(2026, 11, 1, tzinfo=UTC)
    assert ligne.price_updated_at == ANCIEN_PRIX


@pytest.mark.asyncio
@pytest.mark.parametrize("vide", ["", None])
async def test_dates_vides_deviennent_null(db, offre, vide):
    """Les deux formes de valeur vide effacent les bornes."""
    ligne = await modifier(db, offre, {"valid_from": vide, "valid_to": vide})
    assert ligne.valid_from is None and ligne.valid_to is None
    assert ligne.price_updated_at == ANCIEN_PRIX


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,x", "example.org/sans-schema"])
async def test_offer_url_non_http_refusee(db, offre, url):
    """Le PUT refuse une URL qui ne serait pas un lien http(s) sûr."""
    reponse = await energy_offers.update_offer(offre, {"offer_url": url}, current_user=SimpleNamespace(id=None), db=db)
    assert not reponse.success and reponse.error.code == "INVALID_DATA"
    db.expire_all()
    assert (await db.get(EnergyOffer, offre)).offer_url is None


@pytest.mark.asyncio
async def test_prix_vide_efface_le_prix_et_prix_illisible_refuse(db, offre):
    """Chaîne vide = pas de prix ; texte non numérique = INVALID_DATA, rien d'écrit."""
    ligne = await modifier(db, offre, {"hc_price": ""})
    assert ligne.hc_price is None and ligne.price_updated_at == ANCIEN_PRIX
    reponse = await energy_offers.update_offer(offre, {"base_price": "0,30"}, current_user=SimpleNamespace(id=None), db=db)
    assert not reponse.success and reponse.error.code == "INVALID_DATA"
    db.expire_all()
    assert (await db.get(EnergyOffer, offre)).base_price == Decimal("0.25")
