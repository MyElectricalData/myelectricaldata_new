"""Exports MQTT quotidiens et courbes, MED-168, issue #224."""

import json
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.models.pdl import PDL
from src.services.exporters import mqtt
from src.services.exporters.mqtt import MQTTExporter

PDL1 = "11111111111111"
PDL2 = "22222222222222"
NOW = datetime(2026, 10, 5, 14, 30)


class FrozenDate(date):
    @classmethod
    def today(cls):
        return NOW.date()


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    monkeypatch.setattr(mqtt, "date", FrozenDate)
    monkeypatch.setattr(mqtt, "datetime", FrozenDatetime)


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(
            sync, tables=[PDL.__table__, ConsumptionData.__table__, ProductionData.__table__]
        ))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


class Client:
    def __init__(self):
        self.messages = []
        self.echec = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def publish(self, topic, payload=None, qos=0, retain=False):
        if topic == self.echec:
            raise RuntimeError("publication impossible")
        self.messages.append((topic, payload, qos, retain))

    def sur(self, pdl, suffixe):
        return [m for m in self.messages if m[0] == f"maison/{pdl}/{suffixe}"]

    def donnees(self, pdl, suffixe):
        messages = self.sur(pdl, suffixe)
        assert len(messages) == 1
        return json.loads(messages[0][1])

    def vide(self, pdl, suffixe):
        messages = self.sur(pdl, suffixe)
        assert len(messages) == 1
        assert messages[0][1] in (b"", "")
        assert messages[0][3] is True


@pytest.fixture
def exporteur(monkeypatch):
    client = Client()
    monkeypatch.setattr(MQTTExporter, "_get_mqtt_client", AsyncMock(return_value=client))
    for nom in ("_get_consumption_stats", "_get_production_stats", "_get_max_power_stats"):
        monkeypatch.setattr(MQTTExporter, nom, AsyncMock(return_value={"valeur": 1}))
    monkeypatch.setattr(MQTTExporter, "_get_tempo_data", AsyncMock(return_value=None))
    monkeypatch.setattr(MQTTExporter, "_get_ecowatt_data", AsyncMock(return_value=None))
    monkeypatch.setattr(MQTTExporter, "_get_zen_flex_data", AsyncMock(return_value={"today": {}, "tomorrow": {}}))
    return MQTTExporter({"broker": "x", "topic_prefix": "maison", "retain": False}), client


def quotidien(db, modele=ConsumptionData, nombre=1, pdl=PDL1):
    for i in range(nombre):
        db.add(modele(usage_point_id=pdl, date=date(2026, 10, 4) - timedelta(days=i),
                      granularity=DataGranularity.DAILY, value=12345 if i == 0 else 1000 + i))


def courbe(db, modele=ConsumptionData, jour=date(2026, 10, 4), pdl=PDL1,
            pas=30, raw=None, sans_heure_ete=False):
    for minute in reversed(range(0, 1440, pas)):
        debut = f"{minute // 60:02d}:{minute % 60:02d}"
        if sans_heure_ete and debut in ("02:00", "02:30"):
            continue
        db.add(modele(usage_point_id=pdl, date=jour, granularity=DataGranularity.DETAILED,
                      interval_start=debut, value=1500 if debut == "12:30" else 1000, raw_data=raw))


async def lancer(db, exporteur, pdls=None, **options):
    await db.commit()
    return await exporteur[0].run_full_export(db, pdls or [PDL1], **options)


async def test_quotidien_consommation_31_derniers_jours(db, exporteur):
    quotidien(db, nombre=40)
    await lancer(db, exporteur)
    data = exporteur[1].donnees(PDL1, "consumption/daily")
    assert data["pdl"] == PDL1 and data["unit"] == "kWh"
    assert len(data["days"]) == 31
    assert [d["date"] for d in data["days"]] == sorted(d["date"] for d in data["days"])
    assert data["days"][0]["date"] == "2026-09-04"
    assert data["last_date"] == "2026-10-04" and data["last_value_kwh"] == 12.345
    assert data["days"][-1] == {"date": "2026-10-04", "value_kwh": 12.345}


async def test_quotidien_trois_jours_disponibles(db, exporteur):
    quotidien(db, nombre=3)
    await lancer(db, exporteur)
    assert len(exporteur[1].donnees(PDL1, "consumption/daily")["days"]) == 3


async def test_quotidien_production(db, exporteur):
    quotidien(db, ProductionData, 40)
    await lancer(db, exporteur)
    data = exporteur[1].donnees(PDL1, "production/daily")
    assert data["pdl"] == PDL1 and data["unit"] == "kWh"
    assert len(data["days"]) == 31 and data["days"][0]["date"] == "2026-09-04"
    assert data["last_date"] == "2026-10-04" and data["last_value_kwh"] == 12.345
    assert [d["date"] for d in data["days"]] == sorted(d["date"] for d in data["days"])


async def test_courbe_consommation_ignore_aujourdhui(db, exporteur):
    courbe(db, jour=date(2026, 10, 2), raw={"interval_length": "PT30M"})
    courbe(db, raw={"interval_length": "PT30M"})
    db.add(ConsumptionData(usage_point_id=PDL1, date=NOW.date(), granularity=DataGranularity.DETAILED,
                           interval_start="00:00", value=9999))
    await lancer(db, exporteur, export_detailed=True)
    data = exporteur[1].donnees(PDL1, "consumption/detailed")
    assert data["pdl"] == PDL1 and data["unit"] == "kWh"
    assert data["date"] == "2026-10-04" and data["interval_minutes"] == 30
    assert len(data["points"]) == 48
    assert data["points"][0] == {"start": "00:00", "value_kwh": 0.5}
    assert data["points"][-1]["start"] == "23:30"
    assert next(p for p in data["points"] if p["start"] == "12:30")["value_kwh"] == 0.75


async def test_courbe_dernier_jour_disponible_et_aujourdhui_seul(db, exporteur):
    courbe(db, jour=date(2026, 10, 3), raw={"p": "PT30M"})
    courbe(db, jour=NOW.date(), pdl=PDL2, raw={"p": "PT30M"})
    await lancer(db, exporteur, [PDL1, PDL2], export_detailed=True)
    assert exporteur[1].donnees(PDL1, "consumption/detailed")["date"] == "2026-10-03"
    assert exporteur[1].sur(PDL2, "consumption/detailed") == []


async def test_courbe_production(db, exporteur):
    courbe(db, ProductionData, raw={"interval_length": "PT30M"})
    await lancer(db, exporteur, export_detailed=True)
    data = exporteur[1].donnees(PDL1, "production/detailed")
    assert data["pdl"] == PDL1 and data["unit"] == "kWh"
    assert data["date"] == "2026-10-04" and data["interval_minutes"] == 30
    assert len(data["points"]) == 48
    assert data["points"][0] == {"start": "00:00", "value_kwh": 0.5}
    assert data["points"][-1]["start"] == "23:30"
    assert next(p for p in data["points"] if p["start"] == "12:30")["value_kwh"] == 0.75


async def test_courbe_changement_heure_ete(db, exporteur, monkeypatch):
    monkeypatch.setitem(globals(), "NOW", datetime(2026, 3, 30, 14, 30))
    courbe(db, jour=date(2026, 3, 29), raw={"interval_length": "PT30M"}, sans_heure_ete=True)
    await lancer(db, exporteur, export_detailed=True)
    data = exporteur[1].donnees(PDL1, "consumption/detailed")
    assert data["date"] == "2026-03-29" and data["interval_minutes"] == 30
    assert len(data["points"]) == 46
    assert not {"02:00", "02:30"} & {p["start"] for p in data["points"]}


@pytest.mark.parametrize("pas,raw,valeur", [(60, {"interval_length": "PT60M"}, 1.0), (30, None, 0.5)])
async def test_courbe_pas_lu_ou_deduit(db, exporteur, pas, raw, valeur):
    courbe(db, pas=pas, raw=raw)
    await lancer(db, exporteur, export_detailed=True)
    data = exporteur[1].donnees(PDL1, "consumption/detailed")
    assert data["interval_minutes"] == pas and len(data["points"]) == 1440 // pas
    assert data["points"][0]["value_kwh"] == valeur


def donnees_completes(db, pdl=PDL1):
    for modele in (ConsumptionData, ProductionData):
        quotidien(db, modele, pdl=pdl)
        courbe(db, modele, pdl=pdl, raw={"interval_length": "PT30M"})


async def test_defauts_publient_quotidiens_et_vident_courbes(db, exporteur):
    donnees_completes(db)
    await lancer(db, exporteur)
    for direction in ("consumption", "production"):
        assert exporteur[1].donnees(PDL1, f"{direction}/daily")["last_value_kwh"] == 12.345
        exporteur[1].vide(PDL1, f"{direction}/detailed")


async def test_cases_courbes_et_compteurs(db, exporteur):
    donnees_completes(db)
    resultat = await lancer(db, exporteur, export_detailed=True)
    for direction in ("consumption", "production"):
        assert exporteur[1].donnees(PDL1, f"{direction}/detailed")["points"]
        assert resultat[f"{direction}_detailed"] == 1


@pytest.mark.parametrize("direction", ["consumption", "production"])
async def test_case_quotidien_ne_gouverne_pas_stats(db, exporteur, direction):
    donnees_completes(db)
    resultat = await lancer(db, exporteur, **{f"export_{direction}": False})
    client = exporteur[1]
    client.vide(PDL1, f"{direction}/daily")
    assert client.donnees(PDL1, f"{direction}/stats") == {"valeur": 1}
    autre = "production" if direction == "consumption" else "consumption"
    assert client.donnees(PDL1, f"{autre}/daily")["days"]
    assert resultat[f"{direction}_daily"] == 0


async def test_retention_des_donnees_et_des_vidages(db, exporteur):
    donnees_completes(db)
    await lancer(db, exporteur, export_consumption=False, export_detailed=True)
    client = exporteur[1]
    client.vide(PDL1, "consumption/daily")
    for suffixe in ("production/daily", "consumption/detailed", "production/detailed"):
        assert len(client.sur(PDL1, suffixe)) == 1
        assert client.sur(PDL1, suffixe)[0][3] is False


async def test_pdl_production_seule_efface_consommation(db, exporteur):
    db.add(PDL(usage_point_id=PDL1, user_id="u1", has_consumption=False, has_production=True))
    donnees_completes(db)
    await lancer(db, exporteur, export_consumption=True, export_production=True, export_detailed=True)
    client = exporteur[1]
    for suffixe in ("consumption/daily", "consumption/detailed", "consumption/stats", "power/stats"):
        client.vide(PDL1, suffixe)
    for suffixe in ("production/daily", "production/detailed"):
        assert client.donnees(PDL1, suffixe)


async def test_compteurs_donnees_et_absence_de_donnees(db, exporteur):
    donnees_completes(db)
    resultat = await lancer(db, exporteur, [PDL1, PDL2], export_detailed=True)
    for direction in ("consumption", "production"):
        assert resultat[f"{direction}_daily"] == 1
        assert resultat[f"{direction}_detailed"] == 1
        assert exporteur[1].sur(PDL2, f"{direction}/daily") == []
        assert exporteur[1].sur(PDL2, f"{direction}/detailed") == []
    exporteur[1].messages.clear()
    resultat = await lancer(db, exporteur, [PDL2], export_consumption=False, export_production=False)
    for direction in ("consumption", "production"):
        for granularite in ("daily", "detailed"):
            exporteur[1].vide(PDL2, f"{direction}/{granularite}")
            assert resultat[f"{direction}_{granularite}"] == 0


async def test_erreur_pdl_isolee_et_statut_publie(db, exporteur):
    donnees_completes(db, PDL1)
    donnees_completes(db, PDL2)
    exporteur[1].echec = f"maison/{PDL1}/consumption/daily"
    resultat = await lancer(db, exporteur, [PDL1, PDL2], export_detailed=True)
    assert any(e.startswith(f"PDL {PDL1}") for e in resultat["errors"])
    assert exporteur[1].donnees(PDL2, "consumption/daily")
    assert any(m[0] == "maison/status" for m in exporteur[1].messages)


async def test_echec_dune_serie_ne_bloque_pas_les_suivantes(db, exporteur):
    donnees_completes(db)
    exporteur[1].echec = f"maison/{PDL1}/consumption/daily"
    resultat = await lancer(db, exporteur, export_detailed=False)
    assert any(e.startswith(f"PDL {PDL1}") and "consumption/daily" in e for e in resultat["errors"])
    assert exporteur[1].donnees(PDL1, "production/daily")
    exporteur[1].vide(PDL1, "consumption/detailed")
    exporteur[1].vide(PDL1, "production/detailed")


async def test_courbe_pas_meles_dans_une_journee(db, exporteur):
    jour = date(2026, 10, 4)
    db.add(ConsumptionData(usage_point_id=PDL1, date=jour, granularity=DataGranularity.DETAILED,
                           interval_start="00:00", value=1000, raw_data={"interval_length": "PT60M"}))
    db.add(ConsumptionData(usage_point_id=PDL1, date=jour, granularity=DataGranularity.DETAILED,
                           interval_start="01:00", value=1000, raw_data={"interval_length": "PT30M"}))
    await lancer(db, exporteur, export_detailed=True)
    points = exporteur[1].donnees(PDL1, "consumption/detailed")["points"]
    assert [p["value_kwh"] for p in points] == [1.0, 0.5]


async def test_payloads_json_stricts(db, exporteur):
    donnees_completes(db)
    await lancer(db, exporteur, export_detailed=True)
    for direction in ("consumption", "production"):
        for granularite in ("daily", "detailed"):
            data = exporteur[1].donnees(PDL1, f"{direction}/{granularite}")
            assert json.loads(json.dumps(data, allow_nan=False)) == data


async def test_echec_vidage_production_seule_preserve_la_production(db, exporteur):
    db.add(PDL(usage_point_id=PDL1, user_id="u1", has_consumption=False, has_production=True))
    donnees_completes(db)
    exporteur[1].echec = f"maison/{PDL1}/consumption/daily"
    resultat = await lancer(db, exporteur, export_detailed=True)
    assert any(e.startswith(f"PDL {PDL1}") for e in resultat["errors"])
    assert exporteur[1].donnees(PDL1, "production/daily")
    assert exporteur[1].donnees(PDL1, "production/detailed")


async def test_courbe_jour_de_paris_et_non_jour_utc(db, exporteur, monkeypatch):
    """23 h 30 UTC le 4 octobre = 1 h 30 à Paris le 5 : « aujourd'hui » est le 5, la courbe du 4 est complète

    L'exporteur doit lire l'instant par `datetime.now(<fuseau Paris>)` (nom `datetime` du module mqtt) :
    avec la date du serveur (UTC, 4 octobre), « strictement avant aujourd'hui » écarterait la courbe du 4.
    """
    instant = datetime(2026, 10, 4, 23, 30, tzinfo=UTC)

    class DateServeur(date):
        @classmethod
        def today(cls):
            return date(2026, 10, 4)

    class InstantParis(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(mqtt, "date", DateServeur)
    monkeypatch.setattr(mqtt, "datetime", InstantParis)
    courbe(db, raw={"interval_length": "PT30M"})
    await lancer(db, exporteur, export_detailed=True)
    assert exporteur[1].donnees(PDL1, "consumption/detailed")["date"] == "2026-10-04"


async def test_export_manuel_transmet_les_cases(monkeypatch):
    """Bouton « Lancer l'export » (routers/export.py) : mêmes drapeaux que le planificateur, sinon une case
    décochée serait ignorée par l'export manuel"""
    from types import SimpleNamespace

    from src.routers import export as export_router

    run = AsyncMock(return_value={"consumption": 0, "tempo": 0, "errors": []})
    monkeypatch.setattr(MQTTExporter, "run_full_export", run)
    config = SimpleNamespace(
        name="MQTT", config={"broker": "x"}, export_consumption=False, export_production=True,
        export_detailed=True, export_count=0, last_export_at=None, last_export_status=None, last_export_error=None,
    )
    db = SimpleNamespace(commit=AsyncMock())

    await export_router._run_mqtt_full_export(config, db, [PDL1])

    run.assert_awaited_once_with(db, [PDL1], export_consumption=False, export_production=True, export_detailed=True)
