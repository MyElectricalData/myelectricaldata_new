"""MED-233 : historique initial, curseur par série, lots et rattrapage VictoriaMetrics."""
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import User
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity, MaxPowerData, ProductionData
from src.models.energy_provider import EnergyOffer
from src.models.pdl import PDL
from src.models.tempo_day import TempoDay
from src.services import statistics
from src.services.exporters import victoriametrics as vm

PDL1, PDL2 = "12345678901234", "22345678901234"
NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)
OLD = datetime(2026, 1, 1, tzinfo=UTC)


class DateFigee(date):
    @classmethod
    def today(cls):
        return date(2026, 12, 4)


class DateHeureFigee(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 4, 12, tzinfo=tz)


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(vm, "date", DateFigee)
    monkeypatch.setattr(vm, "datetime", DateHeureFigee)
    monkeypatch.setattr(statistics, "date", DateFigee)


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for table in (User.__table__, PDL.__table__, EnergyOffer.__table__, ContractData.__table__, TempoDay.__table__,
                      ConsumptionData.__table__, ProductionData.__table__, MaxPowerData.__table__):
            await conn.run_sync(table.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        user = User(email="local@example.test", hashed_password="x", client_id="local", client_secret="x")
        session.add(user)
        await session.flush()
        session.add_all([PDL(usage_point_id=p, user_id=user.id, has_production=True) for p in (PDL1, PDL2)])
        for model in (ConsumptionData, ProductionData):
            for day in (date(2023, 10, 1), date(2026, 12, 3)):
                session.add(model(usage_point_id=PDL1, date=day, granularity=DataGranularity.DAILY,
                                  value=100, updated_at=OLD))
            for day in (date(2024, 1, 1), date(2026, 12, 3)):
                session.add(model(usage_point_id=PDL1, date=day, granularity=DataGranularity.DETAILED,
                                  interval_start="00:00", value=50, updated_at=OLD))
        await session.commit()
        yield session
    await engine.dispose()


@pytest.fixture
def http_simule(monkeypatch):
    client_reel = httpx.AsyncClient
    appels = {"lots": [], "clients": 0, "echec": None, "reseau": False}

    def handler(request):
        appels["lots"].append(request.content.decode().splitlines())
        if len(appels["lots"]) == appels["echec"]:
            if appels["reseau"]:
                raise httpx.ConnectError("réseau indisponible", request=request)
            return httpx.Response(500)
        return httpx.Response(204)

    def fabrique(*args, **kwargs):
        appels["clients"] += 1
        return client_reel(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(vm.httpx, "AsyncClient", fabrique)
    return appels


def exporteur(**config):
    return vm.VictoriaMetricsExporter({"url": "http://vm.test", "export_ecowatt": False, **config})


def lignes_brutes(appels):
    result = []
    for line in sum(appels["lots"], []):
        head, _, timestamp = line.split(" ")
        measurement, *tags = head.split(",")
        if measurement in ("electricity_consumption", "electricity_production"):
            tags = dict(tag.split("=", 1) for tag in tags)
            result.append((measurement, tags["granularity"], tags["usage_point_id"], int(timestamp)))
    return result


def etat(series=None):
    return {"cursor": (NOW - timedelta(minutes=5)).isoformat(), "series": series or [
        f"{PDL1}:{direction}:{granularity}" for direction in ("consumption", "production")
        for granularity in ("daily", "detailed")]}


async def test_premier_passage_exporte_tout_historique_et_etat(db, http_simule):
    resultat = await exporteur(export_consumption=False, export_production=False).run_full_export(
        db, [PDL1], export_consumption=True, export_production=True, export_detailed=True, export_state=None)
    brut = lignes_brutes(http_simule)
    assert len(brut) == 8
    assert {(m, g) for m, g, _, _ in brut} == {(f"electricity_{d}", g) for d in ("consumption", "production") for g in ("daily", "detailed")}
    assert min(t for _, _, _, t in brut) < int(datetime(2024, 1, 1, tzinfo=UTC).timestamp() * 1e9)
    assert resultat["export_state"]["series"] == sorted(etat()["series"])
    assert datetime.fromisoformat(resultat["export_state"]["cursor"]) == NOW - timedelta(minutes=5)


async def test_second_passage_sans_changement_n_envoie_aucun_brut(db, http_simule):
    exp = exporteur()
    premier = await exp.run_full_export(db, [PDL1], export_state=None)
    http_simule["lots"].clear()
    second = await exp.run_full_export(db, [PDL1], export_state=premier["export_state"])
    assert lignes_brutes(http_simule) == []
    assert second["stats"] > 0


async def test_releve_modifie_et_vieux_jour_ajoute_sont_renvoyes(db, http_simule):
    from sqlalchemy import select
    ancien = (await db.execute(select(ConsumptionData).where(ConsumptionData.date == date(2023, 10, 1)))).scalar_one()
    ancien.value = 200
    ancien.updated_at = NOW
    db.add(ConsumptionData(usage_point_id=PDL1, date=date(2022, 1, 1), granularity=DataGranularity.DAILY,
                           value=300, updated_at=NOW))
    await db.commit()
    await exporteur().run_full_export(db, [PDL1], export_state=etat())
    brut = lignes_brutes(http_simule)
    assert len(brut) == 2
    assert all(m == "electricity_consumption" and g == "daily" for m, g, _, _ in brut)
    assert len({t for _, _, _, t in brut}) == 2


async def test_nouvelles_series_exportent_leur_historique(db, http_simule):
    db.add(ConsumptionData(usage_point_id=PDL2, date=date(2022, 1, 1), granularity=DataGranularity.DAILY,
                           value=100, updated_at=OLD))
    await db.commit()
    ancien = etat([f"{PDL1}:consumption:daily", f"{PDL1}:production:daily"])
    resultat = await exporteur().run_full_export(db, [PDL1, PDL2], export_detailed=True, export_state=ancien)
    brut = lignes_brutes(http_simule)
    assert len(brut) == 5
    assert sum(p == PDL1 and g == "detailed" for _, g, p, _ in brut) == 4
    assert sum(p == PDL2 for _, _, p, _ in brut) == 1
    assert f"{PDL2}:consumption:daily" in resultat["export_state"]["series"]


@pytest.mark.parametrize("conso,courbe", [(True, False), (False, True)])
async def test_cases_des_colonnes_filtrent_le_brut(db, http_simule, conso, courbe):
    await exporteur().run_full_export(db, [PDL1], export_consumption=conso, export_production=True,
                                     export_detailed=courbe, export_state=None)
    brut = lignes_brutes(http_simule)
    assert brut
    assert conso or all(m != "electricity_consumption" for m, _, _, _ in brut)
    assert courbe or all(g != "detailed" for _, g, _, _ in brut)


async def test_lots_de_5000_client_unique_et_pauses(db, http_simule, monkeypatch):
    pause = AsyncMock()
    monkeypatch.setattr(vm, "_sleep", pause, raising=False)
    assert vm.BATCH_SIZE == 5000
    assert vm.BATCH_PAUSE_SECONDS == 0.25
    assert vm.CURSOR_MARGIN == timedelta(minutes=5)
    db.add_all([ConsumptionData(usage_point_id=PDL2, date=date(1990, 1, 1) + timedelta(days=i),
                                granularity=DataGranularity.DAILY, value=1, updated_at=OLD)
                for i in range(12001)])
    await db.commit()
    resultat = await exporteur(export_stats=False, export_tempo=False).run_full_export(
        db, [PDL2], export_consumption=True, export_production=False, export_detailed=False, export_state=None)
    assert len(lignes_brutes(http_simule)) == 12001
    assert [len(lot) for lot in http_simule["lots"]] == [5000, 5000, 2001]
    assert resultat["batches"] == 3
    assert http_simule["clients"] == 1
    assert pause.await_args_list == [((0.25,), {}), ((0.25,), {})]


@pytest.mark.parametrize("existant,reseau", [(True, False), (False, False), (True, True)])
async def test_echec_lot_preserve_etat_initial(db, http_simule, existant, reseau):
    initial = etat() if existant else None
    http_simule.update(echec=1, reseau=reseau)
    resultat = await exporteur().run_full_export(db, [PDL1], export_state=initial)
    assert resultat["errors"]
    assert resultat["export_state"] == initial


async def test_backfill_borne_exporte_brut_sans_curseur_ni_statistiques(db, http_simule):
    resultat = await exporteur().run_backfill(db, [PDL1], start=date(2023, 10, 1), end=date(2024, 1, 1),
                                               export_consumption=True, export_production=True, export_detailed=True)
    brut = lignes_brutes(http_simule)
    assert len(brut) == 4
    assert all(date(2023, 10, 1) <= datetime.fromtimestamp(t / 1e9).date() <= date(2024, 1, 1)
               for _, _, _, t in brut)
    assert len(sum(http_simule["lots"], [])) == len(brut)
    assert "export_state" not in resultat
    assert resultat["consumption"] == 2 and resultat["production"] == 2
    assert resultat["batches"] == len(http_simule["lots"]) and resultat["errors"] == []
