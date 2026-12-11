"""MED-195, issue #261 : journée Tempo à 6 h et prix courant Home Assistant."""

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src import scheduler as scheduler_module
from src.config import settings
from src.models.base import Base
from src.models.client_mode import ExportType
from src.models.tempo_day import TempoColor, TempoDay
from src.services.exporters import home_assistant as ha
from src.services.exporters.home_assistant import HomeAssistantExporter

PARIS = ZoneInfo("Europe/Paris")
PRICES = {"blue_hc": 0.11, "blue_hp": 0.12, "white_hc": 0.21,
          "white_hp": 0.22, "red_hc": 0.31, "red_hp": 0.32}
PREFIX = "homeassistant/sensor/myelectricaldata_"


@pytest.mark.parametrize("heure,jour,periode", [
    ("2026-12-11T05:59", "2026-12-10", "HC"),
    ("2026-12-11T06:00", "2026-12-11", "HP"),
    ("2026-12-11T21:59", "2026-12-11", "HP"),
    ("2026-12-11T22:00", "2026-12-11", "HC"),
    ("2026-12-11T23:59", "2026-12-11", "HC"),
    ("2026-12-11T00:00", "2026-12-10", "HC"),
])
@pytest.mark.parametrize("aware", [False, True])
def test_jour_et_periode_paris(heure, jour, periode, aware):
    now = datetime.fromisoformat(heure).replace(tzinfo=PARIS if aware else None)
    assert ha.tempo_day_at(now) == date.fromisoformat(jour)
    assert ha.tempo_period_at(now) == periode


@pytest.mark.parametrize("heure,jour,periode", [
    ("2026-12-11T05:30", "2026-12-11", "HP"),
    ("2026-12-11T04:59", "2026-12-10", "HC"),
    ("2026-07-01T04:00", "2026-07-01", "HP"),
    ("2026-07-01T03:59", "2026-06-30", "HC"),
    ("2027-03-28T03:30", "2027-03-27", "HC"),
    ("2027-03-28T04:00", "2027-03-28", "HP"),
    ("2026-10-25T04:59", "2026-10-24", "HC"),
    ("2026-10-25T05:00", "2026-10-25", "HP"),
])
def test_jour_et_periode_utc_et_changements_heure(heure, jour, periode):
    now = datetime.fromisoformat(heure).replace(tzinfo=UTC)
    assert ha.tempo_day_at(now) == date.fromisoformat(jour)
    assert ha.tempo_period_at(now) == periode


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[TempoDay.__table__]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def jours(db):
    for jour, couleur in [(10, TempoColor.RED), (11, TempoColor.BLUE), (12, TempoColor.WHITE)]:
        instant = datetime(2026, 12, jour)
        db.add(TempoDay(id=instant.date().isoformat(), date=instant, color=couleur))
    await db.commit()


def exporter(monkeypatch, config=None):
    instance = HomeAssistantExporter({"mqtt_broker": "mqtt.local", **(config or {})})
    monkeypatch.setattr(instance, "_get_tempo_prices", AsyncMock(return_value=(
        PRICES, {"source": "selected_offer", "offer_name": "Tempo test"})))
    return instance


def publications(client):
    return {c.args[0]: (c.kwargs.get("payload"), c.kwargs.get("retain"))
            for c in client.publish.await_args_list}


def payload(pub, entity, kind="state"):
    return pub[f"{PREFIX}{entity}/{kind}"][0]


def attrs(pub, entity):
    return json.loads(payload(pub, entity, "attributes"))


@pytest.mark.parametrize("heure,jour,today,tomorrow,prix,period", [
    ("05:59", "2026-12-10", "RED", "BLUE", "0.31", "HC"),
    ("06:00", "2026-12-11", "BLUE", "WHITE", "0.12", "HP"),
    ("21:59", "2026-12-11", "BLUE", "WHITE", "0.12", "HP"),
    ("22:00", "2026-12-11", "BLUE", "WHITE", "0.11", "HC"),
])
async def test_export_couleurs_prix_et_discovery(db, jours, monkeypatch, heure, jour, today, tomorrow, prix, period):
    client = SimpleNamespace(publish=AsyncMock())
    exp = exporter(monkeypatch)
    now = datetime.fromisoformat(f"2026-12-11T{heure}").replace(tzinfo=PARIS)
    assert await exp._export_tempo(client, db, ["A"], now=now) == 13
    pub = publications(client)
    assert payload(pub, "rte/tempo_today") == today
    assert attrs(pub, "rte/tempo_today")["date"] == jour
    assert payload(pub, "rte/tempo_tomorrow") == tomorrow
    assert attrs(pub, "rte/tempo_tomorrow")["date"] == (date.fromisoformat(jour) + timedelta(days=1)).isoformat()
    assert payload(pub, "edf/tempo_color_current") == today
    assert payload(pub, "edf/tempo_info") == prix
    assert payload(pub, "edf/tempo_info") == payload(pub, f"edf/tempo_price_{today.lower()}_{period.lower()}")
    info = attrs(pub, "edf/tempo_info")
    assert (info["color"], info["period"], info["tempo_day"]) == (today, period, jour)
    assert {"today", "tomorrow", "season_start", "season_end", "days_blue", "days_white", "days_red", "days_blue_detail", "days_white_detail", "days_red_detail"} <= info.keys()
    discovery = json.loads(payload(pub, "edf/tempo_info", "config"))
    color_config = json.loads(payload(pub, "edf/tempo_color_current", "config"))
    assert discovery["unit_of_meas"] == "EUR/kWh"
    assert "stat_cla" not in discovery
    assert discovery["uniq_id"] == "myelectricaldata_tempo_info"
    assert color_config["uniq_id"] == "myelectricaldata_tempo_color_current"
    assert "unit_of_meas" not in color_config
    assert color_config["device"] == discovery["device"]
    exp._get_tempo_prices.assert_awaited_once_with(db, ["A"])


@pytest.mark.parametrize("heure,used,reserved", [(5, 0, 1), (6, 1, 0)])
async def test_decompte_sur_journee_tempo(db, jours, monkeypatch, heure, used, reserved):
    client = SimpleNamespace(publish=AsyncMock())
    await exporter(monkeypatch)._export_tempo(client, db, now=datetime(2026, 12, 11, heure, tzinfo=PARIS))
    details = attrs(publications(client), "edf/tempo_days_red")
    assert (details["used"], details["reserved_known_days"]) == (used, reserved)


@pytest.mark.parametrize("now,debut,fin", [
    (datetime(2027, 9, 1, 5, tzinfo=PARIS), "2026-09-01", "2027-08-31"),
    (datetime(2027, 9, 1, 6, tzinfo=PARIS), "2027-09-01", "2028-08-31"),
    (datetime(2027, 8, 31, 5, tzinfo=PARIS), "2026-09-01", "2027-08-31"),
])
async def test_saison_sur_journee_tempo(db, monkeypatch, now, debut, fin):
    client = SimpleNamespace(publish=AsyncMock())
    await exporter(monkeypatch)._export_tempo(client, db, now=now)
    details = attrs(publications(client), "edf/tempo_days_blue")
    assert (details["season_start"], details["season_end"]) == (debut, fin)


async def test_couleur_inconnue_nefface_pas_etats(db, monkeypatch):
    client = SimpleNamespace(publish=AsyncMock())
    await exporter(monkeypatch)._export_tempo(client, db, now=datetime(2026, 12, 11, 12, tzinfo=PARIS))
    pub = publications(client)
    for entity in ("edf/tempo_info", "edf/tempo_color_current"):
        assert pub[f"{PREFIX}{entity}/state"] == ("None", True)
    assert payload(pub, "rte/tempo_today") == "Inconnu"


async def test_groupes_et_retrait_couleur(db, jours, monkeypatch):
    client = SimpleNamespace(publish=AsyncMock())
    now = datetime(2026, 12, 11, 12, tzinfo=PARIS)
    assert await exporter(monkeypatch)._export_tempo_groups(client, db, ["A"], now=now) == 13
    client = SimpleNamespace(publish=AsyncMock())
    await exporter(monkeypatch, {"export_edf_tempo": False})._export_tempo_groups(client, db, ["A"], now=now)
    assert publications(client)[f"{PREFIX}edf/tempo_color_current/config"] == (b"", True)
    assert "edf/tempo_color_current" in ha.OPTIONAL_SENSOR_GROUPS["export_edf_tempo"]


def test_noms_couleur_courante():
    assert ha.ENTITY_NAMES["fr"]["tempo_color_current"] == "Couleur en cours"
    assert ha.ENTITY_NAMES["en"]["tempo_color_current"] == "Current Color"


async def test_run_tempo_export_transmet_now(monkeypatch, db):
    exp = exporter(monkeypatch)
    client = SimpleNamespace(publish=AsyncMock())
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=client)
    context.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(exp, "_get_mqtt_client", AsyncMock(return_value=context))
    groups = AsyncMock(return_value=13)
    monkeypatch.setattr(exp, "_export_tempo_groups", groups)
    now = datetime(2026, 12, 11, 6, tzinfo=PARIS)
    assert await exp.run_tempo_export(db, ["A"], now=now) == 13
    groups.assert_awaited_once_with(client, db, ["A"], now=now)


async def test_run_tempo_export_mqtt_desactive(monkeypatch, db):
    exp = HomeAssistantExporter({"mqtt_enabled": False, "mqtt_broker": "x"})
    connexion = AsyncMock()
    monkeypatch.setattr(exp, "_get_mqtt_client", connexion)
    assert await exp.run_tempo_export(db, ["A"]) == 0
    connexion.assert_not_awaited()


async def test_cron_limites_tempo(monkeypatch):
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    async def sans_effet(*args, **kwargs):
        pass
    for nom in ("_run_sync", "_run_tempo_sync", "_run_zen_flex_sync", "_run_ecowatt_sync",
                "_run_ecowatt_sync_if_incomplete", "_run_consumption_france_sync",
                "_run_generation_forecast_sync", "_run_scheduled_exports", "_run_tempo_boundary_exports"):
        monkeypatch.setattr(scheduler_module.SyncScheduler, nom, sans_effet, raising=False)
    scheduler = scheduler_module.SyncScheduler()
    scheduler.start()
    try:
        job = scheduler._scheduler.get_job("export_tempo_boundaries")
        assert job is not None
        assert job.func == scheduler._run_tempo_boundary_exports
        assert job.trigger.jitter is None
        for debut, attendu in [
            (datetime(2026, 12, 11, 5, tzinfo=PARIS), datetime(2026, 12, 11, 6, tzinfo=PARIS)),
            (datetime(2026, 12, 11, 6, 0, 1, tzinfo=PARIS), datetime(2026, 12, 11, 22, tzinfo=PARIS)),
            (datetime(2026, 12, 11, 22, 0, 1, tzinfo=PARIS), datetime(2026, 12, 12, 6, tzinfo=PARIS)),
            (datetime(2027, 3, 28, 1, tzinfo=PARIS), datetime(2027, 3, 28, 6, tzinfo=PARIS)),
        ]:
            assert job.trigger.get_next_fire_time(None, debut).astimezone(UTC) == attendu.astimezone(UTC)
    finally:
        scheduler.stop()


async def test_exports_limites_filtrage_et_exception(monkeypatch, caplog):
    def config(kind, options, ids):
        return SimpleNamespace(name=f"{kind.value} {ids}", export_type=kind, config=options, usage_point_ids=ids, is_enabled=True)
    configs = [config(ExportType.HOME_ASSISTANT, {}, ["A"]),
               config(ExportType.HOME_ASSISTANT, {"export_rte_tempo": False, "export_edf_tempo": False}, []),
               config(ExportType.HOME_ASSISTANT, {"mqtt_enabled": False}, []),
               config(ExportType.VICTORIAMETRICS, {}, []),
               config(ExportType.HOME_ASSISTANT, {}, ["B"])]
    db = MagicMock()
    db.execute = AsyncMock(return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: configs)))
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=db)
    context.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("src.models.database.async_session_maker", lambda: context)
    run = AsyncMock(side_effect=[RuntimeError("erreur tempo"), 13])
    monkeypatch.setattr(HomeAssistantExporter, "run_tempo_export", run, raising=False)
    await scheduler_module.SyncScheduler()._run_tempo_boundary_exports()
    assert run.await_args_list == [call(db, ["A"]), call(db, ["B"])]
    assert "erreur tempo" in caplog.text


async def test_borne_tempo_rattrapee_au_demarrage(monkeypatch):
    """Revue Codex : une borne de 6 h ou 22 h manquée pendant un arrêt (jobstore en mémoire, export
    manuel) laisserait l'état de la veille jusqu'à la borne suivante : premier passage peu après le démarrage."""
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    async def sans_effet(*args, **kwargs):
        pass
    for nom in ("_run_sync", "_run_tempo_sync", "_run_zen_flex_sync", "_run_ecowatt_sync",
                "_run_ecowatt_sync_if_incomplete", "_run_consumption_france_sync",
                "_run_generation_forecast_sync", "_run_scheduled_exports", "_run_tempo_boundary_exports"):
        monkeypatch.setattr(scheduler_module.SyncScheduler, nom, sans_effet, raising=False)
    avant = datetime.now(UTC)
    scheduler = scheduler_module.SyncScheduler()
    scheduler.start()
    try:
        job = scheduler._scheduler.get_job("export_tempo_boundaries")
        delai = scheduler_module.TEMPO_BOUNDARY_STARTUP_DELAY_SECONDS
        assert avant < job.next_run_time <= datetime.now(UTC) + timedelta(seconds=delai)
    finally:
        scheduler.stop()


async def test_exports_tempo_concurrents_serialises(monkeypatch):
    """Revue Codex : un export commencé juste avant 6 h ou 22 h ne doit pas publier ses valeurs pendant
    l'export de la borne, puis les écraser. Sous le verrou, `now` est lu par le dernier entré."""
    import asyncio

    trace = []

    async def faux_export(self, client, db, usage_point_ids=None, rte=True, edf=True, now=None):
        trace.append("debut")
        await asyncio.sleep(0.01)
        trace.append("fin")
        return 1

    monkeypatch.setattr(HomeAssistantExporter, "_export_tempo", faux_export)
    totaux = await asyncio.gather(HomeAssistantExporter({})._export_tempo_groups(None, None),
                                  HomeAssistantExporter({})._export_tempo_groups(None, None))
    assert totaux == [1, 1]
    assert trace == ["debut", "fin", "debut", "fin"]
