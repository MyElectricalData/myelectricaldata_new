"""Comportement attendu de l'export Home Assistant sans broker MQTT (MED-169)."""

import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.services.exporters.home_assistant import HomeAssistantExporter

PDL = "00000000000000"
HA = {"ha_url": "http://ha.local:8123", "ha_token": "jeton"}
IMPORT = {"success": True, "consumption": 1, "cost": 0, "production": 0}


def exporteur_sans_broker(**config):
    """Simule une configuration enregistrée sans broker après construction réelle."""
    exporter = HomeAssistantExporter({"mqtt_broker": "broker.local", **config})
    exporter.config.pop("mqtt_broker", None)
    exporter.broker = None
    return exporter


def doublures(exporter, monkeypatch, reponse="auth_ok"):
    publications, messages = [], []
    client = MagicMock()

    async def publish(topic, payload, retain):
        publications.append((topic, payload, retain))

    client.publish = AsyncMock(side_effect=publish)

    @asynccontextmanager
    async def mqtt():
        yield client

    get_mqtt = AsyncMock(side_effect=mqtt)
    monkeypatch.setattr(exporter, "_get_mqtt_client", get_mqtt)
    ws = MagicMock()
    ws.recv = AsyncMock(side_effect=[
        json.dumps({"type": "auth_required"}),
        json.dumps({"type": reponse, "ha_version": "2026.9.4", "message": "Invalid access token"}),
    ])

    async def send(message):
        messages.append(json.loads(message))

    ws.send = AsyncMock(side_effect=send)

    @asynccontextmanager
    async def websocket():
        yield ws

    connect = MagicMock(side_effect=websocket)
    monkeypatch.setattr(exporter, "_ws_connect", connect)
    return publications, messages, get_mqtt, connect


def neutraliser_exports_mqtt(exporter, monkeypatch):
    for nom in (
        "_export_tempo_groups", "_export_zen_flex_group", "_export_ecowatt",
        "_export_linky_card_stats", "_export_consumption_stats", "_export_hp_hc_sensors",
        "_export_max_power_sensor", "_export_cost_sensors", "_export_production_stats",
    ):
        monkeypatch.setattr(exporter, nom, AsyncMock(return_value=0))


@pytest.mark.parametrize("options", [{}, {"mqtt_enabled": False}, {"mqtt_enabled": True}], ids=["defaut", "desactive", "active"])
async def test_construction_sans_broker(options):
    exporter = HomeAssistantExporter({**HA, **options})
    assert (exporter.broker, exporter.username, exporter.password) == (None, None, None)
    assert exporter.port == 1883
    assert exporter.use_tls is False


async def test_prefixe_invalide_reste_refuse_sans_broker():
    with pytest.raises(ValueError, match="entity_prefix"):
        HomeAssistantExporter({**HA, "entity_prefix": "a b"})


async def test_langue_inconnue_retombe_sur_fr_sans_broker():
    assert HomeAssistantExporter({**HA, "entity_language": "inconnue"}).entity_language == "fr"


async def test_construction_avec_broker_conserve_les_options():
    exporter = HomeAssistantExporter({"mqtt_broker": "broker", "mqtt_port": 8883, "mqtt_username": "user", "mqtt_password": "secret", "mqtt_use_tls": True, "entity_language": "en"})
    assert (exporter.broker, exporter.port, exporter.username, exporter.password, exporter.use_tls, exporter.entity_language) == ("broker", 8883, "user", "secret", True, "en")


async def test_connexion_mqtt_seul(monkeypatch):
    exporter = HomeAssistantExporter({"mqtt_broker": "broker"})
    publications, messages, _, connect = doublures(exporter, monkeypatch)
    assert await exporter.test_connection() is True
    assert publications == [(f"{exporter.prefix}/status", "online", True)]
    connect.assert_not_called()
    assert messages == []


@pytest.mark.parametrize("options", [{"mqtt_enabled": False}, {"mqtt_enabled": True}], ids=["mqtt_desactive", "broker_vide"])
async def test_connexion_energy_seul(monkeypatch, options):
    exporter = exporteur_sans_broker(**HA, **options)
    _, messages, mqtt, connect = doublures(exporter, monkeypatch)
    mqtt.side_effect = AssertionError("MQTT ne doit pas être appelé")
    assert await exporter.test_connection() is True
    mqtt.assert_not_awaited()
    connect.assert_called_once()
    assert messages == [{"type": "auth", "access_token": "jeton"}]
    assert exporter._ha_version == "2026.9.4"


async def test_connexion_mqtt_et_energy(monkeypatch):
    exporter = HomeAssistantExporter({"mqtt_broker": "broker", **HA})
    publications, messages, _, connect = doublures(exporter, monkeypatch)
    assert await exporter.test_connection() is True
    assert publications == [(f"{exporter.prefix}/status", "online", True)]
    connect.assert_called_once()
    assert messages == [{"type": "auth", "access_token": "jeton"}]
    assert exporter._ha_version == "2026.9.4"


@pytest.mark.parametrize("options", [{"energy_enabled": False, **HA}, {"ha_token": "jeton"}], ids=["energy_desactive", "url_absente"])
async def test_connexion_sans_service_disponible(monkeypatch, options):
    exporter = exporteur_sans_broker(mqtt_enabled=False, **options)
    _, _, mqtt, ws = doublures(exporter, monkeypatch)
    mqtt.side_effect = AssertionError("MQTT ne doit pas être appelé")
    with pytest.raises(ValueError) as erreur:
        await exporter.test_connection()
    assert "mqtt" in str(erreur.value).lower() and "energy dashboard" in str(erreur.value).lower()
    mqtt.assert_not_awaited()
    ws.assert_not_called()


async def test_connexion_energy_desactive_avec_broker(monkeypatch):
    exporter = HomeAssistantExporter({"mqtt_broker": "broker", **HA, "energy_enabled": False})
    publications, _, _, ws = doublures(exporter, monkeypatch)
    ws.side_effect = AssertionError("WebSocket ne doit pas être appelé")
    assert await exporter.test_connection() is True
    assert publications == [(f"{exporter.prefix}/status", "online", True)]
    ws.assert_not_called()


async def test_connexion_refuse_jeton_invalide(monkeypatch):
    exporter = HomeAssistantExporter({"mqtt_broker": "broker", **HA})
    doublures(exporter, monkeypatch, "auth_invalid")
    with pytest.raises(Exception, match="Invalid access token"):
        await exporter.test_connection()


@pytest.mark.parametrize("options", [{"mqtt_enabled": False, "mqtt_broker": "broker"}, {"mqtt_enabled": True}], ids=["desactive", "broker_vide"])
async def test_lecture_metriques_sans_mqtt_effectif(monkeypatch, options):
    exporter = HomeAssistantExporter(options) if options.get("mqtt_broker") else exporteur_sans_broker(**options)
    mqtt = AsyncMock(side_effect=AssertionError("MQTT ne doit pas être appelé"))
    monkeypatch.setattr(exporter, "_get_mqtt_client", mqtt)
    resultat = await exporter.read_metrics()
    mqtt.assert_not_awaited()
    assert resultat["success"] is False
    assert resultat["metrics"] == []
    assert resultat["errors"]
    assert resultat["message"] and "mqtt" in resultat["message"].lower()


@pytest.mark.parametrize("progression", [False, True], ids=["sans_progression", "avec_progression"])
async def test_export_energy_sans_broker(monkeypatch, progression):
    exporter = exporteur_sans_broker(**HA)
    _, _, mqtt, _ = doublures(exporter, monkeypatch)
    neutraliser_exports_mqtt(exporter, monkeypatch)
    importer = AsyncMock(return_value=IMPORT)
    monkeypatch.setattr(exporter, "import_statistics_with_progress" if progression else "import_statistics", importer)
    callback = AsyncMock()
    if progression:
        resultat = await exporter.run_full_export_with_progress(MagicMock(), [PDL], callback, run_mqtt=True, run_energy=True)
    else:
        resultat = await exporter.run_full_export(MagicMock(), [PDL], run_mqtt=True, run_energy=True)
    assert resultat["energy_dashboard"] == IMPORT
    assert not any(e.lower().startswith("mqtt:") for e in resultat["errors"])
    if progression:
        assert callback.await_args_list
        assert all(call.args[0]["total_steps"] == 1 for call in callback.await_args_list)
    importer.assert_awaited_once()
    mqtt.assert_not_awaited()


@pytest.mark.parametrize("progression", [False, True], ids=["sans_progression", "avec_progression"])
@pytest.mark.parametrize("desactive", [False, True], ids=["broker_manquant", "mqtt_desactive"])
async def test_export_mqtt_seul_sans_broker(monkeypatch, progression, desactive):
    exporter = exporteur_sans_broker(mqtt_enabled=not desactive)
    _, _, mqtt, _ = doublures(exporter, monkeypatch)
    neutraliser_exports_mqtt(exporter, monkeypatch)
    if progression:
        resultat = await exporter.run_full_export_with_progress(MagicMock(), [PDL], AsyncMock(), run_mqtt=True, run_energy=False)
    else:
        resultat = await exporter.run_full_export(MagicMock(), [PDL], run_mqtt=True, run_energy=False)
    if desactive:
        assert resultat["errors"] == []
    else:
        assert any(e.lower().startswith("mqtt:") and "broker" in e.lower() for e in resultat["errors"])
    mqtt.assert_not_awaited()


async def test_client_mqtt_sans_broker_leve_une_erreur_explicite(monkeypatch):
    exporter = exporteur_sans_broker()
    client = MagicMock()
    monkeypatch.setattr("src.services.exporters.home_assistant.aiomqtt.Client", client)
    with pytest.raises(ValueError, match="(?i)broker") as erreur:
        await exporter._get_mqtt_client()
    assert any(mot in str(erreur.value).lower() for mot in ("manquant", "absent", "renseigné", "configuré"))
    client.assert_not_called()


async def test_client_mqtt_avec_broker(monkeypatch):
    exporter = HomeAssistantExporter({"mqtt_broker": "broker"})
    client = MagicMock()
    monkeypatch.setattr("src.services.exporters.home_assistant.aiomqtt.Client", client)
    assert await exporter._get_mqtt_client() is client.return_value
    assert client.call_args.kwargs["hostname"] == "broker"


@pytest.mark.parametrize("operation", ["connexion", "export", "progression"])
async def test_parcours_energy_avec_construction_reelle_sans_broker(monkeypatch, operation):
    exporter = HomeAssistantExporter(HA.copy())
    _, messages, mqtt, _ = doublures(exporter, monkeypatch)
    mqtt.side_effect = AssertionError("MQTT ne doit pas être appelé")
    if operation == "connexion":
        assert await exporter.test_connection() is True
        assert messages == [{"type": "auth", "access_token": "jeton"}]
        assert exporter._ha_version == "2026.9.4"
    else:
        nom = "import_statistics_with_progress" if operation == "progression" else "import_statistics"
        importer = AsyncMock(return_value=IMPORT)
        monkeypatch.setattr(exporter, nom, importer)
        callback = AsyncMock()
        if operation == "progression":
            resultat = await exporter.run_full_export_with_progress(MagicMock(), [PDL], callback, run_mqtt=True, run_energy=True)
            assert callback.await_args_list
            assert all(call.args[0]["total_steps"] == 1 for call in callback.await_args_list)
        else:
            resultat = await exporter.run_full_export(MagicMock(), [PDL], run_mqtt=True, run_energy=True)
        assert resultat["energy_dashboard"] == IMPORT
        assert not any(e.lower().startswith("mqtt:") for e in resultat["errors"])
        importer.assert_awaited_once()
    mqtt.assert_not_awaited()


async def test_connexion_websocket_muette_echoue_au_lieu_d_attendre(monkeypatch):
    """Revue MED-169 : un serveur qui accepte la connexion sans jamais répondre ne doit pas bloquer « Tester »."""
    import asyncio

    exporter = exporteur_sans_broker(mqtt_enabled=False, **HA)
    monkeypatch.setattr(exporter, "_WS_TEST_TIMEOUT_S", 0.05)
    ws = MagicMock()

    async def muet():
        await asyncio.sleep(3600)

    ws.recv = AsyncMock(side_effect=muet)

    @asynccontextmanager
    async def websocket():
        yield ws

    monkeypatch.setattr(exporter, "_ws_connect", MagicMock(side_effect=websocket))
    with pytest.raises(TimeoutError, match="n'a pas répondu"):
        await asyncio.wait_for(exporter.test_connection(), timeout=5)
