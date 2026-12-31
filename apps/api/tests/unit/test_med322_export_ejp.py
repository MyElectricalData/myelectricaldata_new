"""MED-322, heures normales et heures de pointe EJP dans les séries hc et hp des exports."""

from collections.abc import AsyncIterator
from datetime import date, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from src.config import settings
from src.models import PDL, Base, EnergyOffer, EnergyProvider, User
from src.services.exporters.home_assistant import HomeAssistantExporter, _day_price
from src.services.exporters.tariff import offpeak_fraction, ranges_for_day

PRM = "12345678901234"
POINTE = date(2025, 12, 2)


@pytest.fixture(scope="module")
async def moteur() -> AsyncIterator[AsyncEngine]:
    from src.models.ejp_day import EjpDay

    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        async with AsyncSession(moteur) as session:
            session.add(
                User(
                    id="client", email="client@example.invalid", hashed_password="x", client_id="id", client_secret="x"
                )
            )
            # Le 1er décembre a lui aussi besoin du statut de sa veille.
            for ecart in (-2, -1, 0, 1):
                jour = POINTE + timedelta(days=ecart)
                session.add(EjpDay(id=jour.isoformat(), date=jour, is_peak=jour == POINTE))
            await session.commit()
        yield moteur
    finally:
        await moteur.dispose()


@pytest.fixture
async def db(moteur: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    async with AsyncSession(moteur) as session:
        yield session


@pytest.fixture
def offre() -> EnergyOffer:
    return EnergyOffer(
        id="offre",
        provider_id="edf",
        name="Tarif Bleu EJP",
        offer_type="EJP",
        power_kva=9,
        subscription_price=10,
        ejp_normal=0.1789,
        ejp_peak=0.4324,
    )


@pytest.mark.parametrize("option,choisie", [("EJP", False), ("HC_HP", True)], ids=["option du PDL", "offre choisie"])
async def test_plages_ejp_du_contrat(db: AsyncSession, offre: EnergyOffer, option: str, choisie: bool) -> None:
    db.add(EnergyProvider(id="edf", name="EDF"))
    await db.flush()
    db.add(offre)
    await db.flush()
    db.add(
        PDL(
            user_id="client",
            usage_point_id=PRM,
            subscribed_power=9,
            pricing_option=option,
            selected_offer_id=offre.id if choisie else None,
            offpeak_hours={"ranges": ["22:00-06:00"]},
        )
    )
    await db.flush()

    profil, plages, _ = await HomeAssistantExporter({})._get_pdl_contract_info(db, PRM)
    assert profil.family == "HC_HP"
    veille = date(2025, 12, 1)
    normales = ranges_for_day(plages, veille)
    ejp = ranges_for_day(plages, POINTE)
    assert offpeak_fraction(POINTE, 10 * 60, 30, ejp) == 0
    assert offpeak_fraction(veille, 23 * 60, 30, normales) == 1
    # Ces deux créneaux distinguent le calendrier EJP des plages 22 h à 6 h du compteur.
    assert offpeak_fraction(veille, 10 * 60, 30, normales) == 1
    assert offpeak_fraction(POINTE, 23 * 60, 30, ejp) == 0


@pytest.mark.parametrize("serie,prix", [("hc", 0.1789), ("hp", 0.4324)])
def test_prix_ejp_par_serie(offre: EnergyOffer, serie: str, prix: float) -> None:
    assert _day_price(offre, serie, POINTE) == pytest.approx(prix)
