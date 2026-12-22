"""MED-275 (#287) : reprise de l'import Energy Dashboard après ouverture de la page Consommation.

Sur le client 2.22.0, la courbe locale et les statistiques HA s'arrêtaient au 14 décembre.
La page lisait quatre jours à la passerelle, mais l'import suivant retrouvait seulement les
48 points du 14, déjà exportés. Depuis MED-192, ces quatre jours doivent être disponibles en
base pour la reprise. Un dernier cas décrit le repli journalier attendu sans ouvrir la page.

Chaque scénario couvre l'import incrémental (reprise après le 14) et l'import complet.

Commande : `rtk proxy uv run python -m pytest tests/unit/test_med275_issue287_reprise_export.py`
"""

import logging
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.adapters.enedis_format import build_measure, v5_to_2026
from src.models import Base
from src.models.client_mode import ConsumptionData, DataGranularity
from src.routers import enedis_client
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile
from src.services.sync import SyncService

PRM = "99999999999991"
PARIS = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 12, 19, 8, tzinfo=PARIS)
NIGHT = [(22 * 60, 6 * 60)]
INITIAL_SUMS = {"hc": 1000.0, "hp": 2000.0}


class FrozenDate(date):
    @classmethod
    def today(cls) -> date:
        return NOW.date()


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None) -> datetime:
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(home_assistant, "date", FrozenDate)
    monkeypatch.setattr(home_assistant, "datetime", FrozenDatetime)
    # La fenêtre d'historique accessible à la passerelle dépend aussi du jour courant.
    monkeypatch.setattr(enedis_client, "date", FrozenDate)


async def semer(db: AsyncSession) -> None:
    """Insère les 5 × 48 demi-heures locales du 10 au 14 décembre inclus."""
    for numero in range(10, 15):
        jour = date(2026, 12, numero)
        for heure in range(24):
            for minute in (0, 30):
                debut = f"{heure:02d}:{minute:02d}"
                db.add(ConsumptionData(
                    usage_point_id=PRM, date=jour, granularity=DataGranularity.DETAILED,
                    interval_start=debut, value=100, source="myelectricaldata",
                    raw_data={"v": "100", "d": f"{jour} {debut}:00", "p": "PT30M"},
                ))
    await db.commit()


@pytest.fixture
async def sessions(tmp_path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Base SQLite en fichier : chaque session a sa connexion, comme une requête du client.

    Une écriture non commitée par la page reste donc invisible de la session d'export.
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'client.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fabrique = async_sessionmaker(engine, expire_on_commit=False)
    async with fabrique() as session:
        await semer(session)
    yield fabrique
    await engine.dispose()


@pytest.fixture
async def db(sessions) -> AsyncIterator[AsyncSession]:
    async with sessions() as session:
        yield session


def courbe(usage_point_id: str, start: str, end: str, use_cache: bool = True) -> dict[str, Any]:
    """Renvoie 300 W pour chaque demi-heure demandée à la passerelle, fin exclue."""
    jour = date.fromisoformat(start)
    points = []
    while jour < date.fromisoformat(end):
        points.extend(
            {"v": "300", "d": f"{jour} {heure:02d}:{minute:02d}:00", "p": "PT30M"}
            for heure in range(24)
            for minute in (0, 30)
        )
        jour += timedelta(days=1)
    mesure = build_measure(usage_point_id, start, end, points, grandeur_metier="CONS", grandeur_physique="PA", unite="W")
    return {"success": True, "data": mesure}


@pytest.fixture
def passerelle(monkeypatch):
    adaptateur = MagicMock(get_consumption_detail=AsyncMock(side_effect=courbe))
    monkeypatch.setattr(enedis_client, "get_med_adapter", lambda: adaptateur)
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", AsyncMock(return_value=True))
    monkeypatch.setattr(enedis_client, "get_activation_date", AsyncMock(return_value=None))
    monkeypatch.setattr(enedis_client, "_detail_chunk_backoff", {})


def daily_records(db: AsyncSession) -> list[dict[str, Any]]:
    jours = [date(2026, 12, numero).isoformat() for numero in range(10, 19)]
    reponse = {
        "meter_reading": {
            "usage_point_id": PRM,
            "start": jours[0],
            "end": "2026-12-19",
            "reading_type": {"unit": "Wh"},
            "interval_reading": [{"value": "7200", "date": jour} for jour in jours],
        }
    }
    mesure = v5_to_2026(reponse, grandeur_metier="CONS", grandeur_physique="EA", pas="P1D")
    records = SyncService(db)._parse_meter_reading(mesure, PRM, DataGranularity.DAILY)
    assert len(records) == len(jours)
    assert all(record["raw_data"] and "p" not in record["raw_data"] for record in records)
    return records


async def reprendre(
    db: AsyncSession, fuseau: ZoneInfo = PARIS, complet: bool = False
) -> dict[str, list[dict[str, Any]]]:
    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("HC_HP"), NIGHT, None))
    if complet:
        # Import complet : ni date de reprise ni cumuls, tout l'historique local est relu.
        return await exporter._get_consumption_statistics_by_tariff(db, PRM)
    # La plage HC couvre 22h à minuit et minuit à 6h. La dernière HP commence donc à 21h.
    return await exporter._get_consumption_statistics_by_tariff(
        db, PRM,
        since_date=datetime(2026, 12, 14, 16, tzinfo=PARIS).astimezone(fuseau),
        initial_sums=INITIAL_SUMS.copy(),
        last_dates_by_tariff={
            "hc": datetime(2026, 12, 14, 23, tzinfo=PARIS).astimezone(fuseau),
            "hp": datetime(2026, 12, 14, 21, tzinfo=PARIS).astimezone(fuseau),
        },
    )


def verifier_jusqu_au_18(stats: dict[str, list[dict[str, Any]]], complet: bool) -> None:
    """Incrémental : 15 au 18 seuls. Complet : courbe semée du 10 au 14 (0,1 kWh/h) puis 15 au 18 (0,3 kWh/h)."""
    premier_jour = 10 if complet else 15
    points = sorted(stats.get("hc", []) + stats.get("hp", []), key=lambda point: point["start"])
    heures = [datetime.fromisoformat(point["start"]) for point in points]
    assert heures == [
        datetime(2026, 12, jour, heure, tzinfo=PARIS) for jour in range(premier_jour, 19) for heure in range(24)
    ]
    for heure, point in zip(heures, points, strict=True):
        assert point["state"] == pytest.approx(0.1 if heure.day < 15 else 0.3)


MODES = pytest.mark.parametrize("complet", [False, True], ids=["incremental", "complet"])


@pytest.mark.parametrize("fuseau", [PARIS, ZoneInfo("UTC")], ids=["paris", "utc"])
async def test_cas_287_sans_page_la_reprise_ne_rend_rien(db, caplog, fuseau):
    """Les 48 points du 14 sont tous déjà dans HA, quel que soit le fuseau de reprise."""
    with caplog.at_level(logging.INFO, logger=home_assistant.logger.name):
        stats = await reprendre(db, fuseau)
    assert not any(stats.values())
    assert "Using 48 detailed records" in caplog.text


@MODES
async def test_cas_287_page_consommation_puis_reprise_exporte_15_au_18(sessions, passerelle, complet):
    """Les 192 demi-heures lues par la page prolongent les deux cumuls de HA.

    La session de la page est fermée avant l'import : seul ce qu'elle a commité compte.
    """
    async with sessions() as page:
        reponse = await enedis_client.get_consumption_detail_batch(
            PRM, "2026-12-15", "2026-12-19", use_cache=True, current_user=MagicMock(), db=page,
        )
    assert reponse.success, reponse.error
    async with sessions() as export:
        stats = await reprendre(export, complet=complet)
    verifier_jusqu_au_18(stats, complet)
    if not complet:
        for tarif, energie in (("hc", 9.6), ("hp", 19.2)):
            serie = stats[tarif]
            assert sum(point["state"] for point in serie) == pytest.approx(energie)
            assert serie[0]["sum"] == pytest.approx(INITIAL_SUMS[tarif] + serie[0]["state"])


@pytest.mark.xfail(
    strict=True,
    reason="MED-277 : pas de repli par jour dans l'exporteur HA, courbe presente => quotidien ignore",
)
@MODES
async def test_courbe_jusqu_au_14_et_quotidien_jusqu_au_18_sans_page(db, complet):
    """Sans ouvrir la page, les 7 200 Wh quotidiens doivent alimenter les heures sans courbe."""
    db.add_all([ConsumptionData(**record) for record in daily_records(db)])
    await db.commit()
    verifier_jusqu_au_18(await reprendre(db, complet=complet), complet)
