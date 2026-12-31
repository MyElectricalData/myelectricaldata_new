"""Issue #302 : les routes de lecture écrivent aussi en base les points lus à la passerelle.

La page Consommation lit le quotidien via `/consumption/daily` et la courbe via `/detail` ou
`/detail/batch`. Seul `/detail/batch` écrivait ses points (MED-192) : un quotidien reçu de la
passerelle pour décembre restait absent de `ConsumptionData` et l'export Home Assistant ne pouvait
pas compléter les jours sans courbe (MED-277). Même chose pour les routes production.

Commande : `python -m pytest tests/unit/test_issue302_lectures_persistees.py`
"""

from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.adapters.enedis_format import build_measure
from src.models import Base
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.routers import enedis_client
from src.services import sync
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile

PRM = "99999999999991"
TODAY = date.today()


def j(n: int) -> date:
    """J-n (j(0) = aujourd'hui, fin de plage exclue)."""
    return TODAY - timedelta(days=n)


@pytest.fixture(autouse=True)
def _reset_daily_upsert_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "_daily_upsert_effective", None)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def mesure(start: str, end: str, granularite: DataGranularity, valeur: int, metier: str) -> dict[str, Any]:
    """Réponse passerelle Data Connect 2026 : un point par jour ou 48 points par jour."""
    points = []
    jour = date.fromisoformat(start)
    while jour < date.fromisoformat(end):
        if granularite == DataGranularity.DAILY:
            points.append({"v": str(valeur), "d": jour.isoformat()})
        else:
            points += [
                {"v": str(valeur), "d": f"{jour.isoformat()} {h:02d}:{m:02d}:00", "p": "PT30M"}
                for h in range(24)
                for m in (0, 30)
            ]
        jour += timedelta(days=1)
    return {
        "success": True,
        "data": build_measure(
            PRM,
            start,
            end,
            points,
            grandeur_metier=metier,
            grandeur_physique="EA" if granularite == DataGranularity.DAILY else "PA",
            unite="Wh" if granularite == DataGranularity.DAILY else "W",
            pas="P1D" if granularite == DataGranularity.DAILY else None,
        ),
    }


CAS = pytest.mark.parametrize(
    ("route", "modele", "methode", "granularite", "metier"),
    [
        (enedis_client.get_consumption_daily, ConsumptionData, "get_consumption_daily", DataGranularity.DAILY, "CONS"),
        (enedis_client.get_production_daily, ProductionData, "get_production_daily", DataGranularity.DAILY, "PROD"),
        (
            enedis_client.get_consumption_detail,
            ConsumptionData,
            "get_consumption_detail",
            DataGranularity.DETAILED,
            "CONS",
        ),
        (
            enedis_client.get_production_detail,
            ProductionData,
            "get_production_detail",
            DataGranularity.DETAILED,
            "PROD",
        ),
    ],
    ids=["conso-jour", "prod-jour", "conso-courbe", "prod-courbe"],
)


def fake_adapter(monkeypatch: pytest.MonkeyPatch, granularite: DataGranularity, metier: str):
    etat = MagicMock(valeur=7200 if granularite == DataGranularity.DAILY else 300, metier=metier)

    async def lire(usage_point_id, start, end, use_cache=True):
        return mesure(start, end, granularite, etat.valeur, etat.metier)

    appels = AsyncMock(side_effect=lire)
    adaptateur = MagicMock(
        get_consumption_daily=appels,
        get_production_daily=appels,
        get_consumption_detail=appels,
        get_production_detail=appels,
    )
    monkeypatch.setattr(enedis_client, "get_med_adapter", lambda: adaptateur)
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", AsyncMock(return_value=True))
    monkeypatch.setattr(enedis_client, "get_activation_date", AsyncMock(return_value=None))
    monkeypatch.setattr(enedis_client, "_detail_chunk_backoff", {})
    return etat, appels


async def appeler(route, db, start: date, end: date, use_cache: bool = True):
    return await route(
        usage_point_id=PRM,
        start=start.isoformat(),
        end=end.isoformat(),
        use_cache=use_cache,
        current_user=MagicMock(),
        db=db,
    )


async def lignes(db: AsyncSession, modele: type[ConsumptionData | ProductionData], granularite: DataGranularity):
    resultat = await db.execute(
        select(modele)
        .where(modele.usage_point_id == PRM, modele.granularity == granularite)
        .order_by(modele.date, modele.interval_start)
    )
    return list(resultat.scalars().all())


@CAS
async def test_route_de_lecture_ecrit_les_points_en_base(db, monkeypatch, route, modele, methode, granularite, metier):
    etat, _ = fake_adapter(monkeypatch, granularite, metier)

    reponse = await appeler(route, db, j(5), j(0))

    assert reponse.success, reponse.error
    points = reponse.data["grandeur"][0]["points"]
    attendu = 5 if granularite == DataGranularity.DAILY else 5 * 48
    assert len(points) == attendu, "la réponse de la route ne change pas"
    rows = await lignes(db, modele, granularite)
    assert len(rows) == attendu
    assert {r.date for r in rows} == {j(n) for n in range(1, 6)}
    assert {r.value for r in rows} == {etat.valeur}
    if granularite == DataGranularity.DAILY:
        assert {r.interval_start for r in rows} == {None}
    else:
        assert {r.interval_start for r in rows} == {f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)}


@CAS
async def test_la_lecture_suivante_est_servie_par_la_base(db, monkeypatch, route, modele, methode, granularite, metier):
    _, appels = fake_adapter(monkeypatch, granularite, metier)
    await appeler(route, db, j(5), j(0))
    avant = appels.await_count

    reponse = await appeler(route, db, j(5), j(0))

    assert appels.await_count == avant, "plus aucun trou : la passerelle n'est pas rappelée"
    assert reponse.data["_from_local_cache"] is True


@CAS
async def test_relecture_forcee_met_a_jour_sans_doublon(db, monkeypatch, route, modele, methode, granularite, metier):
    etat, _ = fake_adapter(monkeypatch, granularite, metier)
    await appeler(route, db, j(3), j(0))

    etat.valeur = 18000 if granularite == DataGranularity.DAILY else 450
    await appeler(route, db, j(3), j(0), use_cache=False)

    rows = await lignes(db, modele, granularite)
    attendu = 3 if granularite == DataGranularity.DAILY else 3 * 48
    assert len(rows) == attendu, "upsert sur la clé naturelle : aucun doublon"
    assert {r.value for r in rows} == {etat.valeur}


@pytest.mark.parametrize(
    ("aujourdhui", "heures"),
    [(date(2026, 6, 15), 120), (date(2026, 3, 31), 119), (date(2026, 10, 27), 121)],
    ids=["ordinaire", "heure-d-ete", "heure-d-hiver"],
)
async def test_cas_302_le_quotidien_lu_par_la_page_alimente_l_export_ha(db, monkeypatch, aujourdhui, heures):
    """Le quotidien lu par `/consumption/daily`, sans courbe, doit alimenter le panneau Énergie de Home Assistant."""
    monkeypatch.setattr(f"{__name__}.TODAY", aujourdhui)
    monkeypatch.setattr(enedis_client, "_within_gateway_window", lambda plages, _: plages)
    fake_adapter(monkeypatch, DataGranularity.DAILY, "CONS")
    reponse = await appeler(enedis_client.get_consumption_daily, db, j(5), j(0))
    assert reponse.success, reponse.error

    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("BASE"), None, None))  # type: ignore[method-assign]

    stats = await exporter._get_consumption_statistics_by_tariff(db, PRM)

    serie = stats.get("base", [])
    assert len(serie) == heures, "une statistique par heure de Paris"
    assert sum(point["state"] for point in serie) == pytest.approx(5 * 7.2, abs=0.005)  # états arrondis au Wh
