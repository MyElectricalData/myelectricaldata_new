"""MED-233 : état géré par le serveur, export planifié et route de rattrapage."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from src.models.client_mode import ExportType
from src.routers import export as routes
from src.scheduler import SyncScheduler
from src.services.exporters.victoriametrics import VictoriaMetricsExporter

PDL = "12345678901234"
ANCIEN = {"cursor": "2026-01-01T00:00:00+00:00", "series": [f"{PDL}:consumption:daily"]}
NOUVEAU = {"cursor": "2026-02-01T00:00:00+00:00", "series": [f"{PDL}:consumption:daily"]}


def configuration(**modifications):
    valeurs = dict(id="id", name="VM", export_type=ExportType.VICTORIAMETRICS,
                   config={"url": "http://vm.test", "database": "energie", "export_state": ANCIEN, "autre": "valeur"},
                   usage_point_ids=[PDL], is_enabled=True, export_interval_minutes=60, next_export_at=None,
                   last_export_at=None, last_export_status=None, last_export_error=None, export_count=0,
                   export_consumption=False, export_production=True, export_detailed=True)
    valeurs.update(modifications)
    return SimpleNamespace(**valeurs)


def session(config):
    """Fausse session : la config pour `scalar_one_or_none`, le PDL de la config pour une liste de PDL.

    Ainsi la route peut lire ses PDL en base (comme `run_export`) ou prendre `config.usage_point_ids`.
    """
    db = MagicMock()
    pdls = [SimpleNamespace(usage_point_id=PDL, is_active=True)]
    db.execute = AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: config,
                                                       scalars=lambda: SimpleNamespace(all=lambda: pdls)))
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    return db


def resultat():
    return dict(consumption=0, production=1, stats=1, tempo=0, ecowatt=0, errors=[], batches=1, export_state=NOUVEAU)


async def test_planificateur_utilise_export_complet_et_enregistre_etat(monkeypatch):
    config = configuration()
    original = config.config
    db = session(config)
    reponses = iter([[config], [], []])
    db.execute.side_effect = lambda stmt: SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: next(reponses, []))
    )

    class Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("src.models.database.async_session_maker", lambda: Session())
    monkeypatch.setattr(SyncScheduler, "_export_usage_point_ids", AsyncMock(return_value=[PDL]))
    monkeypatch.setattr("src.services.exporters.base.pdls_without_consumption", AsyncMock(return_value=set()))
    run = AsyncMock(return_value=resultat())
    consommation, production = AsyncMock(return_value=0), AsyncMock(return_value=0)
    monkeypatch.setattr(VictoriaMetricsExporter, "run_full_export", run)
    monkeypatch.setattr(VictoriaMetricsExporter, "export_consumption", consommation)
    monkeypatch.setattr(VictoriaMetricsExporter, "export_production", production)
    await SyncScheduler()._run_scheduled_exports()
    run.assert_awaited_once_with(db, [PDL], export_consumption=False, export_production=True,
                                export_detailed=True, export_state=ANCIEN)
    consommation.assert_not_awaited()
    production.assert_not_awaited()
    assert config.config is not original
    assert config.config["export_state"] == NOUVEAU and config.config["autre"] == "valeur"


@pytest.mark.parametrize("changement,attendu", [
    ({}, ANCIEN),
    ({"export_state": {"cursor": "forgé", "series": []}}, ANCIEN),
    ({"url": "http://autre.test"}, None),
    ({"database": "autre"}, None),
])
async def test_mise_a_jour_protege_etat_et_reinitialise_si_cible_change(changement, attendu):
    config = configuration()
    donnees = {"url": "http://vm.test", "database": "energie", **changement}
    await routes.update_export_config("id", routes.ExportConfigUpdate(config=donnees), session(config))
    assert config.config.get("export_state") == attendu
    if attendu is None:
        assert "export_state" not in config.config


async def test_export_manuel_transmet_colonnes_et_enregistre_nouveau_dict(monkeypatch):
    config = configuration()
    original = config.config
    db = session(config)
    run = AsyncMock(return_value=resultat())
    monkeypatch.setattr(VictoriaMetricsExporter, "run_full_export", run)
    await routes._run_victoriametrics_full_export(config, db, [PDL])
    run.assert_awaited_once_with(db, [PDL], export_consumption=False, export_production=True,
                                export_detailed=True, export_state=ANCIEN)
    assert config.config is not original
    assert config.config["export_state"] == NOUVEAU and config.config["autre"] == "valeur"


@pytest.mark.parametrize("config, debut, fin, code", [
    (None, None, None, 404),
    (configuration(export_type=ExportType.MQTT), None, None, 400),
    (configuration(), date(2026, 2, 1), date(2026, 1, 1), 400),
])
async def test_backfill_refuse_configuration_ou_dates_invalides(config, debut, fin, code):
    from src.routers.export import ExportBackfillRequest, backfill_export
    with pytest.raises(HTTPException) as exc:
        await backfill_export("id", ExportBackfillRequest(start=debut, end=fin), session(config))
    assert exc.value.status_code == code


async def test_backfill_transmet_bornes_et_cases_sans_modifier_etat(monkeypatch):
    from src.routers.export import ExportBackfillRequest, backfill_export
    config = configuration()
    original = dict(config.config)
    db = session(config)
    run = AsyncMock(return_value=dict(consumption=0, production=1, hchp=0, batches=1, errors=[]))
    monkeypatch.setattr(VictoriaMetricsExporter, "run_backfill", run, raising=False)
    debut, fin = date(2024, 1, 1), date(2024, 1, 31)
    await backfill_export("id", ExportBackfillRequest(start=debut, end=fin), db)
    run.assert_awaited_once_with(db, [PDL], start=debut, end=fin, export_consumption=False,
                                export_production=True, export_detailed=True, hchp_only=False)
    assert config.config == original and config.config["export_state"] == ANCIEN



async def test_backfill_hchp_seul_transmis_et_compte(monkeypatch):
    """Revue MED-253 : la route transmet hchp_only et rend le nombre de points HC/HP renvoyes"""
    from src.routers.export import ExportBackfillRequest, backfill_export
    config = configuration()
    db = session(config)
    run = AsyncMock(return_value=dict(consumption=0, production=0, hchp=48, batches=1, errors=[]))
    monkeypatch.setattr(VictoriaMetricsExporter, "run_backfill", run, raising=False)
    reponse = await backfill_export("id", ExportBackfillRequest(hchp_only=True), db)
    assert run.await_args.kwargs["hchp_only"] is True
    assert reponse["data"]["hchp_metrics"] == 48

async def test_export_manuel_pendant_synchro_envoie_mais_garde_ancien_etat(monkeypatch):
    """Revue MED-233 : le bouton Lancer pendant une synchro ne déplace pas le curseur

    Une transaction de synchro encore ouverte peut porter des relevés horodatés avant le nouveau curseur
    mais commités après : enregistrer ce curseur les sauterait pour de bon. Le passage envoie quand même,
    et le passage suivant (hors synchro) repart de l'ancien curseur.
    """
    from src.scheduler import scheduler

    config = configuration()
    db = session(config)
    run = AsyncMock(return_value=resultat())
    monkeypatch.setattr(VictoriaMetricsExporter, "run_full_export", run)
    await scheduler._sync_lock.acquire()
    try:
        reponse = await routes._run_victoriametrics_full_export(config, db, [PDL])
    finally:
        scheduler._sync_lock.release()
    run.assert_awaited_once()
    assert reponse["success"] is True
    assert config.config["export_state"] == ANCIEN
