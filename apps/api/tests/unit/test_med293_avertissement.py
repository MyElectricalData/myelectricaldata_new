"""Changement de séries du panneau Énergie : averti une fois, gardé jusqu'à sa fermeture, sans heure en double."""

from datetime import datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from src.models.client_mode import ExportConfig, ExportType
from src.models.tempo_day import TempoColor, TempoDay
from src.routers import export as routes
from src.scheduler import SyncScheduler
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter

from .med293_support import DAYS, PARIS, PRM, Client, client_local as client_local, couleur, releves
from .med328_support import hors_jours
from .test_med293_reprise_ha import Import, Recorder, importer as importer


def heures(recorder: Recorder, *tags: str) -> list[datetime]:
    prefixe = f"med293:consumption_{PRM}_"
    return [
        instant
        for identifiant, lignes in recorder.rows.items()
        if identifiant.startswith(prefixe) and (not tags or identifiant.removeprefix(prefixe) in tags)
        for instant in lignes
    ]


def attendues(jours: int) -> set[datetime]:
    return {datetime.combine(jour, time(h), PARIS) for jour in DAYS[:jours] for h in range(24)}


@pytest.fixture
async def base_a_midi(client: Client, importer: Import) -> Recorder:
    """Historique en série base jusqu'à midi, puis offre Tempo choisie."""
    recorder = Recorder()
    await client.choisir("saisie")
    await releves(client.db, DAYS[0], range(12), quotidien=False)
    await importer(recorder, False)
    await client.choisir("TEMPO")
    return recorder


async def test_couleur_vue_plus_tard_ne_reprend_pas_les_heures_de_base(
    client: Client, importer: Import, base_a_midi: Recorder
) -> None:
    """La nuit bleue du jour de bascule est en base : blue_hc, sans point avant le surlendemain, ne la reprend pas."""
    await releves(client.db, DAYS[0], range(12, 24), quotidien=False)
    await importer(base_a_midi, True)
    assert not heures(base_a_midi, "blue_hc")
    for jour in DAYS[1:4]:
        await releves(client.db, jour)
        await importer(base_a_midi, True)
    assert heures(base_a_midi, "blue_hc")
    vues = heures(base_a_midi)
    assert len(vues) == len(set(vues))
    assert set(vues) == attendues(4)


async def test_quelques_points_tempo_ne_cachent_pas_le_changement(
    client: Client, importer: Import, base_a_midi: Recorder
) -> None:
    """Cas #294 : Tempo exporté une fois, puis Base après une synchro, puis Tempo pour de bon."""
    await releves(client.db, DAYS[0], range(12, 24), quotidien=False)
    messages = [len((await importer(base_a_midi, True))["series_changes"])]
    for jour, offre in ((DAYS[1], "saisie"), (DAYS[2], "saisie"), (DAYS[3], "TEMPO"), (DAYS[4], "TEMPO")):
        await client.choisir(offre)
        await releves(client.db, jour)
        messages.append(len((await importer(base_a_midi, True))["series_changes"]))
    assert messages == [1, 1, 0, 1, 0]


async def test_calendrier_vide_n_avertit_qu_a_la_premiere_heure_ecrite(
    client: Client, importer: Import, base_a_midi: Recorder
) -> None:
    await client.db.execute(delete(TempoDay))
    await releves(client.db, DAYS[0], range(12, 24), quotidien=False)
    for _ in range(2):
        assert (await importer(base_a_midi, True))["series_changes"] == {}
    for jour in (DAYS[0] - timedelta(days=1), DAYS[0]):
        db_jour = TempoDay(id=jour.isoformat(), date=datetime.combine(jour, time()), color=TempoColor(couleur(jour).upper()))
        client.db.add(db_jour)
    await client.db.commit()
    resultat = await importer(base_a_midi, True)
    assert set(resultat["series_changes"]) == {PRM}
    assert resultat["series_changes"][PRM] in resultat["warnings"]
    assert (await importer(base_a_midi, True))["series_changes"] == {}


async def test_import_complet_avertit_une_fois(client: Client, importer: Import, base_a_midi: Recorder) -> None:
    """L'import Complet efface les anciennes séries : le panneau Énergie pointe alors sur des séries disparues."""
    await releves(client.db, DAYS[0], range(12, 24), quotidien=False)
    resultat = await importer(base_a_midi, False)
    assert set(resultat["series_changes"]) == {PRM}
    assert hors_jours(resultat) == list(resultat["series_changes"].values())
    assert not heures(base_a_midi, "base")
    assert (await importer(base_a_midi, False))["series_changes"] == {}


@pytest.fixture
async def config(client: Client) -> ExportConfig:
    ligne = ExportConfig(
        id="ha", name="HA", export_type=ExportType.HOME_ASSISTANT, usage_point_ids=[PRM], export_count=0,
        config={"mqtt_enabled": False, "ha_url": "http://example.invalid", "ha_token": "jeton"},
    )
    client.db.add(ligne)
    await client.db.commit()
    return ligne


async def stocke(client: Client) -> dict[str, str]:
    ligne = (
        await client.db.execute(select(ExportConfig.config).where(ExportConfig.id == "ha"))
    ).scalar_one()
    return dict(ligne.get("series_changes") or {})


async def lire_flux(reponse: Any) -> None:
    async for _ in reponse.body_iterator:
        pass


CHEMINS = {
    "planificateur": lambda db, c: SyncScheduler()._run_export(db, c, run_mqtt=False),
    "executer": lambda db, c: routes._run_home_assistant_full_export(c, db, [PRM]),
    "executer-flux": lambda db, c: routes.run_export_stream("ha", db),
    "importer": lambda db, c: routes.import_ha_statistics("ha", True, False, db),
    "importer-flux": lambda db, c: routes.import_ha_statistics_stream("ha", True, 0, 2000, False, db),
}


@pytest.mark.parametrize("reussi", [True, False], ids=["reussi", "interrompu"])
@pytest.mark.parametrize("chemin", CHEMINS)
async def test_avertissement_garde_quel_que_soit_l_import(
    client: Client, config: ExportConfig, monkeypatch: pytest.MonkeyPatch, chemin: str, reussi: bool
) -> None:
    resultat = {
        "success": reussi, "message": "", "consumption": 1, "cost": 0, "production": 0, "errors": [],
        "warnings": ["séries"], "series_changes": {PRM: "séries"},
    }
    for methode in ("import_statistics", "import_statistics_with_progress"):
        monkeypatch.setattr(HomeAssistantExporter, methode, AsyncMock(return_value=dict(resultat)))
    reponse = await CHEMINS[chemin](client.db, config)
    if hasattr(reponse, "body_iterator"):
        await lire_flux(reponse)
    client.db.expire_all()
    assert await stocke(client) == {PRM: "séries"}
    assert (await client.db.get(ExportConfig, "ha")).config["ha_token"] == "jeton"


async def test_avertissement_reste_jusqu_a_sa_fermeture(client: Client, config: ExportConfig) -> None:
    for changements in ({PRM: "ancien", "98765432109876": "autre"}, {PRM: "nouveau"}, {}):
        await home_assistant.store_series_changes(client.db, config, changements)
        await client.db.commit()
    # Enregistrer la page ne le perd pas, et la page ne peut pas en inventer un
    saisie = {"ha_url": "http://autre.invalid", "ha_token": "jeton", "series_changes": {"x": "inventé"}}
    await routes.update_export_config("ha", routes.ExportConfigUpdate(config=saisie), client.db)
    assert await stocke(client) == {PRM: "nouveau", "98765432109876": "autre"}
    for _ in range(2):
        assert (await routes.dismiss_series_change("ha", PRM, client.db))["success"]
        assert await stocke(client) == {"98765432109876": "autre"}
    with pytest.raises(HTTPException):
        await routes.dismiss_series_change("inconnu", PRM, client.db)


async def test_reglage_enregistre_pendant_l_import_est_garde(client: Client, config: ExportConfig) -> None:
    """La config est relue avant l'écriture : un PUT fait pendant l'import n'est pas écrasé."""
    await client.db.execute(
        ExportConfig.__table__.update().values(config={**config.config, "ha_token": "nouveau"})
    )
    await home_assistant.store_series_changes(client.db, config, {PRM: "séries"})
    await client.db.commit()
    assert config.config["ha_token"] == "nouveau"
    assert await stocke(client) == {PRM: "séries"}
