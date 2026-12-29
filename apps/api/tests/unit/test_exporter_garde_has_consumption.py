"""Garde has_consumption dans les exports MQTT classique et VictoriaMetrics (MED-173, suite de #234)

Depuis 2.24.1 (#234), un PDL production seule (has_consumption=False) n'a plus de synchro de consommation ni
d'export de consommation vers Home Assistant (`_pdls_without_consumption`). Les exporteurs MQTT générique et
VictoriaMetrics n'avaient aucune garde : ils publiaient ou écrivaient encore la consommation de ce PDL.

Règle commune : un PDL absent de la base garde le défaut du modèle (consommation active). La production
n'est jamais touchée par la garde. Côté MQTT, les topics `consumption/stats` et `power/stats` déjà retenus par
une version antérieure sont vidés (message vide retenu), comme `_clear_consumption_entities` de Home Assistant.

Base SQLite en mémoire : les vraies requêtes de la garde s'exécutent.
"""

from collections.abc import AsyncIterator
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from unittest.mock import AsyncMock
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models import User
from src.models.base import Base
from src.models.client_mode import (
    ConsumptionData,
    ContractData,
    DataGranularity,
    ExportType,
    ProductionData,
)
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.tempo_day import TempoDay
from src.scheduler import SyncScheduler
from src.services.exporters import HomeAssistantExporter, MQTTExporter, VictoriaMetricsExporter

SOLAR = "11111111111111"  # production seule (has_consumption=False)
MIXED = "22222222222222"  # consommation et production (has_consumption=True)
UNKNOWN = "33333333333333"  # absent de la base : consommation active par défaut
YESTERDAY = date.today() - timedelta(days=1)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    # User : l'exporteur VictoriaMetrics lit la période d'analyse du propriétaire du PDL (MED-177)
    tables = [User, PDL, ContractData, ConsumptionData, ProductionData, EnergyOffer, EnergyProvider, TempoDay]
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[t.__table__ for t in tables]))  # type: ignore[misc]
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def add_pdls(db: AsyncSession) -> None:
    """Un PDL production seule et un PDL mixte ; UNKNOWN n'est volontairement pas créé"""
    db.add(PDL(usage_point_id=SOLAR, user_id="u1", has_consumption=False, has_production=True))
    db.add(PDL(usage_point_id=MIXED, user_id="u1", has_consumption=True, has_production=True))


def add_data(db: AsyncSession, pdl: str) -> None:
    """Hier : consommation et production, en journalier et en détaillé"""
    for model in (ConsumptionData, ProductionData):
        db.add(model(usage_point_id=pdl, date=YESTERDAY, granularity=DataGranularity.DAILY, value=1500))
        db.add(
            model(
                usage_point_id=pdl,
                date=YESTERDAY,
                granularity=DataGranularity.DETAILED,
                interval_start="12:00",
                value=2000,
                raw_data={"interval_length": "PT30M"},
            )
        )


# =============================================================================
# Helper partagé (exporters/base.py)
# =============================================================================


async def test_helper_partage_renvoie_les_pdl_production_seule(db: AsyncSession) -> None:
    """La garde ne retient que has_consumption=False ; un PDL absent de la base n'en fait pas partie"""
    from src.services.exporters.base import pdls_without_consumption

    add_pdls(db)
    await db.commit()

    assert await pdls_without_consumption(db, [SOLAR, MIXED, UNKNOWN]) == {SOLAR}
    assert await pdls_without_consumption(db, []) == set()


@pytest.mark.parametrize("exporter_class", [HomeAssistantExporter, MQTTExporter, VictoriaMetricsExporter])
async def test_helper_partage_est_la_meme_methode_pour_tous_les_exporteurs(exporter_class: type) -> None:
    """HA, MQTT et VictoriaMetrics réutilisent une seule implémentation (BaseExporter)"""
    from src.services.exporters.base import BaseExporter

    assert exporter_class._pdls_without_consumption is BaseExporter._pdls_without_consumption  # type: ignore[attr-defined]


# =============================================================================
# MQTT générique : run_full_export
# =============================================================================


class FakeMQTTClient:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    async def __aenter__(self) -> "FakeMQTTClient":
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    async def publish(self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False) -> None:
        self.published.append({"topic": topic, "payload": payload, "retain": retain})

    def payloads(self, topic: str) -> list[Any]:
        return [p["payload"] for p in self.published if p["topic"] == topic]


def is_empty(payload: Any) -> bool:
    """Message vide : ce qui efface un topic retenu sur le broker"""
    return payload in (None, "", b"")


@pytest.fixture
def mqtt_env(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Faux client MQTT et lecteurs de stats espionnés : on isole la garde, pas les calculs"""
    client = FakeMQTTClient()
    calls: dict[str, list[str]] = {"consumption": [], "max_power": [], "production": []}

    async def fake_client(self: Any) -> FakeMQTTClient:
        return client

    async def consumption_stats(self: Any, db: AsyncSession, pdl: str) -> dict[str, Any]:
        calls["consumption"].append(pdl)
        return {"yesterday_kwh": 1.5}

    async def production_stats(self: Any, db: AsyncSession, pdl: str) -> dict[str, Any]:
        calls["production"].append(pdl)
        return {"yesterday_kwh": 3.0}

    async def max_power_stats(self: Any, db: AsyncSession, pdl: str) -> dict[str, Any]:
        calls["max_power"].append(pdl)
        return {"yesterday_max_power": 4200}

    async def nothing(self: Any, db: AsyncSession) -> None:
        return None

    async def zen_flex(self: Any, db: AsyncSession) -> dict[str, Any]:
        return {"today": {}, "tomorrow": {}, "remaining": {}}

    monkeypatch.setattr(MQTTExporter, "_get_mqtt_client", fake_client)
    monkeypatch.setattr(MQTTExporter, "_get_consumption_stats", consumption_stats)
    monkeypatch.setattr(MQTTExporter, "_get_production_stats", production_stats)
    monkeypatch.setattr(MQTTExporter, "_get_max_power_stats", max_power_stats)
    monkeypatch.setattr(MQTTExporter, "_get_tempo_data", nothing)
    monkeypatch.setattr(MQTTExporter, "_get_ecowatt_data", nothing)
    monkeypatch.setattr(MQTTExporter, "_get_zen_flex_data", zen_flex)
    return SimpleNamespace(client=client, calls=calls)


def mqtt_exporter(**extra: Any) -> MQTTExporter:
    return MQTTExporter({"broker": "broker.test", **extra})


async def test_mqtt_pdl_production_seule_ne_publie_pas_la_consommation(
    db: AsyncSession, mqtt_env: SimpleNamespace
) -> None:
    """consumption/stats et power/stats ne reçoivent plus de valeur ; production/stats est publié"""
    add_pdls(db)
    await db.commit()

    results = await mqtt_exporter().run_full_export(db, [SOLAR])

    client = mqtt_env.client
    assert not any(not is_empty(p) for p in client.payloads(f"myelectricaldata/{SOLAR}/consumption/stats"))
    assert not any(not is_empty(p) for p in client.payloads(f"myelectricaldata/{SOLAR}/power/stats"))
    assert any(not is_empty(p) for p in client.payloads(f"myelectricaldata/{SOLAR}/production/stats"))
    assert results["consumption"] == 0
    assert results.get("max_power", 0) == 0
    assert results["production"] == 1
    assert results["errors"] == []


async def test_mqtt_pdl_production_seule_ne_calcule_pas_les_stats_de_consommation(
    db: AsyncSession, mqtt_env: SimpleNamespace
) -> None:
    """Pas d'appel inutile aux lecteurs de consommation et de puissance max (requêtes en base évitées)"""
    add_pdls(db)
    await db.commit()

    await mqtt_exporter().run_full_export(db, [SOLAR])

    assert mqtt_env.calls["consumption"] == []
    assert mqtt_env.calls["max_power"] == []
    assert mqtt_env.calls["production"] == [SOLAR]


@pytest.mark.parametrize("retain", [True, False])
async def test_mqtt_pdl_production_seule_vide_les_topics_deja_retenus(
    db: AsyncSession, mqtt_env: SimpleNamespace, retain: bool
) -> None:
    """Message vide RETENU sur consumption/stats et power/stats, même si retain=False dans la config

    Sans retain, le message vide ne remplacerait pas le message retenu par les versions précédentes.
    """
    add_pdls(db)
    await db.commit()

    await mqtt_exporter(retain=retain).run_full_export(db, [SOLAR])

    for suffix in ("consumption/stats", "power/stats"):
        topic = f"myelectricaldata/{SOLAR}/{suffix}"
        clears = [p for p in mqtt_env.client.published if p["topic"] == topic and is_empty(p["payload"])]
        assert len(clears) == 1, topic
        assert clears[0]["retain"] is True, topic


@pytest.mark.parametrize("pdl", [MIXED, UNKNOWN])
async def test_mqtt_pdl_avec_consommation_ou_absent_de_la_base_est_inchange(
    db: AsyncSession, mqtt_env: SimpleNamespace, pdl: str
) -> None:
    """has_consumption=True ou PDL inconnu : consommation et puissance max publiées, rien n'est vidé

    Seule exception : la case Courbe de charge, décochée par défaut, vide */detailed (MED-168) ; jamais la conso.
    """
    add_pdls(db)
    await db.commit()

    results = await mqtt_exporter().run_full_export(db, [pdl])

    client = mqtt_env.client
    assert len(client.payloads(f"myelectricaldata/{pdl}/consumption/stats")) == 1
    assert len(client.payloads(f"myelectricaldata/{pdl}/power/stats")) == 1
    cleared = {p["topic"] for p in client.published if p["topic"].startswith(f"myelectricaldata/{pdl}/") and is_empty(p["payload"])}
    assert cleared == {f"myelectricaldata/{pdl}/consumption/detailed", f"myelectricaldata/{pdl}/production/detailed"}
    assert results["errors"] == []
    assert results["consumption"] == 1
    assert results["production"] == 1
    assert results.get("max_power") == 1


async def test_mqtt_lot_mixte_ne_garde_que_le_pdl_production_seule(
    db: AsyncSession, mqtt_env: SimpleNamespace
) -> None:
    """Dans un même export, seul le PDL production seule perd sa consommation"""
    add_pdls(db)
    await db.commit()

    results = await mqtt_exporter().run_full_export(db, [SOLAR, MIXED, UNKNOWN])

    assert mqtt_env.calls["consumption"] == [MIXED, UNKNOWN]
    assert mqtt_env.calls["max_power"] == [MIXED, UNKNOWN]
    assert mqtt_env.calls["production"] == [SOLAR, MIXED, UNKNOWN]
    assert results["consumption"] == 2


# =============================================================================
# VictoriaMetrics : run_full_export
# =============================================================================


def vm_exporter() -> VictoriaMetricsExporter:
    return VictoriaMetricsExporter({"url": "http://victoria.test:8428"})


@pytest.fixture
def vm_lines(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Lignes que run_full_export enverrait ; EcoWatt et Tempo globaux (non liés au PDL) sont neutralisés"""
    sent: list[str] = []

    async def send(self: Any, lines: list[str]) -> None:
        sent.extend(lines)

    async def no_lines(self: Any, db: AsyncSession, now_ns: int) -> list[str]:
        return []

    monkeypatch.setattr(VictoriaMetricsExporter, "_send_lines", send)
    monkeypatch.setattr(VictoriaMetricsExporter, "_build_ecowatt_lines", no_lines)
    monkeypatch.setattr(VictoriaMetricsExporter, "_build_tempo_global_lines", no_lines)
    return sent


def lines_for(lines: list[str], pdl: str, prefix: str) -> list[str]:
    return [line for line in lines if line.startswith(prefix) and f"usage_point_id={pdl}" in line]


async def test_vm_pdl_production_seule_sans_ligne_de_consommation(db: AsyncSession, vm_lines: list[str]) -> None:
    """Ni electricity_consumption, ni stats ou linear de direction consumption, ni electricity_tempo"""
    add_pdls(db)
    add_data(db, SOLAR)
    await db.commit()

    results = await vm_exporter().run_full_export(db, [SOLAR])

    assert lines_for(vm_lines, SOLAR, "electricity_consumption") == []
    for measurement in ("electricity_stats", "electricity_linear"):
        directions = [line for line in lines_for(vm_lines, SOLAR, measurement) if "direction=consumption" in line]
        assert directions == [], measurement
    assert lines_for(vm_lines, SOLAR, "electricity_tempo") == []
    assert results["consumption"] == 0
    assert results["errors"] == []


async def test_vm_pdl_production_seule_garde_la_production(db: AsyncSession, vm_lines: list[str]) -> None:
    """La production (données brutes, stats, linear) part toujours pour ce PDL"""
    add_pdls(db)
    add_data(db, SOLAR)
    await db.commit()

    results = await vm_exporter().run_full_export(db, [SOLAR])

    assert lines_for(vm_lines, SOLAR, "electricity_production") != []
    for measurement in ("electricity_stats", "electricity_linear"):
        directions = [line for line in lines_for(vm_lines, SOLAR, measurement) if "direction=production" in line]
        assert directions != [], measurement
    assert results["production"] > 0
    assert results["stats"] > 0


@pytest.mark.parametrize("pdl", [MIXED, UNKNOWN])
async def test_vm_pdl_avec_consommation_ou_absent_de_la_base_est_inchange(
    db: AsyncSession, vm_lines: list[str], pdl: str
) -> None:
    """has_consumption=True ou PDL inconnu : consommation brute et stats de consommation écrites"""
    add_pdls(db)
    add_data(db, pdl)
    await db.commit()

    results = await vm_exporter().run_full_export(db, [pdl])

    assert lines_for(vm_lines, pdl, "electricity_consumption") != []
    stats = [line for line in lines_for(vm_lines, pdl, "electricity_stats") if "direction=consumption" in line]
    assert stats != []
    assert results["consumption"] > 0


async def test_vm_tempo_consommation_non_appelee_pour_un_pdl_production_seule(
    db: AsyncSession, vm_lines: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """_build_tempo_consumption_lines n'est jamais appelée pour le PDL production seule (pas de requête inutile)"""
    called: list[str] = []

    async def spy(self: Any, stats: Any, usage_point_id: str, now_ns: int, year_window: Any = None) -> list[str]:
        called.append(usage_point_id)
        return []

    monkeypatch.setattr(VictoriaMetricsExporter, "_build_tempo_consumption_lines", spy)
    add_pdls(db)
    await db.commit()

    await vm_exporter().run_full_export(db, [SOLAR, MIXED, UNKNOWN])

    assert called == [MIXED, UNKNOWN]


# =============================================================================
# VictoriaMetrics : chemin du planificateur (run_full_export depuis MED-233)
# =============================================================================


def raw_series(lines: list[str]) -> set[tuple[str, str, str]]:
    """(pdl, direction, granularité) des lignes brutes envoyées"""
    series = set()
    for line in lines:
        name, *tags = line.split(" ", 1)[0].split(",")
        if name in ("electricity_consumption", "electricity_production"):
            tag = dict(item.split("=", 1) for item in tags)
            series.add((tag["usage_point_id"], name.removeprefix("electricity_"), tag["granularity"]))
    return series


@pytest.fixture
def scheduler_vm_lines(vm_lines: list[str], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Lignes du vrai exporteur appelé par le planificateur ; la config de test n'est pas une ligne en base"""
    monkeypatch.setattr("src.services.exporters.victoriametrics.store_export_state", AsyncMock())
    return vm_lines


def vm_export_config(usage_point_ids: list[str]) -> SimpleNamespace:
    return SimpleNamespace(
        name="vm",
        export_type=ExportType.VICTORIAMETRICS,
        config={"url": "http://victoria.test:8428"},
        usage_point_ids=usage_point_ids,
        export_consumption=True,
        export_production=True,
        export_detailed=True,
        last_export_at=None,
        last_export_status=None,
        last_export_error=None,
        export_count=0,
    )


async def test_planificateur_vm_ne_pousse_pas_la_consommation_d_un_pdl_production_seule(
    db: AsyncSession, scheduler_vm_lines: list[str]
) -> None:
    """Le planificateur (journalier et détaillé) saute la consommation, pas la production"""
    add_pdls(db)
    add_data(db, SOLAR)
    await db.commit()

    await SyncScheduler()._run_export(db, vm_export_config([SOLAR]))

    assert raw_series(scheduler_vm_lines) == {(SOLAR, "production", "daily"), (SOLAR, "production", "detailed")}


@pytest.mark.parametrize("pdl", [MIXED, UNKNOWN])
async def test_planificateur_vm_pdl_avec_consommation_ou_absent_est_inchange(
    db: AsyncSession, scheduler_vm_lines: list[str], pdl: str
) -> None:
    """has_consumption=True ou PDL inconnu : consommation journalière et détaillée poussées comme avant"""
    add_pdls(db)
    add_data(db, pdl)
    await db.commit()

    await SyncScheduler()._run_export(db, vm_export_config([pdl]))

    assert raw_series(scheduler_vm_lines) == {
        (pdl, direction, granularity)
        for direction in ("consumption", "production")
        for granularity in ("daily", "detailed")
    }


async def test_planificateur_vm_lot_mixte(db: AsyncSession, scheduler_vm_lines: list[str]) -> None:
    """Seul le PDL production seule perd sa consommation dans un même passage"""
    add_pdls(db)
    for pdl in (SOLAR, MIXED, UNKNOWN):
        add_data(db, pdl)
    await db.commit()

    await SyncScheduler()._run_export(db, vm_export_config([SOLAR, MIXED, UNKNOWN]))

    sent = raw_series(scheduler_vm_lines)
    assert {pdl for pdl, direction, _ in sent if direction == "consumption"} == {MIXED, UNKNOWN}
    assert {pdl for pdl, direction, _ in sent if direction == "production"} == {SOLAR, MIXED, UNKNOWN}


# =============================================================================
# Revue (Codex) : liste automatique du planificateur, échec du vidage MQTT
# =============================================================================


async def test_planificateur_liste_automatique_inclut_un_pdl_production_seule_sans_consommation(
    db: AsyncSession, scheduler_vm_lines: list[str]
) -> None:
    """Sans liste de PDL, le planificateur prend aussi les PDL qui n'ont que de la production

    Depuis #234 un PDL production seule n'a plus de consommation synchronisée : une liste tirée de
    ConsumptionData seule le sautait, production comprise.
    """
    add_pdls(db)
    add_data(db, MIXED)
    db.add(ProductionData(usage_point_id=SOLAR, date=YESTERDAY, granularity=DataGranularity.DAILY, value=3000))
    await db.commit()

    await SyncScheduler()._run_export(db, vm_export_config([]))

    sent = raw_series(scheduler_vm_lines)
    assert {pdl for pdl, direction, _ in sent if direction == "production"} == {SOLAR, MIXED}
    assert {pdl for pdl, direction, _ in sent if direction == "consumption"} == {MIXED}


async def test_mqtt_echec_du_vidage_n_empeche_pas_la_production(
    db: AsyncSession, mqtt_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un broker qui refuse le message vide retenu ne coupe pas l'export de production du PDL"""
    add_pdls(db)
    await db.commit()
    publish = FakeMQTTClient.publish

    async def refuse_retained_clear(
        self: FakeMQTTClient, topic: str, payload: Any = None, qos: int = 0, retain: bool = False
    ) -> None:
        if retain and is_empty(payload):
            raise RuntimeError("retain not supported")
        await publish(self, topic, payload=payload, qos=qos, retain=retain)

    monkeypatch.setattr(FakeMQTTClient, "publish", refuse_retained_clear)

    results = await mqtt_exporter(retain=False).run_full_export(db, [SOLAR])

    assert mqtt_env.client.payloads(f"myelectricaldata/{SOLAR}/production/stats")
    assert results["production"] == 1
    assert any(SOLAR in err for err in results["errors"])
