"""Export Home Assistant d'un PDL Tempo quand le calendrier Tempo local est vide (MED-286).

Aucune couleur connue : ni consommation ni coût ne partent, l'historique déjà dans Home Assistant reste,
et l'import différentiel rattrape tout dès que le calendrier est rempli.
"""

import json
from collections import deque
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import Base
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.tempo_day import TempoColor, TempoDay
from src.models.user import User
from src.services.exporters.home_assistant import HomeAssistantExporter

TEMPO, TEMPO_2, BASE, HC_HP = (f"9999999999999{n}" for n in range(1, 5))
OFFERS = {TEMPO: "TEMPO", TEMPO_2: "TEMPO", BASE: "BASE", HC_HP: "HC_HP"}
PREFIX = "med286"
FOREIGN = f"{PREFIX}:consumption_99999999999999_base"
PARIS = ZoneInfo("Europe/Paris")
FIRST = date(2026, 11, 1)
DAYS = tuple(FIRST + timedelta(days=n) for n in range(6))
CALENDAR = (FIRST - timedelta(days=1), *DAYS)
PRICES = {"blue_hc": 0.11, "blue_hp": 0.13, "white_hc": 0.17, "white_hp": 0.19, "red_hc": 0.23, "red_hp": 0.71}


class FakeRecorder:
    """Recorder en mémoire : lignes par série et identifiants reçus par recorder/clear_statistics."""

    def __init__(self):
        self.rows, self.cleared = {}, []

    @asynccontextmanager
    async def connect(self):
        replies, recorder = deque([{"type": "auth_required"}]), self

        class Socket:
            async def recv(self):
                return json.dumps(replies.popleft())

            async def send(self, raw):
                msg = json.loads(raw)
                if msg["type"] == "auth":
                    replies.append({"type": "auth_ok", "ha_version": "2026.11.0"})
                else:
                    replies.append({"type": "result", "id": msg["id"], "success": True, "result": recorder.handle(msg)})

        yield Socket()

    def handle(self, msg):
        match msg["type"]:
            case "recorder/list_statistic_ids":
                return [{"statistic_id": stat_id} for stat_id in self.rows]
            case "recorder/clear_statistics":
                self.cleared += msg["statistic_ids"]
                for stat_id in msg["statistic_ids"]:
                    self.rows.pop(stat_id, None)
            case "recorder/import_statistics":
                rows = self.rows.setdefault(msg["metadata"]["statistic_id"], {})
                for row in msg["stats"]:
                    rows[datetime.fromisoformat(row["start"]).astimezone(UTC)] = {"state": row["state"], "sum": row["sum"]}
            case "recorder/statistics_during_period":
                return self.statistics(msg)
            case _:
                raise AssertionError(f"Message HA inconnu : {msg['type']}")

    def statistics(self, msg):
        since, result = datetime.fromisoformat(msg["start_time"]), {}
        for stat_id in msg["statistic_ids"]:
            buckets = {}
            for start, row in sorted(self.rows.get(stat_id, {}).items()):
                if start >= since:
                    bucket = start.astimezone(PARIS).replace(day=1, hour=0) if msg["period"] == "month" else start
                    buckets[bucket] = {"start": int(bucket.timestamp() * 1000), "sum": row["sum"]}
            if buckets:
                result[stat_id] = list(buckets.values())
        return result


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'client.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            session.add(EnergyProvider(id="edf", name="EDF"))
            session.add(User(id="u", email="a@example.org", hashed_password="x", client_id="id", client_secret="x"))
            await session.flush()
            prices = {
                "TEMPO": {f"tempo_{tag}": price for tag, price in PRICES.items()},
                "BASE": {"base_price": 0.2},
                "HC_HP": {"hc_price": 0.15, "hp_price": 0.21},
            }
            for kind, grid in prices.items():
                fields = {"offer_type": kind, "power_kva": 6, "subscription_price": 10, **grid}
                session.add(EnergyOffer(id=kind, provider_id="edf", name=kind, **fields))
            await session.flush()
            for pdl, kind in OFFERS.items():
                fields = {"selected_offer_id": kind, "subscribed_power": 6, "has_consumption": True, "has_production": True}
                session.add(PDL(id=pdl, user_id="u", usage_point_id=pdl, **fields))
            await session.commit()
            yield session
    finally:
        await engine.dispose()


@pytest.fixture(params=["import_statistics", "import_statistics_with_progress"])
def importer(request, db, monkeypatch):
    async def run(recorder, *pdls, incremental=False):
        exporter = HomeAssistantExporter({"ha_url": "http://ha.invalid", "ha_token": "x", "statistic_id_prefix": PREFIX})
        monkeypatch.setattr(exporter, "_ws_connect", recorder.connect)
        monkeypatch.setattr(exporter, "_now", lambda: datetime(2026, 11, 10, tzinfo=PARIS))
        result = await getattr(exporter, request.param)(db, list(pdls or [TEMPO]), incremental=incremental, sync_delay_ms=0)
        assert result["success"] and not result["errors"], result
        return result

    return run


async def calendar(db):
    """Couleurs alternées, de la veille du premier relevé au dernier jour."""
    colors = tuple(TempoColor)
    for n, day in enumerate(CALENDAR):
        db.add(TempoDay(id=day.isoformat(), date=datetime.combine(day, time.min, tzinfo=UTC), color=colors[n % 3]))
    await db.commit()


async def forget_calendar(db):
    await db.execute(delete(TempoDay))
    await db.commit()


def curve(pdl, day):
    fields = {"usage_point_id": pdl, "date": day, "granularity": DataGranularity.DETAILED, "raw_data": {"p": "PT30M"}}
    return [
        ConsumptionData(**fields, interval_start=f"{hour:02d}:{minute:02d}", value=1000) for hour in range(24) for minute in (0, 30)
    ]


async def readings(db, days, *pdls, production=True):
    """Relevé quotidien, sauf le deuxième jour, en courbe de 30 minutes."""
    for pdl in pdls or [TEMPO]:
        for day in days:
            fields = {"usage_point_id": pdl, "date": day, "granularity": DataGranularity.DAILY}
            if day == DAYS[1]:
                db.add_all(curve(pdl, day))
            else:
                db.add(ConsumptionData(**fields, value=24000 * day.day))
            if production:
                db.add(ProductionData(**fields, value=12000))
    await db.commit()


def used(recorder, pdl=TEMPO):
    """Séries de consommation et de coût non vides d'un PDL, coût total compris."""
    prefixes = (f"{PREFIX}:consumption_{pdl}_", f"{PREFIX}:cost_{pdl}")
    return {stat_id: rows for stat_id, rows in recorder.rows.items() if stat_id.startswith(prefixes) and rows}


def production_of(recorder, pdl=TEMPO):
    return recorder.rows.get(f"{PREFIX}:production_{pdl}")


async def reference(importer, days, *pdls):
    """Import Complet au calendrier rempli sur un Home Assistant neuf : chaque heure, une seule fois, au bon prix."""
    full = FakeRecorder()
    await importer(full, *pdls)
    total = full.rows[f"{PREFIX}:cost_{TEMPO}"]
    first = datetime.combine(FIRST, time.min, tzinfo=PARIS).astimezone(UTC)
    hours = [first + timedelta(hours=h) for h in range(24 * days)]
    assert sorted(total) == hours
    assert sorted(h for tag in PRICES for h in full.rows[f"{PREFIX}:consumption_{TEMPO}_{tag}"]) == hours
    for tag, price in PRICES.items():
        kwh, cost = (full.rows[f"{PREFIX}:{kind}_{TEMPO}_{tag}"] for kind in ("consumption", "cost"))
        assert kwh and cost.keys() == kwh.keys()
        for hour, row in kwh.items():
            assert cost[hour]["state"] == total[hour]["state"] == pytest.approx(row["state"] * price, abs=0.0001)
    return full


@pytest.mark.parametrize("production", [True, False], ids=["producteur", "sans_production"])
async def test_calendrier_vide_puis_rempli(db, importer, production):
    """Rien n'est exporté sans couleur, puis le différentiel rend exactement l'import Complet de référence."""
    await readings(db, DAYS[:4], production=production)
    recorder = FakeRecorder()
    await importer(recorder)
    assert not used(recorder)
    assert len(production_of(recorder) or {}) == (96 if production else 0)
    await calendar(db)
    await readings(db, DAYS[4:], production=production)
    await importer(recorder, incremental=True)
    assert recorder.rows == (await reference(importer, 6)).rows


async def test_plusieurs_imports_au_calendrier_vide(db, importer):
    """Des différentiels répétés au calendrier vide n'écrivent toujours ni consommation ni coût."""
    recorder = FakeRecorder()
    for day in DAYS[:4]:
        await readings(db, [day])
        await importer(recorder, incremental=True)
        assert not used(recorder)
    await calendar(db)
    await importer(recorder, incremental=True)
    assert recorder.rows == (await reference(importer, 4)).rows


async def test_import_complet_au_calendrier_vide_garde_l_historique(db, importer):
    """Consommation et coûts du PDL Tempo restent, sa production et les autres PDL sont effacés comme avant."""
    pdls = (TEMPO, BASE)
    await calendar(db)
    await readings(db, DAYS[:4], *pdls)
    recorder = FakeRecorder()
    await importer(recorder, *pdls)
    history = deepcopy(used(recorder))
    assert len(history) == 13
    recorder.rows[FOREIGN] = {datetime(2026, 11, 1, tzinfo=UTC): {"state": 1, "sum": 1}}
    others = recorder.rows.keys() - history.keys()

    await forget_calendar(db)
    await readings(db, DAYS[4:5], *pdls)
    recorder.cleared.clear()
    await importer(recorder, *pdls)
    assert used(recorder) == history
    assert sorted(recorder.cleared) == sorted(others)
    assert FOREIGN not in recorder.rows
    assert len(production_of(recorder)) == len(production_of(recorder, BASE)) == 120

    await calendar(db)
    await readings(db, DAYS[5:], *pdls)
    await importer(recorder, *pdls, incremental=True)
    assert recorder.rows == (await reference(importer, 6, *pdls)).rows


async def test_differentiel_au_calendrier_vide_garde_l_historique(db, importer):
    """Calendrier vidé entre deux différentiels : rien ne s'ajoute, puis le retard est rattrapé."""
    await calendar(db)
    await readings(db, DAYS[:4])
    recorder = FakeRecorder()
    await importer(recorder)
    history = deepcopy(used(recorder))
    await forget_calendar(db)
    await readings(db, DAYS[4:5])
    await importer(recorder, incremental=True)
    assert used(recorder) == history
    assert len(production_of(recorder)) == 120
    await calendar(db)
    await readings(db, DAYS[5:])
    await importer(recorder, incremental=True)
    assert recorder.rows == (await reference(importer, 6)).rows


@pytest.mark.parametrize("incremental", [False, True], ids=["complet", "differentiel"])
async def test_avertissement_unique_par_pdl_tempo(db, importer, incremental):
    """Chaque PDL Tempo est signalé une fois, avec la marche à suivre ; le PDL Base ne l'est pas."""
    pdls = (TEMPO, BASE, TEMPO_2)
    await readings(db, DAYS[:3], *pdls)
    warnings = (await importer(FakeRecorder(), *pdls, incremental=incremental))["warnings"]
    assert [[pdl for pdl in pdls if pdl in warning] for warning in warnings] == [[TEMPO], [TEMPO_2]]
    for warning in warnings:
        for word in ("calendrier tempo", "vide", "conserv", "complet"):
            assert word in warning.lower()


@pytest.mark.parametrize("pdl,known", [(TEMPO, True), (HC_HP, False)], ids=["tempo_calendrier_rempli", "hc_hp_calendrier_vide"])
async def test_temoin_import_complet_efface_tout_le_prefixe(db, importer, pdl, known):
    """Calendrier rempli ou PDL hors Tempo : effacement entier, réécriture à l'identique, aucun avertissement."""
    if known:
        await calendar(db)
    await readings(db, DAYS[:3], pdl)
    recorder = FakeRecorder()
    await importer(recorder, pdl)
    before = deepcopy(recorder.rows)
    assert used(recorder, pdl) and production_of(recorder, pdl)
    recorder.rows[FOREIGN] = {datetime(2026, 11, 1, tzinfo=UTC): {"state": 1, "sum": 1}}
    recorder.cleared.clear()
    result = await importer(recorder, pdl)
    assert sorted(recorder.cleared) == sorted([*before, FOREIGN])
    assert recorder.rows == before
    assert result["warnings"] == []


@pytest.mark.parametrize("known", [False, True], ids=["calendrier_vide", "calendrier_rempli"])
async def test_cout_d_hier_du_capteur_mqtt(db, known):
    """Sans couleur connue, le coût d'hier est inconnu ; sinon il suit la veille jusqu'à 6 h, puis le jour."""
    if known:
        await calendar(db)
    db.add_all(curve(TEMPO, DAYS[1]))
    await db.commit()
    exporter = HomeAssistantExporter({"mqtt_broker": "broker.invalid"})
    result = await exporter._yesterday_tempo_cost(db, TEMPO, PRICES, DAYS[1])
    if not known:
        assert result is None
        return
    eve, today = (tuple(TempoColor)[n].value.lower() for n in (1, 2))
    cost, kwh = result
    assert kwh == {f"{eve}_hc": 6, f"{today}_hp": 16, f"{today}_hc": 2}
    assert cost == pytest.approx(sum(kwh[tag] * PRICES[tag] for tag in kwh), abs=0.005)


@pytest.mark.parametrize("before", ["BASE", "HC_HP"])
async def test_passage_en_tempo_au_calendrier_vide(db, importer, before):
    """L'ancien découpage reste jusqu'au calendrier ; l'import Complet demandé donne ensuite l'historique Tempo exact."""
    pdl = await db.get(PDL, TEMPO)
    pdl.selected_offer_id = before
    await readings(db, DAYS[:4])
    recorder = FakeRecorder()
    await importer(recorder)
    history = deepcopy(used(recorder))
    assert history

    pdl.selected_offer_id = "TEMPO"
    await readings(db, DAYS[4:5])
    await importer(recorder)
    assert used(recorder) == history

    await calendar(db)
    await readings(db, DAYS[5:])
    await importer(recorder, incremental=True)
    full = await reference(importer, 6)
    hours = {True: set(), False: set()}
    for stat_id, rows in used(recorder).items():
        if ":consumption_" in stat_id:
            hours[stat_id in history].update(rows)
    # Aucun trou ; seul le jour de reprise est dans les deux découpages (limite documentée du changement d'option)
    assert hours[True] | hours[False] == full.rows[f"{PREFIX}:cost_{TEMPO}"].keys()
    assert {h.astimezone(PARIS).date() for h in hours[True] & hours[False]} == {DAYS[3]}

    await importer(recorder)
    assert recorder.rows == full.rows


async def test_calendrier_rempli_pendant_l_import_complet(db, importer, monkeypatch):
    """Synchro des couleurs entre l'effacement et la lecture : l'historique épargné n'est pas réécrit par-dessus."""
    await readings(db, DAYS[:3])
    await calendar(db)
    recorder = FakeRecorder()
    await importer(recorder)
    history = deepcopy(used(recorder))
    await forget_calendar(db)
    await readings(db, DAYS[3:4])
    clear = HomeAssistantExporter._clear_for_full_import

    async def clear_then_sync(exporter, not_rewritten):
        result = await clear(exporter, not_rewritten)
        await calendar(db)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(HomeAssistantExporter, "_clear_for_full_import", clear_then_sync)
        (warning,) = (await importer(recorder))["warnings"]
    assert used(recorder) == history
    assert len(production_of(recorder)) == 96
    for word in ("calendrier", "conserv", "complet"):
        assert word in warning.lower()

    await importer(recorder, incremental=True)
    full = await reference(importer, 4)
    assert recorder.rows[f"{PREFIX}:cost_{TEMPO}"] == full.rows[f"{PREFIX}:cost_{TEMPO}"]
