"""Issue #234 (MED-143) : l'export Home Assistant d'un PDL production seule ne publie aucune consommation

Un PDL production seule porte has_consumption=False. Son export publiait pourtant les capteurs de
consommation (à 0), HP/HC, puissance maximale et coût, et l'import Energy Dashboard créait des séries de
consommation et de coût vides. Décisions de l'utilisateur (2026-12-04) :

- run_full_export et run_full_export_with_progress ne publient plus ces capteurs pour ce PDL, et
  EFFACENT ceux qu'une version précédente avait créés (configuration de découverte vide et retenue,
  état et attributs vidés), à chaque export : sans effet si rien n'existe, donc rejouable ;
- import_statistics et import_statistics_with_progress n'importent plus ses séries de consommation ni de
  coût, sans jamais effacer ce que Home Assistant garde déjà (aucun clear_statistics).

Un PDL absent de la base reste exporté en consommation (défaut du modèle, comme pour la synchro).

La base est une vraie SQLite lue par les vraies requêtes : un faux Result à None ou False ferait sortir
l'export sans rien publier et la preuve passerait à vide. Les capteurs eux-mêmes sont des doublures
(compte rendu des appels) : leur contenu est couvert par les autres tests de l'exporteur.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.pdl import PDL
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile

PARIS = ZoneInfo("Europe/Paris")
PREFIX = "myelectricaldata"
PROD_ONLY = "11111111111111"  # has_consumption=False, has_production=True
WITNESS = "22222222222222"  # has_consumption=True : témoin, rien ne change
UNKNOWN = "33333333333333"  # absent de la base : consommation active par défaut

CONSUMPTION_EXPORTS = (
    "_export_consumption_stats",
    "_export_hp_hc_sensors",
    "_export_max_power_sensor",
    "_export_cost_sensors",
)
PRODUCTION_EXPORTS = ("_export_production_stats",)


def paris(day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=PARIS)


OCT_4, OCT_5 = date(2026, 10, 4), date(2026, 10, 5)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[PDL.__table__]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add_all(
            [
                PDL(usage_point_id=PROD_ONLY, user_id="u1", has_consumption=False, has_production=True),
                PDL(usage_point_id=WITNESS, user_id="u1", has_consumption=True, has_production=False),
            ]
        )
        await session.commit()
        yield session
    await engine.dispose()


# =============================================================================
# Export MQTT Discovery : run_full_export et run_full_export_with_progress
# =============================================================================


class Broker:
    """Client MQTT factice, contexte asynchrone compris : garde chaque publication (topic, payload, retain)"""

    def __init__(self) -> None:
        self.published: list[tuple[str, Any, bool]] = []

    async def __aenter__(self) -> "Broker":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def publish(self, topic: str, payload: Any = None, retain: bool = False, **kwargs: Any) -> None:
        self.published.append((topic, payload, retain))

    def emptied(self) -> set[str]:
        """Topics vidés par un message vide retenu (suppression d'une entité ou d'un état)"""
        return {topic for topic, payload, retain in self.published if payload in (b"", "", None) and retain}


def make_exporter(discovery_prefix: str = "homeassistant") -> tuple[HomeAssistantExporter, Broker]:
    exporter = HomeAssistantExporter.__new__(HomeAssistantExporter)
    exporter.config = {"energy_enabled": False}
    exporter.broker = "broker.local"
    exporter.prefix = PREFIX
    exporter.discovery_prefix = discovery_prefix
    exporter.entity_language = "fr"
    broker = Broker()
    exporter._get_mqtt_client = AsyncMock(return_value=broker)  # type: ignore[method-assign]
    for name in ("_export_tempo_groups", "_export_zen_flex_group", "_export_ecowatt"):
        setattr(exporter, name, AsyncMock(return_value=0))
    for name in ("_export_linky_card_stats", *CONSUMPTION_EXPORTS, *PRODUCTION_EXPORTS):
        setattr(exporter, name, AsyncMock(return_value=1))
    return exporter, broker


async def run(exporter: HomeAssistantExporter, db: AsyncSession, pdls: list[str], with_progress: bool) -> dict[str, Any]:
    if with_progress:
        return await exporter.run_full_export_with_progress(db, pdls, AsyncMock())
    return await exporter.run_full_export(db, pdls)


def awaited_for(mock: Any, pdl: str, direction: str | None = None) -> int:
    """Nombre d'appels attendus de la doublure qui visent ce PDL (et cette direction, pour la carte Linky)"""
    count = 0
    for call in mock.await_args_list:
        values = [*call.args, *call.kwargs.values()]
        if pdl in values and (direction is None or direction in values):
            count += 1
    return count


def consumption_sensor_topics(pdl: str) -> list[str]:
    """Topics d'entité (sous <discovery>/sensor/) créés pour la consommation, HP/HC, puissance max et coût"""
    periods = ("yesterday", "this_week", "this_month", "this_year")
    return [
        f"{PREFIX}_consumption/{pdl}",
        *[f"{PREFIX}_consumption_last_{days}_day/{pdl}" for days in (7, 14, 30)],
        *[f"{PREFIX}_consumption_{period}_{tariff}/{pdl}" for period in periods for tariff in ("hp", "hc")],
        f"{PREFIX}_max_power/{pdl}",
        f"{PREFIX}_cost/{pdl}",
        f"{PREFIX}_cost_hp/{pdl}",
        f"{PREFIX}_cost_hc/{pdl}",
    ]


def production_sensor_topics(pdl: str) -> list[str]:
    return [f"{PREFIX}_production/{pdl}", *[f"{PREFIX}_production_last_{days}_day/{pdl}" for days in (7, 14, 30)]]


def expected_clears(pdl: str, discovery_prefix: str = "homeassistant") -> set[str]:
    """Topics à vider : configuration, état et attributs de chaque capteur, plus le capteur binaire de dépassement"""
    topics = {
        f"{discovery_prefix}/sensor/{topic}/{kind}"
        for topic in consumption_sensor_topics(pdl)
        for kind in ("config", "state", "attributes")
    }
    topics.add(f"{discovery_prefix}/binary_sensor/{PREFIX}/linky_{pdl}_max_power_over/config")
    topics.add(f"{discovery_prefix}/binary_sensor/{PREFIX}_max_power_over/{pdl}/state")
    return topics


WITH_PROGRESS = pytest.mark.parametrize("with_progress", [False, True], ids=["run_full_export", "with_progress"])


@WITH_PROGRESS
async def test_pdl_production_seule_n_exporte_aucune_consommation(db: AsyncSession, with_progress: bool) -> None:
    exporter, _ = make_exporter()

    await run(exporter, db, [PROD_ONLY], with_progress)

    assert awaited_for(exporter._export_linky_card_stats, PROD_ONLY, "consumption") == 0  # type: ignore[attr-defined]
    for name in CONSUMPTION_EXPORTS:
        assert awaited_for(getattr(exporter, name), PROD_ONLY) == 0, name


@WITH_PROGRESS
async def test_pdl_production_seule_exporte_toujours_sa_production(db: AsyncSession, with_progress: bool) -> None:
    exporter, broker = make_exporter()

    await run(exporter, db, [PROD_ONLY], with_progress)

    assert awaited_for(exporter._export_linky_card_stats, PROD_ONLY, "production") == 1  # type: ignore[attr-defined]
    assert awaited_for(exporter._export_production_stats, PROD_ONLY) == 1  # type: ignore[attr-defined]
    # et aucune entité de production n'est retirée par erreur
    assert not {f"homeassistant/sensor/{topic}/config" for topic in production_sensor_topics(PROD_ONLY)} & broker.emptied()


@WITH_PROGRESS
async def test_pdl_production_seule_efface_ses_entites_de_consommation(db: AsyncSession, with_progress: bool) -> None:
    """Les capteurs qu'une version précédente a créés disparaissent de Home Assistant (config vide retenue)"""
    exporter, broker = make_exporter()

    await run(exporter, db, [PROD_ONLY], with_progress)

    assert expected_clears(PROD_ONLY) <= broker.emptied()
    # chaque message de suppression est bien retenu : un message vide non retenu ne supprime rien
    assert all(retain for topic, payload, retain in broker.published if topic in expected_clears(PROD_ONLY))


@WITH_PROGRESS
async def test_effacement_rejoue_a_chaque_export(db: AsyncSession, with_progress: bool) -> None:
    """Idempotent : sans état gardé, chaque export republie les messages vides (sans effet s'il n'y a rien)"""
    exporter, broker = make_exporter()

    await run(exporter, db, [PROD_ONLY], with_progress)
    await run(exporter, db, [PROD_ONLY], with_progress)

    config_topic = f"homeassistant/sensor/{PREFIX}_consumption/{PROD_ONLY}/config"
    assert [t for t, p, _ in broker.published if t == config_topic and p in (b"", "", None)] == [config_topic] * 2


@WITH_PROGRESS
async def test_effacement_avec_prefixe_de_discovery_personnalise(db: AsyncSession, with_progress: bool) -> None:
    """Préfixe `ha` : la config est vidée sous ha/, et sous homeassistant/ où les anciennes versions la retenaient"""
    exporter, broker = make_exporter(discovery_prefix="ha")

    await run(exporter, db, [PROD_ONLY], with_progress)

    assert expected_clears(PROD_ONLY, "ha") <= broker.emptied()
    legacy = {f"homeassistant/sensor/{topic}/config" for topic in consumption_sensor_topics(PROD_ONLY)}
    assert legacy <= broker.emptied()


@WITH_PROGRESS
async def test_pdl_avec_consommation_est_exporte_comme_avant(db: AsyncSession, with_progress: bool) -> None:
    """Témoin : has_consumption=True, toutes les exportations de consommation tournent, aucune entité retirée"""
    exporter, broker = make_exporter()

    results = await run(exporter, db, [WITNESS], with_progress)

    assert awaited_for(exporter._export_linky_card_stats, WITNESS, "consumption") == 1  # type: ignore[attr-defined]
    for name in CONSUMPTION_EXPORTS:
        assert awaited_for(getattr(exporter, name), WITNESS) == 1, name
    assert results["consumption"] == 3  # carte Linky + agrégats + HP/HC
    assert results["max_power"] == 1
    assert results["cost"] == 1
    assert broker.emptied() == set()


@WITH_PROGRESS
async def test_deux_pdl_seul_le_pdl_production_seule_est_retire(db: AsyncSession, with_progress: bool) -> None:
    """Témoin de la garde : elle vise le PDL, pas l'export entier (le PDL avec consommation garde ses capteurs)"""
    exporter, broker = make_exporter()

    results = await run(exporter, db, [PROD_ONLY, WITNESS], with_progress)

    for name in CONSUMPTION_EXPORTS:
        assert awaited_for(getattr(exporter, name), WITNESS) == 1, name
        assert awaited_for(getattr(exporter, name), PROD_ONLY) == 0, name
    assert results["consumption"] == 3
    assert not expected_clears(WITNESS) & broker.emptied()
    assert expected_clears(PROD_ONLY) <= broker.emptied()


@WITH_PROGRESS
async def test_pdl_absent_de_la_base_reste_exporte_en_consommation(db: AsyncSession, with_progress: bool) -> None:
    exporter, broker = make_exporter()

    await run(exporter, db, [UNKNOWN], with_progress)

    for name in CONSUMPTION_EXPORTS:
        assert awaited_for(getattr(exporter, name), UNKNOWN) == 1, name
    assert broker.emptied() == set()


# =============================================================================
# Energy Dashboard : import_statistics et import_statistics_with_progress
# =============================================================================


def hours(day: date, *hours_of_day: int) -> list[dict[str, Any]]:
    """Série de 1 kWh par heure, somme cumulée depuis 0"""
    return [
        {"start": paris(day, hour).isoformat(), "state": 1.0, "sum": float(i)}
        for i, hour in enumerate(hours_of_day, 1)
    ]


def import_exporter(state: dict[str, Any]) -> tuple[HomeAssistantExporter, dict[str, list[dict[str, Any]]]]:
    """Exporteur dont la lecture HA rend `state`, les builders sont des doublures qui rendent des données
    pour TOUS les PDL (y compris le PDL production seule : c'est à l'import de les écarter) et les imports
    sont capturés par statistic_id"""
    exporter = HomeAssistantExporter.__new__(HomeAssistantExporter)
    exporter.config = {"statistic_id_prefix": PREFIX, "ha_token": "token"}
    exporter.prefix = PREFIX
    exporter._has_websocket_config = MagicMock(return_value=True)  # type: ignore[method-assign]
    exporter.get_last_statistic_dates = AsyncMock(return_value=state)  # type: ignore[method-assign]
    exporter.clear_statistics = AsyncMock(return_value={"success": True})  # type: ignore[method-assign]
    exporter.list_statistics = AsyncMock(  # type: ignore[method-assign]
        return_value={"success": True, "statistic_ids": list(HA_SERIES)}
    )
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("BASE"), None, None))  # type: ignore[method-assign]
    exporter._get_consumption_statistics_by_tariff = AsyncMock(  # type: ignore[method-assign]
        side_effect=lambda db, pdl, since=None, **kwargs: {"base": hours(OCT_5, 9, 10)}
    )
    exporter._get_cost_statistics_by_tariff = AsyncMock(  # type: ignore[method-assign]
        side_effect=lambda db, pdl, consumption_hours: {"base": hours(OCT_5, 9, 10)}
    )
    exporter._get_production_statistics = AsyncMock(return_value=hours(OCT_5, 9, 10))  # type: ignore[method-assign]

    @asynccontextmanager
    async def connect():  # type: ignore[no-untyped-def]
        ws = MagicMock()
        ws.recv = AsyncMock(side_effect=[json.dumps({"type": "auth_required"}), json.dumps({"type": "auth_ok"})])
        ws.send = AsyncMock()
        yield ws

    exporter._ws_connect = connect  # type: ignore[method-assign,assignment]
    imported: dict[str, list[dict[str, Any]]] = {}

    async def import_chunks(
        ws: Any, stats: list[dict[str, Any]], metadata: dict[str, Any], msg_id_start: int, **kwargs: Any
    ) -> tuple[int, int, list[str]]:
        imported[metadata["statistic_id"]] = stats
        return len(stats), msg_id_start + 1, []

    exporter._import_stats_in_chunks = import_chunks  # type: ignore[method-assign,assignment]
    return exporter, imported


# Séries déjà dans Home Assistant : le PDL production seule avait de la consommation et du coût avant de la perdre
HA_SERIES = [
    f"{PREFIX}:consumption_{PROD_ONLY}_base",
    f"{PREFIX}:cost_{PROD_ONLY}_base",
    f"{PREFIX}:cost_{PROD_ONLY}",
    f"{PREFIX}:production_{PROD_ONLY}",
    f"{PREFIX}:consumption_{WITNESS}_base",
    f"{PREFIX}:cost_{WITNESS}_base",
    f"{PREFIX}:cost_{WITNESS}",
    f"{PREFIX}:production_{WITNESS}",
]

EMPTY_STATE: dict[str, Any] = {"success": True, "message": "", "oldest_date": None, "last_dates": {}, "last_sums": {}}

# PDL production seule qui avait des séries de consommation et de coût (passé en production seule depuis)
INCREMENTAL_STATE: dict[str, Any] = {
    "success": True,
    "message": "",
    "oldest_date": datetime(2024, 1, 1, tzinfo=PARIS).isoformat(),
    "last_dates": {
        f"{PREFIX}:consumption_{PROD_ONLY}_base": datetime(2024, 1, 1, tzinfo=PARIS).isoformat(),
        f"{PREFIX}:cost_{PROD_ONLY}_base": datetime(2024, 1, 1, tzinfo=PARIS).isoformat(),
        f"{PREFIX}:cost_{PROD_ONLY}": datetime(2024, 1, 1, tzinfo=PARIS).isoformat(),
        f"{PREFIX}:production_{PROD_ONLY}": paris(OCT_5, 9).isoformat(),
        f"{PREFIX}:consumption_{WITNESS}_base": paris(OCT_5, 9).isoformat(),
        f"{PREFIX}:cost_{WITNESS}_base": paris(OCT_5, 9).isoformat(),
        f"{PREFIX}:cost_{WITNESS}": paris(OCT_5, 9).isoformat(),
    },
    "last_sums": {
        f"{PREFIX}:consumption_{PROD_ONLY}_base": 900.0,
        f"{PREFIX}:cost_{PROD_ONLY}_base": 90.0,
        f"{PREFIX}:cost_{PROD_ONLY}": 90.0,
        f"{PREFIX}:production_{PROD_ONLY}": 5.0,
        f"{PREFIX}:consumption_{WITNESS}_base": 100.0,
        f"{PREFIX}:cost_{WITNESS}_base": 20.0,
        f"{PREFIX}:cost_{WITNESS}": 20.0,
    },
}

IMPORT_MODES = pytest.mark.parametrize(
    "with_progress, incremental",
    [(False, False), (True, False), (False, True), (True, True)],
    ids=["import_full", "progress_full", "import_incremental", "progress_incremental"],
)


async def run_import(
    exporter: HomeAssistantExporter, db: AsyncSession, pdls: list[str], with_progress: bool, incremental: bool
) -> dict[str, Any]:
    # comme le scheduler : clear_first = not incremental, jamais d'effacement global ici
    if with_progress:
        return await exporter.import_statistics_with_progress(
            db, pdls, clear_first=False, progress_callback=AsyncMock(), incremental=incremental
        )
    return await exporter.import_statistics(db, pdls, clear_first=False, incremental=incremental)


def state_for(incremental: bool) -> dict[str, Any]:
    return INCREMENTAL_STATE if incremental else EMPTY_STATE


def series_of(imported: dict[str, Any], pdl: str, kind: str) -> list[str]:
    return [sid for sid in imported if sid.startswith(f"{PREFIX}:{kind}_{pdl}")]


@IMPORT_MODES
async def test_ed_pdl_production_seule_sans_serie_de_consommation_ni_de_cout(
    db: AsyncSession, with_progress: bool, incremental: bool
) -> None:
    exporter, imported = import_exporter(state_for(incremental))

    result = await run_import(exporter, db, [PROD_ONLY], with_progress, incremental)

    assert result["success"] is True
    assert series_of(imported, PROD_ONLY, "consumption") == []
    assert series_of(imported, PROD_ONLY, "cost") == []  # ni coût par tarif, ni coût total
    assert result["consumption"] == 0
    assert result["cost"] == 0


@IMPORT_MODES
async def test_ed_pdl_production_seule_ne_lit_pas_la_consommation_ni_ne_calcule_de_cout(
    db: AsyncSession, with_progress: bool, incremental: bool
) -> None:
    """Lire trois ans de consommation pour ne rien en faire serait le même gaspillage que la synchro"""
    exporter, _ = import_exporter(state_for(incremental))

    await run_import(exporter, db, [PROD_ONLY], with_progress, incremental)

    exporter._get_consumption_statistics_by_tariff.assert_not_awaited()  # type: ignore[attr-defined]
    exporter._get_cost_statistics_by_tariff.assert_not_awaited()  # type: ignore[attr-defined]


@IMPORT_MODES
async def test_ed_pdl_production_seule_importe_toujours_sa_production(
    db: AsyncSession, with_progress: bool, incremental: bool
) -> None:
    exporter, imported = import_exporter(state_for(incremental))

    result = await run_import(exporter, db, [PROD_ONLY], with_progress, incremental)

    assert f"{PREFIX}:production_{PROD_ONLY}" in imported
    assert result["production"] == len(imported[f"{PREFIX}:production_{PROD_ONLY}"]) > 0


@pytest.mark.parametrize("with_progress", [False, True], ids=["import_statistics", "with_progress"])
async def test_ed_production_relue_depuis_son_point_de_reprise_seul(db: AsyncSession, with_progress: bool) -> None:
    """Les anciennes séries de consommation et de coût du PDL (figées en 2024) ne font pas relire toute la base"""
    exporter, _ = import_exporter(INCREMENTAL_STATE)

    await run_import(exporter, db, [PROD_ONLY], with_progress, incremental=True)

    call = exporter._get_production_statistics.await_args  # type: ignore[attr-defined]
    assert call.args[1] == PROD_ONLY
    assert call.args[2] == paris(OCT_5, 9)
    assert call.kwargs == {"initial_sum": 5.0, "last_date": paris(OCT_5, 9)}


@IMPORT_MODES
async def test_ed_n_efface_jamais_les_statistiques_existantes(
    db: AsyncSession, with_progress: bool, incremental: bool
) -> None:
    """Les séries de consommation déjà dans Home Assistant restent : aucun clear_statistics, ciblé ou non"""
    exporter, _ = import_exporter(state_for(incremental))

    await run_import(exporter, db, [PROD_ONLY, WITNESS], with_progress, incremental)

    exporter.clear_statistics.assert_not_awaited()  # type: ignore[attr-defined]


@pytest.mark.parametrize("with_progress", [False, True], ids=["import_statistics", "with_progress"])
async def test_ed_import_complet_garde_les_series_du_pdl_production_seule(
    db: AsyncSession, with_progress: bool
) -> None:
    """Import « Complet » (clear_first, non différentiel) : l'effacement du préfixe épargne les séries de
    consommation et de coût du PDL production seule, que l'import ne réécrit plus (revue de MED-143)"""
    exporter, _ = import_exporter(EMPTY_STATE)

    if with_progress:
        await exporter.import_statistics_with_progress(
            db, [PROD_ONLY, WITNESS], clear_first=True, progress_callback=AsyncMock(), incremental=False
        )
    else:
        await exporter.import_statistics(db, [PROD_ONLY, WITNESS], clear_first=True, incremental=False)

    exporter.clear_statistics.assert_awaited_once()  # type: ignore[attr-defined]
    cleared = set(exporter.clear_statistics.await_args.args[0])  # type: ignore[attr-defined]
    assert cleared == set(HA_SERIES) - {
        f"{PREFIX}:consumption_{PROD_ONLY}_base",
        f"{PREFIX}:cost_{PROD_ONLY}_base",
        f"{PREFIX}:cost_{PROD_ONLY}",
    }


@pytest.mark.parametrize("with_progress", [False, True], ids=["import_statistics", "with_progress"])
async def test_ed_import_complet_sans_pdl_production_seule_efface_comme_avant(
    db: AsyncSession, with_progress: bool
) -> None:
    """Témoin : sans PDL production seule, l'effacement du préfixe est celui d'avant (aucun filtrage)"""
    exporter, _ = import_exporter(EMPTY_STATE)

    if with_progress:
        await exporter.import_statistics_with_progress(
            db, [WITNESS], clear_first=True, progress_callback=AsyncMock(), incremental=False
        )
    else:
        await exporter.import_statistics(db, [WITNESS], clear_first=True, incremental=False)

    exporter.clear_statistics.assert_awaited_once_with()  # type: ignore[attr-defined]
    # Une seule lecture, pour l'avertissement de changement de séries (MED-293) : elle ne filtre pas l'effacement
    exporter.get_last_statistic_dates.assert_awaited_once()  # type: ignore[attr-defined]
    # Une seule liste, pour le contrôle des jours (MED-328) : elle ne filtre pas l'effacement non plus
    exporter.list_statistics.assert_awaited_once()  # type: ignore[attr-defined]


@IMPORT_MODES
async def test_ed_pdl_avec_consommation_importe_comme_avant(
    db: AsyncSession, with_progress: bool, incremental: bool
) -> None:
    """Témoin : has_consumption=True, séries de consommation, de coût par tarif et de coût total importées"""
    exporter, imported = import_exporter(state_for(incremental))

    result = await run_import(exporter, db, [WITNESS], with_progress, incremental)

    assert f"{PREFIX}:consumption_{WITNESS}_base" in imported
    assert f"{PREFIX}:cost_{WITNESS}_base" in imported
    assert f"{PREFIX}:cost_{WITNESS}" in imported
    assert result["consumption"] > 0
    assert result["cost"] > 0
    assert {c.args[1] for c in exporter._get_consumption_statistics_by_tariff.await_args_list} == {WITNESS}  # type: ignore[attr-defined]


@IMPORT_MODES
async def test_ed_deux_pdl_seul_le_pdl_production_seule_perd_ses_series(
    db: AsyncSession, with_progress: bool, incremental: bool
) -> None:
    """Témoin de la garde : elle vise le PDL, l'import du PDL avec consommation est intact"""
    exporter, imported = import_exporter(state_for(incremental))

    await run_import(exporter, db, [PROD_ONLY, WITNESS], with_progress, incremental)

    assert series_of(imported, PROD_ONLY, "consumption") == []
    assert series_of(imported, PROD_ONLY, "cost") == []
    assert f"{PREFIX}:production_{PROD_ONLY}" in imported
    assert f"{PREFIX}:consumption_{WITNESS}_base" in imported
    assert f"{PREFIX}:cost_{WITNESS}_base" in imported


@IMPORT_MODES
async def test_ed_pdl_absent_de_la_base_reste_importe_en_consommation(
    db: AsyncSession, with_progress: bool, incremental: bool
) -> None:
    exporter, imported = import_exporter(state_for(incremental))

    await run_import(exporter, db, [UNKNOWN], with_progress, incremental)

    assert f"{PREFIX}:consumption_{UNKNOWN}_base" in imported
    assert f"{PREFIX}:cost_{UNKNOWN}_base" in imported


@pytest.mark.parametrize("with_progress", [False, True], ids=["import_statistics", "with_progress"])
async def test_ed_import_complet_epargne_ce_que_l_import_ecrit_pour_la_consommation(
    db: AsyncSession, with_progress: bool
) -> None:
    """La liste « déjà dans Home Assistant » vient de ce que l'import écrit LUI-MÊME pour un PDL avec
    consommation, pas d'une liste écrite à la main : un écart de format entre l'écriture et le filtre
    ferait effacer l'historique que la garde doit épargner (preuve au point de consommation, MED-143)"""
    writer, written = import_exporter(EMPTY_STATE)
    await writer.import_statistics(db, [WITNESS], clear_first=False, incremental=False)
    protected = {sid for sid in written if sid.startswith((f"{PREFIX}:consumption_", f"{PREFIX}:cost_"))}
    produced = {sid for sid in written if sid.startswith(f"{PREFIX}:production_")}
    # garde-fou : le témoin écrit bien les trois formes d'identifiant et la production
    assert protected >= {
        f"{PREFIX}:consumption_{WITNESS}_base",
        f"{PREFIX}:cost_{WITNESS}_base",
        f"{PREFIX}:cost_{WITNESS}",
    }
    assert produced

    in_ha = [sid.replace(WITNESS, PROD_ONLY) for sid in written]
    exporter, _ = import_exporter(EMPTY_STATE)
    exporter.list_statistics.return_value = {"success": True, "statistic_ids": in_ha}  # type: ignore[attr-defined]
    if with_progress:
        await exporter.import_statistics_with_progress(
            db, [PROD_ONLY], clear_first=True, progress_callback=AsyncMock(), incremental=False
        )
    else:
        await exporter.import_statistics(db, [PROD_ONLY], clear_first=True, incremental=False)

    cleared = set(exporter.clear_statistics.await_args.args[0])  # type: ignore[attr-defined]
    assert cleared == {sid.replace(WITNESS, PROD_ONLY) for sid in produced}  # seule la production, réécrite à l'import
    assert cleared.isdisjoint(sid.replace(WITNESS, PROD_ONLY) for sid in protected)


async def test_clear_statistics_liste_vide_n_efface_rien_et_ne_se_connecte_pas() -> None:
    """Contrat dont dépend la garde : seule la valeur None efface tout le préfixe, une liste vide (cas où il ne
    reste que des séries épargnées) est sans effet. Un test sur le vrai clear_statistics, pas sur la doublure"""
    exporter, _ = import_exporter(EMPTY_STATE)
    exporter.clear_statistics = HomeAssistantExporter.clear_statistics.__get__(exporter)  # type: ignore[method-assign]
    exporter._ws_connect = MagicMock(side_effect=AssertionError("aucune connexion attendue"))  # type: ignore[method-assign]

    result = await exporter.clear_statistics([])

    assert result["success"] is True
    assert result["cleared_count"] == 0
    exporter.list_statistics.assert_not_awaited()  # type: ignore[attr-defined]
