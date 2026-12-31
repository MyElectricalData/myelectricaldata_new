"""MED-328, contrôle des jours : ce que la lecture et l'effacement de Home Assistant peuvent faire de travers."""

import json
from datetime import UTC, datetime, time
from unittest.mock import AsyncMock

import pytest
import websockets
from sqlalchemy import delete

from src.models.client_mode import ExportConfig, ExportType
from src.models.tempo_day import TempoColor, TempoDay
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter, store_day_report
from src.services.exporters.missing_days import DayReport, format_day_ranges, report_messages

from .med293_support import DAYS, PRM, client_local as client_local, couleur
from .test_med328_import_jours import (  # noqa: F401
    CONSO,
    Enregistreur,
    avant,
    bilan,
    exporteur,
    ha,
    importer,
    quotidiens,
)


async def test_une_reponse_de_plus_d_un_mebioctet_est_lue():
    """Vrai serveur WebSocket : la limite par défaut de `websockets` (1 Mio) couperait 3 ans d'heures Tempo."""
    async def serveur(ws):
        await ws.send(json.dumps({"id": 1, "result": "x" * (3 * 1024 * 1024)}))

    async with websockets.serve(serveur, "127.0.0.1", 0) as ecoute:
        port = ecoute.sockets[0].getsockname()[1]
        exporteur = HomeAssistantExporter({"ha_url": f"http://127.0.0.1:{port}", "ha_token": "jeton"})
        async with exporteur._ws_connect() as ws:
            assert len(json.loads(await ws.recv())["result"]) == 3 * 1024 * 1024


async def test_complet_ne_compte_pas_l_historique_efface_en_arriere_plan(client, ha, importer, monkeypatch):  # noqa: F811
    """Ancien Home Assistant : l'effacement répond avant d'avoir fini, une relecture verrait encore le jour perdu."""
    ha.ajouter_minuit(CONSO + "hc", avant(5))
    await quotidiens(client, [j for j in DAYS if j != avant(5)])
    normal = Enregistreur.handle

    def paresseux(self, msg):
        return None if msg["type"] == "recorder/clear_statistics" else normal(self, msg)

    monkeypatch.setattr(Enregistreur, "handle", paresseux)
    resultat = await importer()
    assert resultat["missing_days"][PRM]["consumption"] == bilan(missing=[avant(5)])


async def test_effacement_refuse_garde_l_historique_dans_le_constat(client, ha, exporteur, importer, monkeypatch):  # noqa: F811
    ha.ajouter_minuit(CONSO + "hc", avant(5))
    await quotidiens(client, [j for j in DAYS if j != avant(5)])
    monkeypatch.setattr(exporteur, "clear_statistics", AsyncMock(return_value={"success": False, "message": "refus"}))
    resultat = await importer()
    assert resultat["missing_days"][PRM]["consumption"] == bilan(erased_by_full_import=[avant(5)])


async def test_tempo_le_differentiel_peut_combler_un_trou_par_une_autre_couleur(client, ha, importer):  # noqa: F811
    """Chaque couleur reprend à SA dernière heure : un trou d'une couleur en retard se comble sans import Complet."""
    await client.choisir("TEMPO")
    # J-1 rouge ; les autres jours bleus : la série rouge n'a encore aucune heure quand J-5 manque
    await client.db.execute(delete(TempoDay))
    for jour in (avant(10), *DAYS):
        teinte = TempoColor.RED if jour in (avant(5), avant(6)) else TempoColor.BLUE
        client.db.add(TempoDay(id=jour.isoformat(), date=datetime.combine(jour, time(), UTC), color=teinte))
    await client.db.commit()
    await quotidiens(client, [j for j in DAYS if j not in (avant(5), avant(1))])
    premier = await importer(differentiel=True)
    assert premier["missing_days"][PRM]["consumption"] == bilan(missing=[avant(5)], pending=[avant(1)])
    await quotidiens(client, [avant(5), avant(1)])
    reprise = await importer(differentiel=True)
    assert avant(5) in ha.jours_conso()
    assert reprise["missing_days"][PRM]["consumption"] == bilan()


async def test_relecture_complete_sans_doubler_les_avertissements(client, importer):  # noqa: F811
    """Un vieux trou fait relire toute la base pour savoir si un Complet l'écrirait : le calendrier n'avertit qu'une fois."""
    await client.choisir("TEMPO")
    vieux = [avant(n) for n in range(48, 40, -1)]
    await quotidiens(client, [*vieux[:3], *vieux[4:], *DAYS])
    for jour in vieux:
        if jour != vieux[1]:
            client.db.add(TempoDay(id=jour.isoformat(), date=datetime.combine(jour, time(), UTC), color=TempoColor(couleur(jour).upper())))
    await client.db.commit()
    await importer()
    await quotidiens(client, [vieux[3]])
    resultat = await importer(differentiel=True)
    assert resultat["missing_days"][PRM]["consumption"]["full_import"] == [vieux[3].isoformat()]
    assert not [m for m in resultat["warnings"] if "calendrier Tempo" in m]


@pytest.mark.parametrize("panne", ["home-assistant", "base"])
async def test_une_verification_impossible_ne_cache_pas_l_alerte_precedente(client, ha, importer, monkeypatch, panne):  # noqa: F811
    """Un trou à combler par un Complet, puis une panne de lecture : le statut ne doit pas repasser en succès."""
    periode = [avant(n) for n in range(48, 0, -1)]
    await quotidiens(client, [j for j in periode if j != avant(40)])
    await importer(differentiel=True)
    await quotidiens(client, [avant(40)])
    config = ExportConfig(
        id="ha", name="Maison", export_type=ExportType.HOME_ASSISTANT, last_export_status="success",
        config={"ha_url": "http://ha.invalid", "ha_token": "jeton"},
    )
    client.db.add(config)
    await client.db.commit()
    await store_day_report(client.db, config, await importer(differentiel=True))
    assert config.last_export_status == "partial" and "import Complet" in config.config["day_report"]["warnings"][0]

    if panne == "base":
        monkeypatch.setattr(home_assistant, "read_local_days", AsyncMock(side_effect=RuntimeError("panne")))
    else:
        monkeypatch.setattr(HomeAssistantExporter, "_read_exported_days", AsyncMock(return_value=None))
    resultat = await importer(differentiel=True)
    await store_day_report(client.db, config, resultat)
    assert resultat["incomplete"] is True and config.last_export_status == "partial"
    alerte, = config.config["day_report"]["warnings"]
    assert "impossible" in alerte and resultat["warnings"] == [alerte]


async def test_le_conseil_signale_les_series_d_un_pdl_hors_export(client, ha, importer):  # noqa: F811
    await quotidiens(client, [j for j in DAYS if j != avant(5)])
    await importer(differentiel=True)
    await quotidiens(client, [avant(5)])
    alerte, = (await importer(differentiel=True))["warnings"]
    assert "ne font pas partie de cet export" not in alerte
    ha.ajouter_minuit("med328:consumption_99999999999991_base", avant(5))
    alerte, = (await importer(differentiel=True))["warnings"]
    assert "ne font pas partie de cet export" in alerte


@pytest.mark.parametrize("fautive", ["read_local_days", "classify_days"])
async def test_un_controle_en_echec_n_annule_pas_l_import(client, ha, importer, monkeypatch, fautive):  # noqa: F811
    await quotidiens(client, DAYS)

    def panne(*args, **kwargs):
        raise RuntimeError("panne fictive")

    monkeypatch.setattr(home_assistant, fautive, panne)
    resultat = await importer()
    assert ha.jours_conso() == set(DAYS)
    assert any("impossible" in m for m in resultat["warnings"])


@pytest.mark.parametrize(
    "statut,erreur,alertes,attendu",
    [("partial", None, [], "success"), ("success", None, ["alerte"], "partial"), ("partial", "mqtt : refus", [], "partial"),
     ("failed", "refus", [], "failed"), (None, None, ["alerte"], None)],
)
async def test_un_import_seul_actualise_le_statut_sans_effacer_une_erreur(client, statut, erreur, alertes, attendu):
    config = ExportConfig(
        id="ha", name="Maison", export_type=ExportType.HOME_ASSISTANT, config={"ha_url": "http://ha.invalid", "ha_token": "jeton", "day_report": {"warnings": ["ancienne"]}},
        last_export_status=statut, last_export_error=erreur,
    )
    client.db.add(config)
    await client.db.commit()
    await store_day_report(client.db, config, {"success": True, "day_report": {"warnings": alertes, "notices": []}})
    await client.db.refresh(config)
    assert (config.last_export_status, config.last_export_error) == (attendu, erreur)


def test_le_conseil_compte_les_jours_perdus_dans_les_autres_series():
    """L'import Complet efface tout le préfixe, pas seulement le PDL qui en a besoin."""
    (seul,), _ = report_messages(PRM, "consumption", DayReport(full_import=(avant(5),)))
    (avec,), _ = report_messages(PRM, "consumption", DayReport(full_import=(avant(5),)), erased_elsewhere=40)
    assert "effacerait" not in seul
    assert "effacerait 40 jours d'autres séries" in avec


def test_un_message_ne_liste_pas_des_centaines_de_plages():
    jours = [avant(n) for n in range(1, 60, 2)]
    texte = format_day_ranges(jours, 10)
    assert texte.count("le ") == 10 and texte.endswith("et 20 autres plages")
    assert format_day_ranges(jours).count("le ") == 30
