"""Reprise des statistiques du panneau Énergie avec l'offre EDF Zen Flex."""

import json
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import Base
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.tempo_day import TempoColor, TempoDay
from src.models.user import User
from src.models.zen_flex_day import ZenFlexDay, ZenFlexDayType
from src.services.exporters.home_assistant import HomeAssistantExporter

PDL_ID = "99999999999991"
PREFIX = "med285"
PARIS = ZoneInfo("Europe/Paris")
FIRST = date(2026, 11, 1)
DAYS = tuple(FIRST + timedelta(days=n) for n in range(9))
TYPES = (ZenFlexDayType.ECO, ZenFlexDayType.SOBRIETE, ZenFlexDayType.BONUS)
PRICES = {"eco_hc": 0.11, "eco_hp": 0.22, "sobriete_hc": 0.33, "sobriete_hp": 0.55, "bonus_hc": 0.11, "bonus_hp": 0.22}
PERIODS = ("hc", "hp")
CATEGORIES = ("consumption", "cost")
TOTAL = f"{PREFIX}:cost_{PDL_ID}"
PRODUCTION = f"{PREFIX}:production_{PDL_ID}"


class FakeRecorder:
    def __init__(self):
        self.rows = {}
        self.metadata = {}

    @asynccontextmanager
    async def connect(self):
        replies = deque([{"type": "auth_required", "ha_version": "2026.11.0"}])
        recorder = self

        class Socket:
            async def recv(self):
                return json.dumps(replies.popleft())

            async def send(self, raw):
                msg = json.loads(raw)
                if msg["type"] == "auth":
                    assert msg["access_token"] == "jeton"
                    replies.append({"type": "auth_ok", "ha_version": "2026.11.0"})
                else:
                    result = recorder.handle(msg)
                    replies.append({"type": "result", "id": msg["id"], "success": True, "result": result})

        yield Socket()

    def handle(self, msg):
        match msg["type"]:
            case "recorder/list_statistic_ids":
                return list(self.metadata.values())
            case "recorder/clear_statistics":
                for stat_id in msg["statistic_ids"]:
                    self.rows.pop(stat_id, None)
                    self.metadata.pop(stat_id, None)
            case "recorder/import_statistics":
                meta = msg["metadata"]
                stat_id = meta["statistic_id"]
                self.metadata[stat_id] = meta
                rows = self.rows.setdefault(stat_id, {})
                for row in msg["stats"]:
                    start = datetime.fromisoformat(row["start"]).astimezone(UTC)
                    rows[start] = {"state": row["state"], "sum": row["sum"]}
            case "recorder/statistics_during_period":
                return self.statistics(msg)
            case _:
                raise AssertionError(f"Message HA inconnu : {msg['type']}")

    def statistics(self, msg):
        since = datetime.fromisoformat(msg["start_time"])
        period = msg["period"]
        assert period in ("hour", "month")
        result = {}
        for stat_id in msg["statistic_ids"]:
            buckets = {}
            for start, row in sorted(self.rows.get(stat_id, {}).items()):
                if start < since:
                    continue
                bucket = start
                if period == "month":
                    bucket = start.astimezone(PARIS).replace(day=1, hour=0)
                buckets[bucket] = {"start": int(bucket.timestamp() * 1000), "sum": row["sum"]}
                # Sans `types`, le vrai HA rend aussi la valeur de l'heure
                if "state" in msg.get("types", ("state",)):
                    buckets[bucket]["state"] = row["state"]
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
            session.add_all(
                [
                    EnergyProvider(id="edf", name="EDF"),
                    User(id="client", email="a@example.org", hashed_password="test", client_id="id", client_secret="x"),
                ]
            )
            await session.flush()
            session.add(
                EnergyOffer(
                    id="zen",
                    provider_id="edf",
                    name="Zen Flex",
                    offer_type="ZEN_FLEX",
                    power_kva=6,
                    subscription_price=10,
                    hc_price_summer=0.11,
                    hp_price_summer=0.22,
                    hc_price_winter=0.33,
                    hp_price_winter=0.55,
                )
            )
            await session.flush()
            session.add(
                PDL(
                    id="pdl",
                    user_id="client",
                    usage_point_id=PDL_ID,
                    selected_offer_id="zen",
                    subscribed_power=6,
                    has_consumption=True,
                    has_production=False,
                )
            )
            await session.commit()
            yield session
    finally:
        await engine.dispose()


@pytest.fixture(params=["import_statistics", "import_statistics_with_progress"])
def importer(request, db, monkeypatch):
    async def run(recorder, *, split=True, incremental=False):
        exporter = HomeAssistantExporter(
            {
                "ha_url": "http://ha.invalid",
                "ha_token": "jeton",
                "statistic_id_prefix": PREFIX,
                "energy_zen_flex_day_types": split,
            }
        )
        monkeypatch.setattr(exporter, "_ws_connect", recorder.connect)
        monkeypatch.setattr(exporter, "_now", lambda: datetime(2026, 11, 10, tzinfo=PARIS))
        read_since, run.since = exporter._incremental_since, []

        async def spy(*args, **kwargs):
            run.since.append(await read_since(*args, **kwargs))
            return run.since[-1]

        monkeypatch.setattr(exporter, "_incremental_since", spy)
        result = await getattr(exporter, request.param)(db, [PDL_ID], incremental=incremental, sync_delay_ms=0)
        assert result["success"] and not result["errors"], result
        return result

    return run


def day_index(day):
    return (day - FIRST).days % 3


async def calendar(db, days):
    db.add_all([ZenFlexDay(id=day.isoformat(), date=day, day_type=TYPES[day_index(day)]) for day in days])
    await db.commit()


async def readings(db, days, *, production=False):
    if production:
        pdl = await db.get(PDL, "pdl")
        pdl.has_production = True
    for day in days:
        fields = {"usage_point_id": PDL_ID, "date": day, "granularity": DataGranularity.DAILY}
        db.add(ConsumptionData(**fields, value=24000 * (1 + day_index(day))))
        if production:
            db.add(ProductionData(**fields, value=12000))
    await db.commit()


def series(recorder, category, tags=PRICES):
    return {tag: recorder.rows[f"{PREFIX}:{category}_{PDL_ID}_{tag}"] for tag in tags}


def hourly(series_by_tag):
    totals = defaultdict(float)
    for rows in series_by_tag.values():
        for start, row in rows.items():
            totals[start] += row["state"]
    return dict(totals)


def midnight(day):
    return datetime.combine(day, time.min, tzinfo=PARIS).astimezone(UTC)


async def test_import_complet_six_series_equivalentes_a_hc_hp(db, importer):
    """Chaque heure garde ses kWh et son coût au tarif du jour."""
    await readings(db, DAYS[:3])
    await calendar(db, DAYS[:3])
    split, classic = FakeRecorder(), FakeRecorder()
    await importer(split)
    await importer(classic, split=False)
    for category in CATEGORIES:
        totals = hourly(series(split, category))
        assert len(totals) == 72
        assert totals == pytest.approx(hourly(series(classic, category, PERIODS)), abs=0.0001)
    for day in DAYS[:3]:
        for hour in range(24):
            start = midnight(day) + timedelta(hours=hour)
            period = "hc" if hour < 8 or 13 <= hour < 18 or hour >= 20 else "hp"
            tag = f"{TYPES[day_index(day)].value.lower()}_{period}"
            kwh = 1 + day_index(day)
            assert series(split, "consumption")[tag][start]["state"] == kwh
            assert series(split, "cost")[tag][start]["state"] == pytest.approx(kwh * PRICES[tag], abs=0.0001)
    assert split.rows[TOTAL] == classic.rows[TOTAL]
    assert len(split.rows[TOTAL]) == 72


async def check_calendar_recovery(db, importer, *, production, known):
    days = DAYS[:3]
    await readings(db, days, production=production)
    await calendar(db, known)
    resumed, full = FakeRecorder(), FakeRecorder()
    await importer(resumed)
    for category in CATEGORIES:
        assert not any(series(resumed, category).values())
    if production:
        assert resumed.rows[PRODUCTION][max(resumed.rows[PRODUCTION])]["sum"] == 36
    await calendar(db, [d for d in days if d not in known])
    await importer(resumed, incremental=True)
    await importer(full)
    assert resumed.rows[PRODUCTION] == full.rows[PRODUCTION]
    missing = {}
    for category in CATEGORIES:
        expected = hourly(series(full, category))
        assert len(expected) == 72 and min(expected) == midnight(FIRST)
        missing[category] = expected.keys() - hourly(series(resumed, category)).keys()
    assert not any(missing.values()), (
        f"Depuis le {FIRST}, heures manquantes en consommation ({len(missing['consumption'])}) "
        f"et en coût ({len(missing['cost'])})"
    )
    assert resumed.rows == full.rows


async def test_reprise_producteur_calendrier_vide(db, importer):
    """La production ne doit pas avancer la reprise de consommation."""
    await check_calendar_recovery(db, importer, production=True, known=())


async def test_reprise_producteur_calendrier_tardif(db, importer):
    """Un calendrier commençant au deuxième jour doit permettre le rattrapage du premier."""
    await check_calendar_recovery(db, importer, production=True, known=DAYS[1:3])


async def test_reprise_calendrier_vide_sans_production(db, importer):
    """Sans production, le différentiel rattrape aussi toutes les séries."""
    await check_calendar_recovery(db, importer, production=False, known=())


async def test_second_differentiel_apres_rattrapage_ne_relit_pas_tout(db, importer):
    """L'historique rattrapé une fois, l'import suivant reprend au dernier point et n'écrit rien de plus."""
    await readings(db, DAYS[:3], production=True)
    recorder = FakeRecorder()
    await importer(recorder)
    await calendar(db, DAYS[:3])
    await importer(recorder, incremental=True)
    assert importer.since == [None]
    caught_up = deepcopy(recorder.rows)
    result = await importer(recorder, incremental=True)
    assert importer.since[0] >= midnight(FIRST) + timedelta(hours=18)
    assert (result["consumption"], result["cost"], result["production"]) == (0, 0, 0)
    assert recorder.rows == caught_up


@pytest.fixture
async def tempo(db):
    """PDL à l'offre Tempo, calendrier arrêté dix jours avant le premier relevé."""
    prices = {f"tempo_{c}_{p}": 0.1 * n for n, (c, p) in enumerate(((c, p) for c in ("blue", "white", "red") for p in PERIODS), 1)}
    db.add(EnergyOffer(id="tempo", provider_id="edf", name="Tempo", offer_type="TEMPO", power_kva=6, subscription_price=10, **prices))
    await db.flush()
    (await db.get(PDL, "pdl")).selected_offer_id = "tempo"
    await colors(db, [FIRST - timedelta(days=10)])


async def colors(db, days):
    db.add_all(
        [
            TempoDay(id=d.isoformat(), date=datetime.combine(d, time.min, tzinfo=UTC), color=(*TempoColor,)[d.toordinal() % 3])
            for d in days
        ]
    )
    await db.commit()


@pytest.mark.parametrize("production", [True, False], ids=["producteur", "sans_production"])
async def test_reprise_tempo_calendrier_arrete_avant_la_consommation(db, importer, tempo, production):
    """Tempo, option absente du sujet : même perte d'historique si aucune couleur n'est encore connue."""
    await readings(db, DAYS[:3], production=production)
    resumed, full = FakeRecorder(), FakeRecorder()
    await importer(resumed, split=False)
    assert not any(rows for stat_id, rows in resumed.rows.items() if stat_id != PRODUCTION)
    await colors(db, [FIRST - timedelta(days=n) for n in range(9, 0, -1)] + list(DAYS[:3]))
    await importer(resumed, split=False, incremental=True)
    await importer(full, split=False)
    assert len(full.rows[TOTAL]) == 72
    assert resumed.rows == full.rows


async def test_production_seule_ne_relit_pas_tout_malgre_d_anciens_releves(db, importer):
    """PDL passé en production seule : ses anciens relevés de consommation ne forcent pas la relecture."""
    await readings(db, DAYS[:3], production=True)
    (await db.get(PDL, "pdl")).has_consumption = False
    await db.commit()
    recorder = FakeRecorder()
    await importer(recorder, split=False)
    assert set(recorder.rows) == {PRODUCTION}
    await importer(recorder, split=False, incremental=True)
    assert importer.since == [max(recorder.rows[PRODUCTION])]


async def test_consommation_sans_donnee_locale_ne_relit_pas_tout(db, importer):
    """Consommation active mais aucun relevé en base : la production reprend à son dernier point."""
    pdl = await db.get(PDL, "pdl")
    pdl.has_production = True
    db.add(ProductionData(usage_point_id=PDL_ID, date=FIRST, granularity=DataGranularity.DAILY, value=12000))
    await db.commit()
    recorder = FakeRecorder()
    await importer(recorder, split=False)
    await importer(recorder, split=False, incremental=True)
    assert importer.since == [max(recorder.rows[PRODUCTION])]


async def activate(db, importer):
    switched = FakeRecorder()
    await readings(db, DAYS[:3])
    await calendar(db, DAYS[:3])
    await importer(switched, split=False)
    before = deepcopy(switched.rows)
    await readings(db, DAYS[3:6])
    await calendar(db, DAYS[3:6])
    await importer(switched, incremental=True)
    return switched, before


async def test_activation_fige_hc_hp_sans_chevauchement(db, importer):
    """La bascule commence après le dernier coût total enregistré."""
    switched, before = await activate(db, importer)
    classic = FakeRecorder()
    await importer(classic, split=False)
    total = switched.rows[TOTAL]
    assert total == classic.rows[TOTAL]
    sums = [total[start]["sum"] for start in sorted(total)]
    assert len(sums) == 144 and all(a < b for a, b in zip(sums, sums[1:]))
    cutoff = max(before[TOTAL])
    overlaps = {}
    for category in CATEGORIES:
        old = series(switched, category, PERIODS)
        for tag, rows in old.items():
            assert rows == before[f"{PREFIX}:{category}_{PDL_ID}_{tag}"]
        new = series(switched, category)
        assert all(new.values())
        new_hours = hourly(new).keys()
        overlaps[category] = hourly(old).keys() & new_hours
        assert {start for start in new_hours if start > cutoff} == {start for start in total if start > cutoff}
    assert not any(overlaps.values()), (
        f"Heures dans les deux découpages en consommation ({len(overlaps['consumption'])}) "
        f"et en coût ({len(overlaps['cost'])})"
    )


async def typed(db, day, day_type):
    db.add(ZenFlexDay(id=day.isoformat(), date=day, day_type=day_type))
    await db.commit()


def curve(day, hours):
    return [
        ConsumptionData(
            usage_point_id=PDL_ID,
            date=day,
            granularity=DataGranularity.DETAILED,
            interval_start=f"{hour:02d}:{minute:02d}",
            value=1000,
            raw_data={"p": "PT30M"},
        )
        for hour in hours
        for minute in (0, 30)
    ]


async def test_activation_en_cours_de_journee_sans_double_compte_ensuite(db, importer):
    """Bascule à 20 h un jour Éco : eco_hp, encore sans point, ne reprend pas les heures pleines de la journée."""
    recorder = FakeRecorder()
    for day in DAYS[:2]:
        await typed(db, day, ZenFlexDayType.ECO)
    db.add_all(curve(DAYS[0], range(20)))
    await db.commit()
    await importer(recorder, split=False)
    db.add_all(curve(DAYS[0], range(20, 24)))
    await db.commit()
    await importer(recorder, incremental=True)
    assert not series(recorder, "consumption")["eco_hp"]
    db.add_all(curve(DAYS[1], range(24)))
    await db.commit()
    await importer(recorder, incremental=True)
    for category in CATEGORIES:
        old, new = (hourly(series(recorder, category, tags)).keys() for tags in (PERIODS, PRICES))
        assert not old & new
        assert old | new == {midnight(FIRST) + timedelta(hours=h) for h in range(48)}
        assert min(new) == midnight(FIRST) + timedelta(hours=20)


async def test_reactivation_rattrape_un_type_de_jour_jamais_vu(db, importer):
    """Option coupée pendant le premier jour Bonus puis réactivée : les six séries retrouvent ce jour."""
    recorder = FakeRecorder()
    eco, bonus, since = ZenFlexDayType.ECO, ZenFlexDayType.BONUS, []
    for day, day_type, split in zip(DAYS, (eco, eco, eco, bonus, bonus), (False, True, True, False, True)):
        await typed(db, day, day_type)
        await readings(db, [day])
        await importer(recorder, split=split, incremental=day != FIRST)
        since += importer.since
    for category in CATEGORIES:
        new = hourly(series(recorder, category)).keys()
        assert new == {midnight(DAYS[1]) + timedelta(hours=h) for h in range(96)}
    # Troisième import (indice 2) : relecture depuis les points Éco, pas depuis l'activation à cause des types jamais vus.
    assert since[2] >= midnight(DAYS[1])


async def test_desactivation_rattrape_hc_hp_et_cout_total(db, importer):
    """Après désactivation, chaque série historique retrouve ses heures et ses cumuls."""
    switched, _ = await activate(db, importer)
    await readings(db, DAYS[6:])
    await calendar(db, DAYS[6:])
    await importer(switched, split=False, incremental=True)
    classic = FakeRecorder()
    await importer(classic, split=False)
    for category in CATEGORIES:
        assert series(switched, category, PERIODS) == series(classic, category, PERIODS)
    assert switched.rows[TOTAL] == classic.rows[TOTAL]
    assert len(switched.rows[TOTAL]) == 216


async def test_activation_producteur_sans_cout_ne_saute_aucun_jour(db, importer):
    """Production en avance et aucun coût dans HA (calendrier vide) : les six séries partent après hc / hp."""
    recorder = FakeRecorder()
    await readings(db, DAYS[:1])
    (await db.get(PDL, "pdl")).has_production = True
    for day in DAYS[:5]:
        db.add(ProductionData(usage_point_id=PDL_ID, date=day, granularity=DataGranularity.DAILY, value=12000))
    await db.commit()
    await importer(recorder, split=False)
    assert not recorder.rows.get(TOTAL)
    before = deepcopy(recorder.rows)
    await readings(db, DAYS[1:5])
    await calendar(db, DAYS[:5])
    await importer(recorder, incremental=True)
    old = hourly(series(recorder, "consumption", PERIODS)).keys()
    new = hourly(series(recorder, "consumption")).keys()
    assert old == hourly({tag: before[f"{PREFIX}:consumption_{PDL_ID}_{tag}"] for tag in PERIODS}).keys()
    assert not old & new
    assert old | new == {midnight(FIRST) + timedelta(hours=h) for h in range(120)}
    await importer(recorder, incremental=True)
    assert importer.since[0] > midnight(DAYS[1])


@pytest.mark.parametrize("category", CATEGORIES)
async def test_activation_apres_un_import_partiel_reprend_la_serie_en_retard(db, importer, category):
    """hc arrêtée deux jours avant hp et le coût total (lots refusés par HA) : ses heures partent en six séries."""
    recorder = FakeRecorder()
    await readings(db, DAYS[:4], production=True)
    await calendar(db, DAYS[:4])
    await importer(recorder, split=False)
    late = recorder.rows[f"{PREFIX}:{category}_{PDL_ID}_hc"]
    for start in [start for start in late if start >= midnight(DAYS[1])]:
        del late[start]
    await importer(recorder, incremental=True)
    old, new = (hourly(series(recorder, category, tags)).keys() for tags in (PERIODS, PRICES))
    assert not old & new
    assert old | new == {midnight(FIRST) + timedelta(hours=h) for h in range(96)}


async def test_activation_sans_cout_total_le_reconstruit_en_entier(db, importer):
    """Coûts hc / hp sans coût total (séries d'une ancienne version) : le total part du premier jour."""
    recorder, classic = FakeRecorder(), FakeRecorder()
    await readings(db, DAYS[:4], production=True)
    await calendar(db, DAYS[:4])
    await importer(classic, split=False)
    await importer(recorder, split=False)
    del recorder.rows[TOTAL], recorder.metadata[TOTAL]
    before = deepcopy(recorder.rows)
    await importer(recorder, incremental=True)
    assert recorder.rows[TOTAL] == classic.rows[TOTAL]
    assert not any(hourly(series(recorder, category)) for category in CATEGORIES)
    assert {stat_id: recorder.rows[stat_id] for stat_id in before} == before


@pytest.mark.parametrize("production", [True, False], ids=["producteur", "sans_production"])
async def test_desactivation_sans_hc_hp_anterieur_reconstruit_tout(db, importer, production):
    """Premier import déjà en six séries : hc / hp, jamais écrites, reçoivent tout l'historique."""
    recorder, classic = FakeRecorder(), FakeRecorder()
    await readings(db, DAYS[:5], production=production)
    await calendar(db, DAYS[:6])
    await importer(recorder)
    before = deepcopy(recorder.rows)
    await readings(db, DAYS[5:6], production=production)
    await importer(recorder, split=False, incremental=True)
    await importer(classic, split=False)
    for category in CATEGORIES:
        assert series(recorder, category, PERIODS) == series(classic, category, PERIODS)
        assert series(recorder, category) == {tag: before[f"{PREFIX}:{category}_{PDL_ID}_{tag}"] for tag in PRICES}
    assert recorder.rows[TOTAL] == classic.rows[TOTAL]
    await importer(recorder, split=False, incremental=True)
    assert importer.since[0] is not None


async def test_trou_du_calendrier_avertit_puis_reprend(db, importer):
    """Toutes les séries s'arrêtent avant le jour absent puis rattrapent le témoin."""
    await readings(db, DAYS[:3])
    await calendar(db, (DAYS[0], DAYS[2]))
    resumed, full = FakeRecorder(), FakeRecorder()
    result = await importer(resumed)
    assert any(DAYS[1].isoformat() in warning for warning in result["warnings"])
    first_day = {midnight(FIRST) + timedelta(hours=h) for h in range(24)}
    for category in CATEGORIES:
        assert hourly(series(resumed, category)).keys() == first_day
    assert resumed.rows[TOTAL].keys() == first_day
    await calendar(db, [DAYS[1]])
    await importer(resumed, incremental=True)
    await importer(full)
    assert len(full.rows[TOTAL]) == 72
    assert resumed.rows == full.rows


@pytest.mark.parametrize("production", [True, False], ids=["producteur", "sans_production"])
async def test_trou_durable_option_coupee_la_consommation_repart_en_hc_hp(db, importer, production):
    """Jour jamais publié au calendrier : décocher l'option exporte la consommation en attente."""
    await readings(db, DAYS[:4], production=production)
    await calendar(db, (DAYS[0], DAYS[2], DAYS[3]))
    recorder = FakeRecorder()
    await importer(recorder)
    await importer(recorder, split=False, incremental=True)
    exported = hourly(series(recorder, "consumption")).keys() | hourly(series(recorder, "consumption", PERIODS)).keys()
    assert exported == {midnight(FIRST) + timedelta(hours=h) for h in range(96)}


async def test_jour_de_25_heures_conserve_les_deux_heures_locales(db, importer):
    """Le quotidien du 25 octobre couvre les 25 instants UTC de la journée."""
    day = date(2026, 10, 25)
    db.add(ConsumptionData(usage_point_id=PDL_ID, date=day, granularity=DataGranularity.DAILY, value=25000))
    await calendar(db, [day])
    recorder = FakeRecorder()
    await importer(recorder)
    totals = hourly(series(recorder, "consumption"))
    assert totals == {midnight(day) + timedelta(hours=h): 1 for h in range(25)}


async def test_courbe_partielle_completee_dans_le_type_du_jour(db, importer):
    """Le quotidien complète les heures sans courbe dans le tarif Sobriété."""
    day = DAYS[1]
    await readings(db, [day])
    db.add(
        ConsumptionData(
            usage_point_id=PDL_ID,
            date=day,
            granularity=DataGranularity.DETAILED,
            interval_start="10:00",
            value=50000,
            raw_data={"p": "PT30M"},
        )
    )
    await calendar(db, [day])
    recorder = FakeRecorder()
    await importer(recorder)
    consumption = series(recorder, "consumption")
    assert {tag for tag, rows in consumption.items() if rows} == {"sobriete_hc", "sobriete_hp"}
    totals = hourly(consumption)
    assert totals[midnight(day) + timedelta(hours=10)] == 25
    assert len(totals) == 24
    assert sum(totals.values()) == 48
