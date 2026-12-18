"""MED-257 : énergie et puissance des courbes détaillées exportées vers VictoriaMetrics/InfluxDB."""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import User
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity, MaxPowerData, ProductionData
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.tempo_day import TempoDay
from src.services import statistics
from src.services.exporters import victoriametrics as vm

PDL_ID = "12345678901234"
NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)
HIER = date(2026, 12, 3)
ANCIEN = datetime(2024, 1, 1, tzinfo=UTC)
CONSO = "electricity_consumption"
PROD = "electricity_production"


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    class DateFigee(date):
        @classmethod
        def today(cls):
            return NOW.date()

    class DateHeureFigee(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 4, 12, tzinfo=tz)

    monkeypatch.setattr(vm, "date", DateFigee)
    monkeypatch.setattr(vm, "datetime", DateHeureFigee)
    monkeypatch.setattr(statistics, "date", DateFigee)


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for model in (User, EnergyProvider, EnergyOffer, PDL, ContractData, TempoDay,
                      ConsumptionData, ProductionData, MaxPowerData):
            await conn.run_sync(model.__table__.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def pdl(db):
    user = User(email="local@example.test", hashed_password="x", client_id="local", client_secret="x")
    db.add(user)
    await db.flush()
    point = PDL(usage_point_id=PDL_ID, user_id=user.id, pricing_option="BASE")
    db.add(point)
    await db.commit()
    return point


@pytest.fixture
def courbe(db, pdl):
    def ajouter(*horaires, watts=1000, modele=ConsumptionData, raw_data=None):
        releves = [
            modele(usage_point_id=pdl.usage_point_id, date=HIER, granularity=DataGranularity.DETAILED,
                   interval_start=heure, value=watts, raw_data=raw_data, updated_at=ANCIEN)
            for heure in horaires
        ]
        db.add_all(releves)
        return releves

    return ajouter


@dataclass
class Ligne:
    texte: str
    mesure: str
    tags: dict[str, str]
    champs: dict[str, str]  # En texte pour distinguer, par exemple, 500.0 et 500i.
    timestamp: int


def lire_ligne(texte):
    entete, valeurs, timestamp = texte.split()
    mesure, *tags = entete.split(",")
    champs = dict(champ.split("=", 1) for champ in valeurs.split(","))
    return Ligne(texte, mesure, dict(tag.split("=", 1) for tag in tags), champs, int(timestamp))


@pytest.fixture
def lots(monkeypatch):
    captures = []
    client_reel = httpx.AsyncClient

    def recevoir(request):
        captures.append(request.content.decode().splitlines())
        return httpx.Response(204)

    def client(*args, **kwargs):
        return client_reel(*args, transport=httpx.MockTransport(recevoir), **kwargs)

    monkeypatch.setattr(vm.httpx, "AsyncClient", client)
    return captures


def exporteur():
    return vm.VictoriaMetricsExporter({"url": "http://vm.test", "export_ecowatt": False, "export_tempo": False})


@pytest.fixture
def passage(db, lots):
    async def lancer(**options):
        await db.commit()
        lots.clear()
        resultat = await exporteur().run_full_export(db, [PDL_ID], **options)
        assert resultat["errors"] == []
        return [lire_ligne(ligne) for lot in lots for ligne in lot], resultat["export_state"]

    return lancer


def serie(lignes, mesure=CONSO, granularite="detailed"):
    points = (ligne for ligne in lignes if ligne.mesure == mesure and ligne.tags.get("granularity") == granularite)
    return sorted(points, key=lambda ligne: ligne.timestamp)


def verifier_energie(ligne, wh, kwh, puissance):
    assert ligne.champs.get("energy_wh") == wh
    assert ligne.champs.get("energy_kwh") == kwh
    assert ligne.champs.get("power_w") == puissance


async def test_consommation_demi_heure(courbe, passage):
    courbe("22:00", "22:30")
    lignes, _ = await passage()
    points = serie(lignes)
    assert len(points) == 2
    for ligne in points:
        assert ligne.champs["value_wh"] == "1000i"
        assert ligne.champs["value_kwh"] == "1.0"
        verifier_energie(ligne, "500.0", "0.5", "1000i")


async def test_pas_declare_prioritaire_sur_journee_trouee(courbe, passage):
    courbe("10:00", "12:00", watts=600, raw_data={"d": "x", "v": 600, "p": "PT10M"})
    lignes, _ = await passage()
    points = serie(lignes)
    assert len(points) == 2
    for ligne in points:
        verifier_energie(ligne, "100.0", "0.1", "600i")


async def test_pas_horaire_deduit(courbe, passage):
    courbe("00:00", "01:00", "02:00")
    lignes, _ = await passage()
    points = serie(lignes)
    assert len(points) == 3
    for ligne in points:
        verifier_energie(ligne, "1000.0", "1.0", "1000i")


async def test_incremental_deduit_le_pas_de_toute_la_journee(courbe, passage):
    _, _, modifie = courbe("00:00", "01:00", "02:00")
    premier, etat = await passage(export_state=None)
    cible = int(datetime(2026, 12, 3, 2).timestamp()) * 10**9
    assert len(serie(premier)) == 3
    second, etat = await passage(export_state=json.loads(json.dumps(etat)))
    assert serie(second) == []

    modifie.value = 1400
    modifie.updated_at = NOW
    dernier, _ = await passage(export_state=json.loads(json.dumps(etat)))
    points = serie(dernier)
    assert [ligne.timestamp for ligne in points] == [cible]
    verifier_energie(points[0], "1400.0", "1.4", "1400i")


async def test_ligne_journaliere_inchangee(db, pdl, passage):
    db.add(ConsumptionData(usage_point_id=pdl.usage_point_id, date=HIER, granularity=DataGranularity.DAILY,
                           value=2000, updated_at=ANCIEN))
    lignes, _ = await passage()
    ts = int(datetime(2026, 12, 3).timestamp()) * 10**9
    assert [ligne.texte for ligne in serie(lignes, CONSO, "daily")] == [
        f"electricity_consumption,granularity=daily,usage_point_id={PDL_ID} value_wh=2000i,value_kwh=2.0 {ts}"
    ]


async def test_production_demi_heure(pdl, courbe, passage):
    pdl.has_production = True
    courbe("22:00", "22:30", modele=ProductionData, watts=800)
    lignes, _ = await passage()
    points = serie(lignes, PROD)
    assert len(points) == 2
    for ligne in points:
        verifier_energie(ligne, "400.0", "0.4", "800i")


async def test_energie_nulle_reste_flottante(courbe, passage):
    courbe("22:00", watts=0)
    lignes, _ = await passage()
    point, = serie(lignes)
    verifier_energie(point, "0.0", "0.0", "0i")


@pytest.mark.parametrize("raw_data", [None, {"p": "PT30M"}], ids=["sans_pas", "pas_declare"])
async def test_export_consumption_records(lots, raw_data):
    record = {"date": "2026-12-03T22:00:00", "value": 1000}
    if raw_data is not None:
        record["raw_data"] = raw_data
    assert await exporteur().export_consumption(PDL_ID, [record], "detailed") == 1
    point, = serie([lire_ligne(ligne) for lot in lots for ligne in lot])
    if raw_data is None:
        # Pas inconnu : la puissance est connue (power_w), l'énergie non (pas de 30 min inventé)
        ts = int(datetime(2026, 12, 3, 22).timestamp()) * 10**9
        assert point.texte == (
            f"electricity_consumption,granularity=detailed,usage_point_id={PDL_ID} "
            f"value_wh=1000i,value_kwh=1.0,power_w=1000i {ts}"
        )
    else:
        verifier_energie(point, "500.0", "0.5", "1000i")


def test_relecture_influxql_sans_doublons_wh():
    metriques = exporteur()._influx_series_metrics({
        "name": CONSO,
        "tags": {"usage_point_id": PDL_ID, "granularity": "detailed"},
        "columns": ["time", "value_wh", "value_kwh", "energy_wh", "energy_kwh", "power_w"],
        "values": [[int(NOW.timestamp()) * 1000, 1000, 1.0, 500.0, 0.5, 1000]],
    })
    assert {m["name"]: (m["category"], m["value"]) for m in metriques} == {
        "electricity_consumption_value_kwh": ("Consommation", 1.0),
        "electricity_consumption_energy_kwh": ("Consommation", 0.5),
        "electricity_consumption_power_w": ("Consommation", 1000),
    }
