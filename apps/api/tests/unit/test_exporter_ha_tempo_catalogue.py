"""Priorité des tarifs Tempo du catalogue dans l'export Home Assistant."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.user import User  # Enregistre la relation PDL.user auprès de SQLAlchemy.
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile

PDL_ID = "12345678901234"
DEBUT = datetime(2026, 7, 31, 22, tzinfo=UTC)
EXPIRE = datetime(2026, 2, 6, tzinfo=UTC)
RECENT = datetime(2026, 8, 2, tzinfo=UTC)
FUTUR = datetime(2999, 1, 1, tzinfo=UTC)
GRILLE_2026 = {
    "blue_hc": 0.1356,
    "blue_hp": 0.1654,
    "white_hc": 0.1536,
    "white_hp": 0.1921,
    "red_hc": 0.1615,
    "red_hp": 0.7295,
}
GRILLE_CUSTOM = {
    "blue_hc": 0.1,
    "blue_hp": 0.2,
    "white_hc": 0.3,
    "white_hp": 0.4,
    "red_hc": 0.5,
    "red_hp": 0.6,
}


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: Base.metadata.create_all(
                sync, tables=[User.__table__, EnergyProvider.__table__, EnergyOffer.__table__, PDL.__table__]
            )
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def exporter() -> HomeAssistantExporter:
    instance = HomeAssistantExporter.__new__(HomeAssistantExporter)
    instance.config = {}
    instance.prefix = "myelectricaldata"
    instance.discovery_prefix = "homeassistant"
    return instance


def offre(provider: str = "edf", prix: dict[str, float] = GRILLE_2026, **kwargs: object) -> EnergyOffer:
    valeurs = {
        "provider_id": provider,
        "name": "Tempo",
        "offer_type": "TEMPO",
        "subscription_price": 10,
        "valid_from": DEBUT,
        "is_active": True,
        **{f"tempo_{cle}": valeur for cle, valeur in prix.items()},
        **kwargs,
    }
    return EnergyOffer(**valeurs)


async def initialiser(db: AsyncSession, *offres: EnergyOffer, puissance: int | None = None,
                      selection: str | None = None) -> None:
    db.add_all([
        EnergyProvider(id="edf", name="EDF"),
        EnergyProvider(id="autre", name="Autre fournisseur"),
        *offres,
        PDL(usage_point_id=PDL_ID, user_id="utilisateur", pricing_option="TEMPO",
            subscribed_power=puissance, selected_offer_id=selection),
    ])
    await db.commit()


def catalogue_historique() -> list[EnergyOffer]:
    return [
        offre(),
        offre(name="Tarif Bleu", prix={**GRILLE_CUSTOM, "blue_hc": 0.1232}, valid_from=None, valid_to=EXPIRE),
        offre(name="Ancienne Tempo", prix=GRILLE_CUSTOM, valid_from=EXPIRE, valid_to=DEBUT),
    ]


async def test_catalogue_tempo_en_vigueur(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """La grille EDF en vigueur prime sur les offres expirées."""
    await initialiser(db, *catalogue_historique())
    assert await exporter._get_tempo_prices(db, [PDL_ID]) == (
        GRILLE_2026, {"source": "regulated_offer", "offer_name": "Tempo"}
    )


async def test_grille_future_ignoree(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Une grille publiée avant son entrée en vigueur est ignorée."""
    await initialiser(db, offre(), offre(name="Future", prix=GRILLE_CUSTOM, valid_from=FUTUR))
    assert await exporter._get_tempo_prices(db, [PDL_ID]) == (
        GRILLE_2026, {"source": "regulated_offer", "offer_name": "Tempo"}
    )


async def test_grille_incomplete_ignoree(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Une grille récente incomplète ne masque pas une grille complète."""
    await initialiser(db, offre(), offre(name="Incomplète", prix=GRILLE_CUSTOM, valid_from=RECENT, tempo_red_hp=None))
    assert await exporter._get_tempo_prices(db, [PDL_ID]) == (
        GRILLE_2026, {"source": "regulated_offer", "offer_name": "Tempo"}
    )


async def test_offres_inactive_et_autre_fournisseur_ignorees(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Seules les offres actives du fournisseur nommé EDF sont retenues."""
    await initialiser(db, offre(), offre(name="Inactive", prix=GRILLE_CUSTOM, valid_from=RECENT, is_active=False),
                      offre(provider="autre", name="Concurrent", prix=GRILLE_CUSTOM, valid_from=RECENT))
    assert await exporter._get_tempo_prices(db, [PDL_ID]) == (
        GRILLE_2026, {"source": "regulated_offer", "offer_name": "Tempo"}
    )


async def test_puissance_sans_correspondance_utilise_grille_generique(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Une puissance absente du catalogue utilise la grille sans puissance (la plus récente gagne)."""
    # « Tempo 6 » est plus ancienne : aucun ex æquo sur valid_from, le départage ne dépend pas de l'ordre des lignes
    await initialiser(db, offre(power_kva=None),
                      offre(name="Tempo 6", prix=GRILLE_CUSTOM, power_kva=6, valid_from=EXPIRE), puissance=24)
    assert await exporter._get_tempo_prices(db, [PDL_ID]) == (
        GRILLE_2026, {"source": "regulated_offer", "offer_name": "Tempo"}
    )


async def test_offre_selectionnee_prioritaire(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """L'offre sélectionnée sur le PDL prime sur le catalogue EDF."""
    await initialiser(db, offre(), offre(provider="autre", id="choisie", name="Personnalisée", prix=GRILLE_CUSTOM),
                      selection="choisie")
    assert await exporter._get_tempo_prices(db, [PDL_ID]) == (
        GRILLE_CUSTOM, {"source": "selected_offer", "offer_name": "Personnalisée"}
    )


async def test_catalogue_vide_utilise_grille_par_defaut(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Sans offre, la grille réglementée 2026 est le dernier repli."""
    await initialiser(db)
    assert await exporter._get_tempo_prices(db, [PDL_ID]) == (GRILLE_2026, {"source": "default"})


async def test_prix_pdl_utilise_catalogue(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Les prix du PDL Tempo proviennent du catalogue en vigueur."""
    await initialiser(db, *catalogue_historique())
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("TEMPO"), [], 9))
    assert await exporter._get_pdl_prices(db, PDL_ID) == GRILLE_2026


async def test_prix_pdl_catalogue_vide(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Les prix du PDL utilisent la grille 2026 si le catalogue est vide."""
    await initialiser(db)
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("TEMPO"), [], 9))
    assert await exporter._get_pdl_prices(db, PDL_ID) == GRILLE_2026


async def test_prix_pdl_offre_selectionnee_prioritaire(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Les prix du PDL conservent ceux de son offre Tempo personnalisée."""
    await initialiser(db, offre(), offre(provider="autre", id="choisie", name="Personnalisée", prix=GRILLE_CUSTOM),
                      selection="choisie")
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("TEMPO"), [], 9))
    assert await exporter._get_pdl_prices(db, PDL_ID) == GRILLE_CUSTOM


async def test_prix_pdl_offre_selectionnee_incomplete_utilise_catalogue(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Une offre choisie incomplète donne au PDL la même grille complète du catalogue que le capteur de prix."""
    await initialiser(db, offre(),
                      offre(provider="autre", id="choisie", name="Partielle", prix=GRILLE_CUSTOM, tempo_red_hp=None),
                      selection="choisie")
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("TEMPO"), [], 9))
    assert await exporter._get_pdl_prices(db, PDL_ID) == GRILLE_2026


async def test_prix_pdl_grille_du_jour_calcule(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Le coût d'un jour d'avant le changement de grille utilise l'ancienne, pas celle en vigueur à l'export."""
    await initialiser(db, *catalogue_historique())
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("TEMPO"), [], 9))
    assert await exporter._get_pdl_prices(db, PDL_ID, date(2026, 7, 30)) == GRILLE_CUSTOM
    assert await exporter._get_pdl_prices(db, PDL_ID, date(2026, 8, 1)) == GRILLE_2026


async def test_prix_pdl_dernier_jour_ancienne_grille(db: AsyncSession, exporter: HomeAssistantExporter) -> None:
    """Le 31/07, dernier jour de l'ancienne grille, garde l'ancienne : valid_to est écrit par end_of_day (23:59:59 Paris)."""
    ancienne = offre(name="Ancienne Tempo", prix=GRILLE_CUSTOM, valid_from=EXPIRE,
                     valid_to=datetime(2026, 7, 31, 21, 59, 59, tzinfo=UTC))
    await initialiser(db, offre(), ancienne)
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("TEMPO"), [], 9))
    assert await exporter._get_pdl_prices(db, PDL_ID, date(2026, 7, 31)) == GRILLE_CUSTOM
    assert await exporter._get_pdl_prices(db, PDL_ID, date(2026, 8, 1)) == GRILLE_2026
