"""MED-330, le retrait d'un PDL partagé l'efface aussi du constat des jours gardé dans la configuration (MED-328)."""

# Fixtures reprises du module voisin : leur nom en paramètre n'est pas une redéfinition
# ruff: noqa: F401, F811

import asyncio
from datetime import date, timedelta

import pytest
from sqlalchemy import select, update

from src.models import PDL
from src.models import database as base_de_donnees
from src.models.client_mode import ConsumptionData, DataGranularity, ExportConfig, ExportType
from src.scheduler import SyncScheduler
from src.services import sync
from src.services.exporters import HomeAssistantExporter, home_assistant
from tests.integration.test_med330_retrait_pendant_synchro import (  # noqa: F401
    COMPTE,
    TIERS,
    FauxHomeAssistant,
    base_vide,
    partage,
    passerelle,
    retirer,
    sessions,
)
from tests.unit.postgres_reel import postgres_url  # noqa: F401

GENERAL = "Vérification de l'historique de Home Assistant impossible"


@pytest.fixture(autouse=True)
def verrou_neuf(monkeypatch):
    # Un asyncio.Lock disputé s'attache à la boucle du test : un neuf par test
    monkeypatch.setattr(home_assistant, "_series_changes_lock", asyncio.Lock())


def constat(*pdls, general=True):
    return {
        "at": "2026-12-30T08:00:00+00:00",
        "warnings": [f"{pdl} : il manque 3 jours de consommation" for pdl in pdls] + ([GENERAL] if general else []),
        "notices": [f"{pdl} : 2 jours de consommation en attente chez Enedis" for pdl in pdls],
    }


async def configurer(sessions, day_report, **champs):
    reglages = {"ha_url": "http://faux.invalid", "ha_token": "t", "energy_interval_minutes": 60, "autre": 1}
    if day_report:
        reglages["day_report"] = day_report
    reglages["series_changes"] = {TIERS: "séries changées", COMPTE: "séries changées aussi"}
    async with sessions.begin() as db:
        config = ExportConfig(name="HA", export_type=ExportType.HOME_ASSISTANT, config=reglages, **champs)
        db.add(config)
    return config.id


async def relire(sessions, identifiant):
    async with sessions() as db:
        return await db.get(ExportConfig, identifiant)


def sans_le_tiers(config):
    assert TIERS not in str(config.config), config.config


async def purger_par_la_synchro(sessions, passerelle, monkeypatch):
    async def plus_rien():
        return []

    monkeypatch.setattr(passerelle, "get_shared_pdls", plus_rien)
    async with sessions() as db:
        assert (await sync.SyncService(db).sync_shared_pdls())["purged"] == [TIERS]


@pytest.mark.parametrize("chemin", ["retrait", "partage_revoque"])
async def test_la_purge_retire_du_constat_le_seul_pdl_purge(sessions, partage, passerelle, monkeypatch, chemin):
    identifiant = await configurer(sessions, constat(TIERS, COMPTE), last_export_status="partial")

    if chemin == "retrait":
        await retirer(sessions)
    else:
        await purger_par_la_synchro(sessions, passerelle, monkeypatch)

    config = await relire(sessions, identifiant)
    sans_le_tiers(config)
    assert config.config["day_report"] == constat(COMPTE)
    assert config.config["series_changes"] == {COMPTE: "séries changées aussi"}
    assert config.config["autre"] == 1 and config.config["ha_token"] == "t"
    assert config.last_export_status == "partial"


@pytest.mark.parametrize("erreur, statut", [(None, "success"), ("HA injoignable", "partial")])
async def test_constat_vide_supprime(sessions, partage, erreur, statut):
    identifiant = await configurer(
        sessions, constat(TIERS, general=False), last_export_status="partial", last_export_error=erreur
    )

    await retirer(sessions)

    config = await relire(sessions, identifiant)
    sans_le_tiers(config)
    assert "day_report" not in config.config
    assert config.last_export_status == statut


async def test_import_termine_puis_retrait_puis_constat_garde(sessions, partage, monkeypatch):
    """Le constat calculé avant le retrait ne doit pas le rétablir après la purge"""
    async with sessions.begin() as db:
        db.add_all(
            ConsumptionData(
                usage_point_id=pdl, date=date.today() - timedelta(days=n), granularity=DataGranularity.DAILY, value=7200
            )
            for pdl in (TIERS, COMPTE)
            for n in (10, 8)
        )
    identifiant = await configurer(sessions, None)
    faux = FauxHomeAssistant(sessions)
    faux.retire = True  # pas de retrait pendant l'import : il vient après
    monkeypatch.setattr(HomeAssistantExporter, "_ws_connect", lambda self: faux)
    exporteur = HomeAssistantExporter({"ha_url": "http://faux.invalid", "ha_token": "t", "sync_delay_ms": 0})

    async with sessions() as db:
        config = await db.get(ExportConfig, identifiant)
        resultats = await exporteur.run_full_export(db, [TIERS, COMPTE], run_mqtt=False)
        energie = resultats["energy_dashboard"]
        assert [m for m in energie["day_report"]["warnings"] if TIERS in m], energie["day_report"]
        await retirer(sessions)
        await home_assistant.store_day_report(db, config, energie)

    garde = (await relire(sessions, identifiant)).config["day_report"]
    assert TIERS not in str(garde), garde
    # COMPTE n'a pas de ligne PDL locale (#234) : ses messages restent
    assert [m for m in garde["warnings"] if COMPTE in m], garde


@pytest.mark.parametrize("echec", [False, True], ids=["import-sans-constat", "export-en-erreur"])
async def test_export_planifie_ne_reecrit_pas_le_constat_purge(sessions, partage, monkeypatch, echec):
    identifiant = await configurer(sessions, constat(TIERS, COMPTE))
    planificateur = SyncScheduler()

    async def export_pendant_lequel_le_partage_est_retire(db, config, **_):
        await retirer(sessions)
        if echec:
            raise ConnectionError("Home Assistant injoignable")

    monkeypatch.setattr(planificateur, "_run_export", export_pendant_lequel_le_partage_est_retire)
    monkeypatch.setattr(base_de_donnees, "async_session_maker", sessions)

    await planificateur._run_scheduled_exports(force=True)

    config = await relire(sessions, identifiant)
    sans_le_tiers(config)
    assert config.config["day_report"] == constat(COMPTE)
    assert config.config["next_energy_export_at"]


async def test_nettoyage_en_attente_sans_transaction_ouverte(sessions, partage):
    """Pendant qu'un import tient la configuration, la purge est déjà commitée : aucun verrou SQLite retenu (MED-194)"""
    identifiant = await configurer(sessions, constat(TIERS, COMPTE))

    async with home_assistant._series_changes_lock:
        retrait = asyncio.create_task(retirer(sessions))
        for _ in range(200):
            await asyncio.sleep(0.02)
            async with sessions() as db:
                if not await db.scalar(select(PDL.id).where(PDL.usage_point_id == TIERS)):
                    break
        else:
            pytest.fail("la purge n'est pas commitée tant que la configuration est tenue")
        assert not retrait.done(), "le nettoyage n'attend pas l'écrivain de la configuration"
        async with asyncio.timeout(5):
            async with sessions.begin() as db:
                await db.execute(update(ExportConfig).where(ExportConfig.id == identifiant).values(name="HA bis"))

    await retrait
    sans_le_tiers(await relire(sessions, identifiant))


async def test_nettoyage_en_echec_le_retrait_reste_acquis(sessions, partage, monkeypatch):
    await configurer(sessions, constat(TIERS))

    async def casse(*_):
        raise RuntimeError("configuration illisible")

    monkeypatch.setattr(home_assistant, "forget_pdls", casse)

    await retirer(sessions)

    async with sessions() as db:
        assert not await db.scalar(select(PDL.id).where(PDL.usage_point_id == TIERS))
