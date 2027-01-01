"""MED-328, statut des exports HA et conservation du dernier constat Énergie."""

import json
from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from src.models.client_mode import ExportConfig, ExportType
from src.routers import export as routes
from src.scheduler import SyncScheduler
from src.services.exporters.home_assistant import HomeAssistantExporter

from .med293_support import PRM, client_local as client_local

EXPORTS = ("executer", "executer-flux", "planificateur")
CHEMINS = (*EXPORTS, "importer", "importer-flux")
ANCIEN = {"at": "2025-01-01T12:00:00Z", "warnings": ["ancienne alerte"], "notices": ["ancienne information"]}
ALERTE = f"{PRM} : il manque 1 jour de consommation le 02/12/2026"
INFO = f"{PRM} : 1 jour de production en attente le 14/12/2026"
REGLAGES = {"mqtt_enabled": False, "energy_enabled": True, "ha_url": "http://ha.invalid", "ha_token": "jeton"}


@pytest.fixture
async def config(client):
    ligne = ExportConfig(
        id="ha", name="Maison", export_type=ExportType.HOME_ASSISTANT, usage_point_ids=[PRM],
        config={**REGLAGES, "series_changes": {PRM: "séries modifiées"}, "day_report": ANCIEN},
    )
    client.db.add(ligne)
    await client.db.commit()
    return ligne


async def fin_du_flux(reponse):
    evenements = [bloc async for bloc in reponse.body_iterator]
    assert evenements[-1].startswith("event: complete\n"), evenements
    return json.loads(evenements[-1].split("data: ", 1)[1])


def resultat(alertes, infos, *, reussi=True):
    return {
        "success": reussi, "message": "Terminé" if reussi else "Échec fictif",
        "consumption": 24 if reussi else 0, "cost": 0, "production": 0, "errors": [] if reussi else ["Échec fictif"],
        "warnings": ["autre avertissement", *alertes], "notices": infos, "incomplete": bool(alertes),
        "day_report": {"warnings": alertes, "notices": infos},
    }


async def passage(db, config, chemin, import_energie, monkeypatch):
    # Seul l'import WebSocket est simulé. Le véritable export agrège les erreurs éventuelles.
    doublure = AsyncMock(return_value=import_energie)
    for methode in ("import_statistics", "import_statistics_with_progress"):
        monkeypatch.setattr(HomeAssistantExporter, methode, doublure)

    if chemin == "planificateur":
        await SyncScheduler()._run_export(db, config, run_mqtt=False)
    elif chemin == "executer":
        reponse = await routes._run_home_assistant_full_export(config, db, [PRM])
        assert reponse["success"], reponse
        assert reponse["data"]["details"]["energy_dashboard"] == import_energie
        assert bool(reponse["data"]["errors"]) == (not import_energie["success"])
    elif chemin == "executer-flux":
        fin = await fin_du_flux(await routes.run_export_stream(config.id, db))
        assert fin["energy_dashboard"] == import_energie
        assert bool(fin["errors"]) == (not import_energie["success"])
    elif chemin == "importer":
        reponse = await routes.import_ha_statistics(config.id, db=db)
        assert reponse["data"] == import_energie
    else:
        assert chemin == "importer-flux"
        assert await fin_du_flux(await routes.import_ha_statistics_stream(config.id, db=db)) == import_energie

    doublure.assert_awaited_once()
    await db.refresh(config)
    assert config.config["ha_token"] == "jeton"
    assert config.config["series_changes"] == {PRM: "séries modifiées"}


def verifier_constat(config, attendu):
    constat = config.config["day_report"]
    assert constat == {"at": constat["at"], **attendu}
    assert datetime.fromisoformat(constat["at"])
    assert constat["at"] != ANCIEN["at"]


@pytest.mark.parametrize("chemin", CHEMINS)
async def test_premiere_alerte_cree_le_constat_et_rend_l_export_partiel_sans_erreur(client, config, chemin, monkeypatch):
    config.config = {cle: valeur for cle, valeur in config.config.items() if cle != "day_report"}
    await client.db.commit()
    energie = resultat([ALERTE], [INFO])
    await passage(client.db, config, chemin, energie, monkeypatch)
    assert energie["errors"] == []
    if chemin in EXPORTS:
        assert config.last_export_status == "partial"
        assert config.last_export_error is None
    verifier_constat(config, energie["day_report"])


@pytest.mark.parametrize("chemin", CHEMINS)
async def test_echec_conserve_le_constat_puis_information_seule_le_remplace(client, config, chemin, monkeypatch):
    await passage(client.db, config, chemin, resultat([], [], reussi=False), monkeypatch)
    assert config.config["day_report"] == ANCIEN
    if chemin in EXPORTS:
        assert config.last_export_status == ("partial" if chemin == "planificateur" else "failed")
        assert "Échec fictif" in config.last_export_error

    energie = resultat([], [INFO])
    await passage(client.db, config, chemin, energie, monkeypatch)
    if chemin in EXPORTS:
        assert config.last_export_status == "success"
        assert config.last_export_error is None
    verifier_constat(config, energie["day_report"])


@pytest.mark.parametrize("chemin", CHEMINS)
async def test_constat_vide_supprime_la_cle_meme_si_autre_avertissement(client, config, chemin, monkeypatch):
    await passage(client.db, config, chemin, resultat([], []), monkeypatch)
    if chemin in EXPORTS:
        assert config.last_export_status == "success"
        assert config.last_export_error is None
    assert "day_report" not in config.config


@pytest.mark.parametrize("chemin", EXPORTS)
async def test_mqtt_seul_conserve_le_constat_et_en_tient_compte_si_energie_activee(client, config, chemin, monkeypatch):
    mqtt = AsyncMock(return_value={"consumption": 1, "tempo": 0, "errors": []})
    monkeypatch.setattr(HomeAssistantExporter, "run_full_export", mqtt)
    monkeypatch.setattr(HomeAssistantExporter, "run_full_export_with_progress", mqtt)
    cas = [(False, ["alerte"], "success"), (True, [], "success"), (True, ["alerte"], "partial")]
    for active, alertes, statut in cas:
        garde = {**ANCIEN, "warnings": alertes}
        config.config = {
            **config.config, "mqtt_enabled": True, "mqtt_broker": "mqtt.invalid",
            "energy_enabled": active, "day_report": garde,
        }
        await client.db.commit()
        if chemin == "planificateur":
            await SyncScheduler()._run_export(client.db, config, run_energy=False)
        elif chemin == "executer":
            reponse = await routes._run_home_assistant_full_export(config, client.db, [PRM])
            assert reponse["success"] and not reponse["data"]["errors"]
        else:
            fin = await fin_du_flux(await routes.run_export_stream(config.id, client.db))
            assert fin["success"] and not fin["errors"]
        await client.db.refresh(config)
        assert config.config["day_report"] == garde
        assert config.last_export_error is None
        assert config.last_export_status == statut


@pytest.mark.parametrize("fourni", [False, True], ids=["omis", "falsifie"])
async def test_put_garde_le_constat_du_serveur(client, config, fourni):
    saisie = {**REGLAGES, "ha_token": "nouveau"}
    if fourni:
        saisie["day_report"] = {**ANCIEN, "warnings": ["inventé"]}
    await routes.update_export_config(config.id, routes.ExportConfigUpdate(config=saisie), client.db)
    await client.db.refresh(config)
    assert config.config["ha_token"] == "nouveau"
    assert config.config["day_report"] == ANCIEN


@pytest.mark.parametrize(
    "changement,garde",
    [({"ha_url": "http://autre.invalid"}, False), ({"statistic_id_prefix": "autre"}, False),
     ({"ha_url": "http://ha.invalid/", "statistic_id_prefix": "myelectricaldata"}, True)],
    ids=["adresse", "prefixe", "meme-cible"],
)
async def test_put_retire_le_constat_d_une_autre_cible(client, config, changement, garde):
    """Le conseil d'import Complet de l'ancienne cible effacerait les séries de la nouvelle pour rien."""
    saisie = routes.ExportConfigUpdate(config={**REGLAGES, **changement})
    await routes.update_export_config(config.id, saisie, client.db)
    await client.db.refresh(config)
    assert ("day_report" in config.config) is garde
    assert config.config["series_changes"] == {PRM: "séries modifiées"}


async def test_creation_et_put_ne_peuvent_pas_inventer_un_constat(client):
    saisie = {**REGLAGES, "day_report": ANCIEN}
    creation = routes.ExportConfigCreate(name="Maison", export_type=ExportType.HOME_ASSISTANT, config=saisie)
    reponse = await routes.create_export_config(creation, client.db)
    identifiant = reponse["data"]["id"]
    ligne = await client.db.get(ExportConfig, identifiant)
    assert "day_report" not in ligne.config
    await routes.update_export_config(identifiant, routes.ExportConfigUpdate(config=saisie), client.db)
    await client.db.refresh(ligne)
    assert "day_report" not in ligne.config
