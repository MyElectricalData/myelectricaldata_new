"""MED-238 : historique des prévisions et mesure de leur justesse."""

import asyncio
import importlib
import importlib.util
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import Boolean, Date, Float, Integer, String, UniqueConstraint, create_engine, inspect, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.models.base import Base
from src.models.database import get_db
from src.models.tempo_day import TempoColor, TempoDay
from src.routers import tempo
from src.services import scheduler, tempo_forecast
from src.services.cache import cache_service
from tests.unit.med164_support import FauxValkey

REFERENCE = date(2026, 12, 12)


def _heures(jour: str, heures, valeur: float) -> list[dict]:
    """Valeurs horaires RTE d'un jour civil (heures de Paris) ; 12 heures de 6 h-24 h = journée Tempo calculée."""
    return [{"start_date": f"{jour}T{h:02d}:00:00+01:00", "value": valeur} for h in heures]


JOURNEE = range(6, 18)  # 12 heures du jour lui-même : seuil MIN_TEMPO_DAY_HOURS (MED-238)
NUIT = range(0, 6)


@pytest.fixture
def service(monkeypatch):
    instance = tempo_forecast.tempo_forecast_service
    async def vide(*args, **kwargs):
        return []
    for nom in ("fetch_consumption_forecast", "fetch_weekly_forecast", "fetch_generation_forecast"):
        monkeypatch.setattr(instance, nom, vide)
    return instance


@pytest.fixture
async def db():
    # L'import enregistre la nouvelle table avant create_all.
    importlib.import_module("src.models.tempo_forecast_record")
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def construire_payload(service, reference=REFERENCE, jours=3, publies=None):
    return await tempo_forecast.build_forecast_payload(
        {"BLUE": 0, "WHITE": 0, "RED": 0}, publies or {}, reference, jours
    )


def test_version_du_modele():
    assert isinstance(tempo_forecast.MODEL_VERSION, str)
    assert tempo_forecast.MODEL_VERSION.strip()


async def test_facteurs_donnees_absentes(service):
    previsions = await service.get_forecasts(2, 0, 0, 0, reference_date=REFERENCE)
    for prevision in previsions:
        for cle in ("consumption_mw", "solar_mw", "wind_mw"):
            assert prevision.factors[cle] is None
        assert prevision.factors["has_generation"] is False


async def test_facteurs_donnees_rte(service, monkeypatch):
    jour = "2026-12-14T12:00:00+01:00"
    async def conso(*args):
        return [{"type": "D-1", "values": _heures("2026-12-14", JOURNEE, 60000.0)}]
    async def production(*args):
        return [{"production_type": type_, "values": [{"start_date": jour, "value": valeur}]}
                for type_, valeur in [("SOLAR", 1000.0), ("WIND_ONSHORE", 2000.0)]]
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    monkeypatch.setattr(service, "fetch_generation_forecast", production)
    prevision = (await service.get_forecasts(2, 0, 0, 0, reference_date=REFERENCE))[1]
    assert {cle: prevision.factors[cle] for cle in ("consumption_mw", "solar_mw", "wind_mw", "has_generation")} == {
        "consumption_mw": 60000.0, "solar_mw": 1000.0, "wind_mw": 2000.0, "has_generation": True,
    }


def test_schema_et_export_du_modele():
    from src.models import TempoForecastRecord
    from src.models.tempo_forecast_record import TempoForecastRecord as Modele
    assert TempoForecastRecord is Modele
    table = Modele.__table__
    assert table.name == "tempo_forecast_records"
    types = {"id": Integer, "reference_date": Date, "target_date": Date, "horizon": Integer,
             "model_version": String, "probability_blue": Float, "probability_white": Float,
             "probability_red": Float, "most_likely": String, "forecast_type": String,
             "consumption_mw": Float, "solar_mw": Float, "wind_mw": Float,
             "normalized_consumption": Float, "threshold_white_red": Float, "threshold_red": Float,
             "blue_remaining": Integer, "white_remaining": Integer, "red_remaining": Integer,
             "has_generation": Boolean}
    for nom, type_ in types.items():
        assert isinstance(table.c[nom].type, type_)
    assert table.c.id.primary_key
    for nom in ("consumption_mw", "solar_mw", "wind_mw", "normalized_consumption", "threshold_white_red", "threshold_red"):
        assert table.c[nom].nullable
    assert table.c.computed_at.type.timezone or getattr(table.c.computed_at.type, "impl", None).timezone
    assert any(isinstance(c, UniqueConstraint) and {col.name for col in c.columns} ==
               {"reference_date", "target_date", "model_version"} for c in table.constraints)


async def test_enregistrement_exclut_publications_et_met_a_jour(db, service):
    from src.models.tempo_forecast_record import TempoForecastRecord
    from src.services.tempo_forecast_history import record_forecasts
    payload = await construire_payload(service, publies={"2026-12-13": "WHITE"})
    assert await record_forecasts(db, payload, REFERENCE) == 2
    payload["forecasts"][1]["probability_blue"] = 42.0
    assert await record_forecasts(db, payload, REFERENCE) == 2
    lignes = (await db.execute(select(TempoForecastRecord).order_by(TempoForecastRecord.horizon))).scalars().all()
    assert len(lignes) == 2
    assert [ligne.horizon for ligne in lignes] == [2, 3]
    assert lignes[0].reference_date == REFERENCE
    assert lignes[0].target_date == date(2026, 12, 14)
    assert lignes[0].probability_blue == 42.0
    assert lignes[0].model_version == tempo_forecast.MODEL_VERSION
    assert lignes[0].computed_at.utcoffset() is not None
    for cle in ("consumption_mw", "solar_mw", "wind_mw", "has_generation", "blue_remaining", "white_remaining", "red_remaining"):
        assert getattr(lignes[0], cle) == payload["forecasts"][1]["factors"][cle]
    for cle in ("probability_white", "probability_red", "most_likely", "forecast_type", "normalized_consumption", "threshold_white_red", "threshold_red"):
        assert getattr(lignes[0], cle) == payload["forecasts"][1][cle]


async def test_enregistrement_conserve_deux_versions(db, service, monkeypatch):
    from src.models.tempo_forecast_record import TempoForecastRecord
    from src.services.tempo_forecast_history import record_forecasts
    payload = await construire_payload(service, jours=1)
    monkeypatch.setattr(tempo_forecast, "MODEL_VERSION", "version-a")
    assert await record_forecasts(db, payload, REFERENCE) == 1
    monkeypatch.setattr(tempo_forecast, "MODEL_VERSION", "version-b")
    assert await record_forecasts(db, payload, REFERENCE) == 1
    lignes = (await db.execute(select(TempoForecastRecord))).scalars().all()
    assert {ligne.model_version for ligne in lignes} == {"version-a", "version-b"}


async def test_erreur_base_rollback_et_journalisation(db, service, caplog, monkeypatch):
    from src.services.tempo_forecast_history import record_forecasts
    payload = await construire_payload(service, jours=1)
    rollback = AsyncMock(wraps=db.rollback)
    monkeypatch.setattr(db, "commit", AsyncMock(side_effect=RuntimeError("base indisponible")))
    monkeypatch.setattr(db, "rollback", rollback)
    assert await record_forecasts(db, payload, REFERENCE) == 0
    rollback.assert_awaited_once()
    assert "base indisponible" in caplog.text


async def test_rapport_justesse_brier_groupes_et_jours_non_publies(db):
    from src.models.tempo_forecast_record import TempoForecastRecord
    from src.services.tempo_forecast_history import accuracy_report
    # Deux lignes pour v1/J+1, une correcte, une incorrecte. Brier = (0,14 + 1,14) / 2.
    for ref, cible, version, horizon, probs, couleur in [
        (date(2026, 12, 1), date(2026, 12, 2), "v1", 1, (70., 20., 10.), TempoColor.BLUE),
        (date(2026, 12, 2), date(2026, 12, 3), "v1", 1, (70., 20., 10.), TempoColor.WHITE),
        (date(2026, 12, 1), date(2026, 12, 3), "v1", 2, (0., 100., 0.), TempoColor.WHITE),
        (date(2026, 12, 1), date(2026, 12, 2), "v2", 1, (100., 0., 0.), TempoColor.BLUE),
        (date(2026, 12, 4), date(2026, 12, 5), "v1", 1, (100., 0., 0.), None),
    ]:
        db.add(TempoForecastRecord(reference_date=ref, target_date=cible, horizon=horizon, model_version=version,
            probability_blue=probs[0], probability_white=probs[1], probability_red=probs[2],
            most_likely=("BLUE", "WHITE", "RED")[probs.index(max(probs))], forecast_type="D-1",
            blue_remaining=300, white_remaining=43, red_remaining=22, has_generation=False,
            computed_at=datetime.fromisoformat("2026-12-01T12:00:00+00:00")))
        if couleur and not await db.get(TempoDay, cible.isoformat()):
            db.add(TempoDay(id=cible.isoformat(), date=datetime.combine(cible, datetime.min.time()), color=couleur))
            await db.flush()
    await db.commit()
    rapport = await accuracy_report(db, min_samples=2)
    assert rapport["min_samples"] == 2
    lignes = {(r["model_version"], r["horizon"]): r for r in rapport["rows"]}
    assert set(lignes) == {("v1", 1), ("v1", 2), ("v2", 1)}
    assert lignes[("v1", 1)]["n"] == 2
    assert lignes[("v1", 1)]["accuracy"] == pytest.approx(0.5)
    assert lignes[("v1", 1)]["brier"] == pytest.approx(0.64)
    assert lignes[("v1", 1)]["reliable"] is True
    for cle in (("v1", 2), ("v2", 1)):
        assert lignes[cle]["n"] == 1
        assert lignes[cle]["accuracy"] == pytest.approx(1.0)
        assert lignes[cle]["brier"] == pytest.approx(0.0)
        assert lignes[cle]["reliable"] is False


@pytest.fixture
def app(monkeypatch, service):
    monkeypatch.setattr(cache_service, "redis_client", FauxValkey())
    async def jours(*args, **kwargs):
        return []
    monkeypatch.setattr(tempo.rte_service, "get_tempo_days", jours)
    application = FastAPI()
    application.include_router(tempo.router, prefix="/api")
    application.dependency_overrides[get_db] = lambda: object()
    return application


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_route_accuracy_publique(client, monkeypatch):
    history = importlib.import_module("src.services.tempo_forecast_history")
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", True)
    rapport = {"min_samples": 30, "rows": []}
    calcul = AsyncMock(return_value=rapport)
    monkeypatch.setattr(history, "accuracy_report", calcul)
    reponse = await client.get("/api/tempo/forecast/accuracy")
    assert reponse.status_code == 200
    assert reponse.json()["success"] is True
    assert reponse.json()["data"] == rapport
    calcul.assert_awaited_once()


async def test_route_accuracy_client_relaie_la_passerelle(client, monkeypatch):
    # Le client n'enregistre rien : sa mesure locale serait toujours vide, il lit celle de la passerelle.
    from src.adapters import myelectricaldata
    history = importlib.import_module("src.services.tempo_forecast_history")
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    calcul = AsyncMock()
    monkeypatch.setattr(history, "accuracy_report", calcul)
    rapport = {"min_samples": 30, "rows": [{"model_version": "2.42.0", "horizon": 1, "n": 40}]}
    adapter = SimpleNamespace(get_tempo_forecast_accuracy=AsyncMock(return_value={"success": True, "data": rapport}))
    monkeypatch.setattr(myelectricaldata, "get_med_adapter", lambda: adapter)
    reponse = (await client.get("/api/tempo/forecast/accuracy")).json()
    assert reponse == {**reponse, "success": True, "data": rapport}
    calcul.assert_not_awaited()


@pytest.mark.parametrize("erreur", [False, True])
async def test_route_serveur_enregistre_et_tolere_erreur(client, monkeypatch, erreur):
    history = importlib.import_module("src.services.tempo_forecast_history")
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", True)
    enregistrer = AsyncMock(side_effect=RuntimeError("historique indisponible") if erreur else None)
    monkeypatch.setattr(history, "record_forecasts", enregistrer)
    reponse = (await client.get("/api/tempo/forecast", params={"days": 2, "force_refresh": "true"})).json()
    assert reponse["success"] is True
    assert len(reponse["data"]["forecasts"]) == 2
    enregistrer.assert_awaited_once()
    args, kwargs = enregistrer.await_args
    assert args[1] == reponse["data"]
    assert (args[2] if len(args) > 2 else kwargs["reference_date"]) == date.today()


async def test_route_client_ne_persiste_pas(client, monkeypatch):
    from src.adapters import myelectricaldata
    history = importlib.import_module("src.services.tempo_forecast_history")
    enregistrer = AsyncMock()
    monkeypatch.setattr(history, "record_forecasts", enregistrer)
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    adapter = SimpleNamespace(get_tempo_forecast=AsyncMock(return_value={"success": True, "data": {"forecasts": []}}))
    monkeypatch.setattr(myelectricaldata, "get_med_adapter", lambda: adapter)
    reponse = (await client.get("/api/tempo/forecast", params={"force_refresh": "true"})).json()
    assert reponse["success"] is True
    enregistrer.assert_not_awaited()


async def test_scheduler_enregistre_une_iteration(monkeypatch, service):
    history = importlib.import_module("src.services.tempo_forecast_history")
    enregistrer = AsyncMock()
    monkeypatch.setattr(history, "record_forecasts", enregistrer)
    db = object()
    contexte = MagicMock()
    contexte.__aenter__ = AsyncMock(return_value=db)
    contexte.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(scheduler, "async_session_maker", lambda: contexte)
    monkeypatch.setattr(scheduler, "should_refresh", AsyncMock(return_value=True))
    monkeypatch.setattr(scheduler, "update_refresh_time", AsyncMock())
    monkeypatch.setattr(tempo_forecast, "load_season_days", AsyncMock(return_value=({"BLUE": 0, "WHITE": 0, "RED": 0}, {})))
    monkeypatch.setattr(cache_service, "redis_client", FauxValkey())
    monkeypatch.setattr(scheduler.asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await scheduler.refresh_tempo_forecast_cache_task()
    enregistrer.assert_awaited_once()
    args, kwargs = enregistrer.await_args
    assert args[0] is db
    assert len(args[1]["forecasts"]) == 6
    assert (args[2] if len(args) > 2 else kwargs["reference_date"]) == date.today()


def test_migration_tete_unique_et_upgrade_idempotent(monkeypatch):
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    assert len(scripts.get_heads()) == 1
    # La migration MED-238 n'est plus la tête depuis qu'une autre s'y est ajoutée (MED-249) : on la vise par son id.
    tete = scripts.get_revision("e6a2c8f4b1d7")
    assert tete.revision != "d5f1b7c3e9a2"
    assert tete.down_revision == "d5f1b7c3e9a2"
    spec = importlib.util.spec_from_file_location("migration_med238", Path(tete.path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        operations = Operations(MigrationContext.configure(conn))
        monkeypatch.setattr(module, "op", operations)
        module.upgrade()
        assert inspect(conn).has_table("tempo_forecast_records")
        module.upgrade()
    engine.dispose()


async def test_non_regression_couleur_publiee(service):
    prevision = (await service.get_forecasts(1, 0, 0, 0, reference_date=date(2026, 12, 13),
                                            published_colors={"2026-12-14": "WHITE"}))[0]
    assert (prevision.probability_blue, prevision.probability_white, prevision.probability_red) == (0.0, 100.0, 0.0)
    assert prevision.most_likely == "WHITE"
    assert prevision.forecast_type == "RTE_PUBLISHED"


async def test_non_regression_dimanche_bleu(service):
    prevision = (await service.get_forecasts(1, 0, 0, 0, reference_date=REFERENCE))[0]
    assert (prevision.probability_blue, prevision.probability_white, prevision.probability_red) == (100.0, 0.0, 0.0)
    assert prevision.most_likely == "BLUE"


async def test_historique_lignes_au_format_du_rejeu(db, service):
    from src.services.tempo_forecast_history import history_rows, record_forecasts
    payload = await construire_payload(service, jours=3)
    assert await record_forecasts(db, payload, REFERENCE) == 3
    # Seul le 14/12 a une couleur publiée : le 13 et le 15 ne sont pas comparables.
    db.add(TempoDay(id="2026-12-14", date=datetime(2026, 12, 14), color=TempoColor.WHITE))
    await db.commit()
    lignes = await history_rows(db)
    assert [(ligne["date"], ligne["h"], ligne["real"]) for ligne in lignes] == [("2026-12-14", 2, "WHITE")]
    prevue = payload["forecasts"][1]
    assert lignes[0]["p"] == {c: prevue[f"probability_{c.lower()}"] for c in ("BLUE", "WHITE", "RED")}
    assert lignes[0]["thr_wr"] == prevue["threshold_white_red"]
    assert lignes[0]["factors"]["red_remaining"] == prevue["factors"]["red_remaining"]
    assert await history_rows(db, model_version="autre") == []


async def test_route_historique_serveur_seulement(client, monkeypatch):
    history = importlib.import_module("src.services.tempo_forecast_history")
    lignes = AsyncMock(return_value=[{"date": "2026-12-14"}])
    monkeypatch.setattr(history, "history_rows", lignes)
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    assert (await client.get("/api/tempo/forecast/history")).json()["success"] is False
    lignes.assert_not_awaited()
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", True)
    reponse = (await client.get("/api/tempo/forecast/history", params={"model_version": "2.42.0"})).json()
    assert reponse["data"] == {"rows": [{"date": "2026-12-14"}]}
    assert lignes.await_args.args[1] == "2.42.0"


async def test_eolien_terrestre_et_en_mer_additionnes(service, monkeypatch):
    # Moyenne PAR type puis somme : 2000 + 500 MW, pas leur moyenne commune (1250).
    jours = ["2026-12-14T12:00:00+01:00", "2026-12-14T13:00:00+01:00"]
    async def production(*args):
        return [{"production_type": type_, "values": [{"start_date": j, "value": v} for j in jours]}
                for type_, v in [("WIND_ONSHORE", 2000.0), ("WIND_OFFSHORE", 500.0), ("SOLAR", 800.0)]]
    async def conso(*args):
        return [{"type": "D-1", "values": _heures("2026-12-14", JOURNEE, 60000.0)}]
    monkeypatch.setattr(service, "fetch_generation_forecast", production)
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    prevision = (await service.get_forecasts(2, 0, 0, 0, reference_date=REFERENCE))[1]
    assert prevision.factors["wind_mw"] == 2500.0
    assert prevision.factors["solar_mw"] == 800.0
    attendu = (60000.0 - 2500.0 - 800.0 - tempo_forecast.NORMALIZATION_OFFSET) / tempo_forecast.NORMALIZATION_SCALE
    assert prevision.normalized_consumption == pytest.approx(attendu, abs=1e-3)


@pytest.mark.parametrize("jour, exclu", [
    (date(2026, 12, 24), True), (date(2026, 12, 31), True), (date(2025, 12, 31), False),
    (date(2026, 12, 25), True), (date(2027, 1, 1), True), (date(2026, 11, 11), True),
    (date(2027, 3, 29), True), (date(2026, 12, 23), False), (date(2027, 1, 4), False),
])
def test_jours_jamais_rouges(jour, exclu):
    assert tempo_forecast.is_red_excluded_day(jour) is exclu


async def test_ferie_jamais_rouge_mais_blanc_possible(service):
    # 24/12/2026, jeudi d'hiver, consommation très forte : ni rouge ni bleu forcé.
    service_ = tempo_forecast.tempo_forecast_service
    bleu, blanc, rouge = service_.calculate_probabilities(
        3.0, 0.5, 1.0, 115, True, False, 200, 30, 20, target_date=date(2026, 12, 24), has_generation=True)
    assert rouge == 0.0
    assert blanc > 50.0
    bleu, blanc, rouge = service_.calculate_probabilities(
        3.0, 0.5, 1.0, 114, True, False, 200, 30, 20, target_date=date(2026, 12, 23), has_generation=True)
    assert rouge > 0.0


def test_script_fit_memes_jours_exclus():
    spec = importlib.util.spec_from_file_location("tempo_fit", Path("scripts/tempo_fit.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    jour = date(2025, 9, 1)
    while jour < date(2028, 9, 1):
        assert module.is_red_excluded(jour) == tempo_forecast.is_red_excluded_day(jour), jour
        jour = date.fromordinal(jour.toordinal() + 1)


async def test_journee_tempo_6h_6h_et_priorite_des_sources(service, monkeypatch):
    # 14/12 05 h compte pour le 13 ; nuit du 15 (D-2) compte pour le 14 ; à horodatage égal, D-1 l'emporte.
    async def conso(*args):
        return [
            {"type": "D-1", "values": [
                *_heures("2026-12-13", JOURNEE, 90000.0),
                {"start_date": "2026-12-14T05:00:00+01:00", "value": 103000.0},
                *_heures("2026-12-14", JOURNEE, 60000.0),
            ]},
            {"type": "D-2", "values": [
                {"start_date": "2026-12-14T12:00:00+01:00", "value": 10000.0},
                *_heures("2026-12-15", NUIT, 42000.0),
                *_heures("2026-12-15", JOURNEE, 72000.0),
            ]},
        ]
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    previsions = await service.get_forecasts(3, 0, 0, 0, reference_date=REFERENCE)
    assert previsions[0].factors["consumption_mw"] == 91000.0  # (12 x 90000 + 103000) / 13
    assert previsions[1].factors["consumption_mw"] == 54000.0  # (12 x 60000 + 6 x 42000) / 18, pas 10000
    assert previsions[1].forecast_type == "D-1"
    # 15/12 : nuit du 16 inconnue, persistance de la nuit du 15 : (12 x 72000 + 6 x 42000) / 18
    assert previsions[2].factors["consumption_mw"] == 62000.0


async def test_nuit_suivante_absente_persistance_de_la_nuit(service, monkeypatch):
    # Revue MED-238 : D-2 horaire sur le 14 (J+2), hebdomadaire JOURNALIÈRE le 15. Sans valeur
    # horaire de 0-6 h le 15, la journée Tempo du 14 ne garde pas que 6 h-24 h (heures pleines) :
    # elle reprend la nuit du 14 (persistance), comme le rejeu.
    async def conso(*args):
        return [
            {"type": "D-1", "values": [*_heures("2026-12-13", NUIT, 40000.0), *_heures("2026-12-13", JOURNEE, 60000.0)]},
            {"type": "D-2", "values": [*_heures("2026-12-14", NUIT, 45000.0), *_heures("2026-12-14", JOURNEE, 75000.0)]},
        ]
    async def hebdo():
        return [{"values": [{"start_date": "2026-12-15T00:00:00+01:00", "end_date": "2026-12-16T00:00:00+01:00",
                             "value": 65000.0}]}]
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    monkeypatch.setattr(service, "fetch_weekly_forecast", hebdo)
    previsions = await service.get_forecasts(3, 0, 0, 0, reference_date=REFERENCE)
    assert previsions[0].factors["consumption_mw"] == 55000.0  # 13/12 : (12 x 60000 + 6 x 45000) / 18, nuit réelle du 14
    assert previsions[1].factors["consumption_mw"] == 65000.0  # 14/12 : (12 x 75000 + 6 x 45000) / 18, pas 75000
    assert previsions[2].factors["consumption_mw"] == 65000.0  # 15/12 : valeur journalière seule


@pytest.mark.parametrize("debut, attendu", [
    ("2026-12-15T05:59:00+01:00", "2026-12-14"), ("2026-12-15T06:00:00+01:00", "2026-12-15"),
    ("2026-12-15T04:30:00+00:00", "2026-12-14"), ("2026-03-29T05:00:00+02:00", "2026-03-28"),
])
def test_journee_tempo_d_un_horodatage(debut, attendu):
    assert tempo_forecast.tempo_day_of(debut, 6) == attendu
    # 0 h = jour civil de Paris (04:30 UTC = 05:30 Paris le 15)
    assert tempo_forecast.tempo_day_of(debut, 0) == ("2026-03-29" if debut.startswith("2026-03") else "2026-12-15")


async def test_valeur_hebdomadaire_journaliere_garde_son_jour(service, monkeypatch):
    # Pas d'un jour (00:00 -> 00:00) : ne pas la décaler sur la veille par la journée 6 h-6 h.
    async def hebdo():
        return [{"values": [{"start_date": "2026-12-16T00:00:00+01:00", "end_date": "2026-12-17T00:00:00+01:00",
                             "value": 65000.0}]}]
    monkeypatch.setattr(service, "fetch_weekly_forecast", hebdo)
    previsions = await service.get_forecasts(4, 0, 0, 0, reference_date=REFERENCE)
    assert previsions[3].date == "2026-12-16"
    assert previsions[3].factors["consumption_mw"] == 65000.0
    assert previsions[2].factors["consumption_mw"] is None


def _tempo_fit():
    spec = importlib.util.spec_from_file_location("tempo_fit", Path("scripts/tempo_fit.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ligne_fit(jour: str, h: int, real: str, gen: bool) -> dict:
    return {"date": jour, "h": h, "real": real, "norm": 0.5, "thr_wr": 0.0, "thr_r": 1.0,
            "p": {"BLUE": 50.0, "WHITE": 30.0, "RED": 20.0},
            "factors": {"has_generation": gen, "red_remaining": 10, "white_remaining": 20}}


def test_fit_categorie_non_apprise_ecartee_sans_keyerror():
    # Revue MED-238 : apprentissage sans ligne « avec production », test qui en contient.
    fit = _tempo_fit()
    variante = fit.Variant((46050.0, 2160.0), None, True)
    variante.train([_ligne_fit("2025-12-02", 2, c, False) for c in ("BLUE", "WHITE", "BLUE", "RED")])
    assert True not in variante.params
    lignes = [_ligne_fit("2026-12-01", 1, "WHITE", True), _ligne_fit("2026-12-02", 2, "BLUE", False)]
    rapport = fit.report(lignes, variante, (2026,))
    assert rapport["2026-2027 J+1"]["non_evaluees"] == 1
    assert rapport["2026-2027 J+1"]["variante"] == {"n": 0}
    assert rapport["2026-2027 J+2..6"]["variante"]["n"] == 1


def test_fit_historique_a_plusieurs_versions_refuse(monkeypatch):
    fit = _tempo_fit()
    corps = {"success": True, "data": {"rows": [
        {**_ligne_fit("2026-12-01", 1, "BLUE", True), "model_version": v} for v in ("2026.12.13", "2027.01.10")
    ]}}

    class Reponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return json.dumps(corps).encode()

    monkeypatch.setattr(fit.urllib.request, "urlopen", lambda *a, **k: Reponse())
    with pytest.raises(SystemExit, match="--model-version"):
        fit.load_rows(None, "https://exemple.invalid/api", None)


def _demi_heures(jour: str, nuit: float, journee: float) -> list[dict]:
    """48 demi-heures d'un jour civil (format de l'hebdomadaire RTE) : nuit avant 6 h, journee ensuite."""
    debut = datetime.fromisoformat(f"{jour}T00:00:00+01:00")
    valeurs = []
    for i in range(48):
        instant = debut + timedelta(minutes=30 * i)
        valeurs.append({"start_date": instant.isoformat(), "end_date": (instant + timedelta(minutes=30)).isoformat(),
                        "value": nuit if instant.hour < 6 else journee})
    return valeurs


async def test_nuit_avant_publication_rte_journees_partielles_estimees(service, monkeypatch):
    # Données réelles relevées en prod le 14/12 à 00:38 (2.44.0) : D-1 du 15 réduite à UN point (00:00),
    # D-2 du 16 vide, hebdomadaire à partir du 17. La journée Tempo du 16 ne doit pas être calculée sur
    # les seules heures 0-6 h du 17 (biais vers le bleu) : J+1 et J+2 restent estimés par le stock.
    async def conso(*args):
        return [
            {"type": "D-1", "values": [{"start_date": "2026-12-15T00:00:00+01:00",
                                        "end_date": "2026-12-15T01:00:00+01:00", "value": 62000.0}]},
            {"type": "D-2", "values": []},
        ]
    async def hebdo():
        return [{"values": _demi_heures(jour, 50000.0, 70000.0)} for jour in ("2026-12-17", "2026-12-18", "2026-12-19")]
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    monkeypatch.setattr(service, "fetch_weekly_forecast", hebdo)
    previsions = await service.get_forecasts(4, 0, 0, 0, reference_date=date(2026, 12, 14))
    assert [p.date for p in previsions] == ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    for jour in previsions[:2]:
        assert jour.factors["consumption_mw"] is None
        assert jour.forecast_type == "ESTIMATED"
    # 17 : 36 demi-heures de 6 h-24 h à 70000 et les 12 de 0-6 h du 18 à 50000 : journée Tempo complète
    assert previsions[2].forecast_type == "WEEKLY"
    assert previsions[2].factors["consumption_mw"] == 65000.0


async def test_journee_tempo_avec_trop_peu_d_heures_du_jour_estimee(service, monkeypatch):
    # Publication partielle : moins de 12 heures COUVERTES du jour lui-même (6 h-24 h) -> pas de
    # consommation. La couverture suit end_date : 12 demi-heures éparses (une par heure de 6 h à 18 h)
    # ne couvrent que 6 h (revue Codex) ; 24 demi-heures contiguës de 6 h à 18 h en couvrent 12.
    def valeurs(jour: str, debuts, minutes: int) -> list[dict]:
        resultat = []
        for debut in debuts:
            instant = datetime.fromisoformat(f"{jour}T06:00:00+01:00") + timedelta(minutes=debut)
            resultat.append({"start_date": instant.isoformat(),
                             "end_date": (instant + timedelta(minutes=minutes)).isoformat(), "value": 60000.0})
        return resultat
    async def conso(*args):
        return [
            {"type": "D-1", "values": [
                *valeurs("2026-12-13", range(0, 11 * 60, 60), 60),  # 11 heures pleines : partielle
                *valeurs("2026-12-14", range(0, 12 * 60, 60), 30),  # 12 demi-heures éparses = 6 h : partielle
                *valeurs("2026-12-16", range(0, 12 * 60, 60), 60),  # 12 heures pleines : retenue
            ]},
            {"type": "D-2", "values": valeurs("2026-12-15", range(0, 12 * 60, 30), 30)},  # 24 demi-heures = 12 h
        ]
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    previsions = await service.get_forecasts(4, 0, 0, 0, reference_date=REFERENCE)
    for jour in previsions[:2]:
        assert jour.factors["consumption_mw"] is None
        assert jour.forecast_type == "ESTIMATED"
    assert previsions[2].factors["consumption_mw"] == 60000.0
    assert previsions[2].forecast_type == "D-2"
    assert previsions[3].factors["consumption_mw"] == 60000.0
    assert previsions[3].forecast_type == "D-1"


def test_couverture_en_quarts_d_heure():
    # end_date absente : une heure ; pas de 15 min : un quart d'heure ; heure d'hiver/été sans effet.
    assert len(tempo_forecast.coverage_slots("2026-12-14T06:00:00+01:00", None)) == 4
    assert len(tempo_forecast.coverage_slots("2026-12-14T06:00:00+01:00", "2026-12-14T06:15:00+01:00")) == 1
    assert len(tempo_forecast.coverage_slots("2026-12-14T06:00:00+01:00", "2026-12-14T06:30:00+01:00")) == 2
    assert len(tempo_forecast.coverage_slots("2026-12-14T06:00:00+01:00", "illisible")) == 4
    assert len(tempo_forecast.coverage_slots("2026-12-14T06:00:00", "2026-12-14T08:00:00")) == 8
