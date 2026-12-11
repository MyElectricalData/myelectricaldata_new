"""Issue #272 : limiter les synchronisations aux calendriers réellement utilisés."""

import importlib
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import Base, EnergyOffer, EnergyProvider, ExportConfig, ExportType, PDL, User
from src.models import database
from src.models.tempo_day import TempoColor, TempoDay
from src.models.zen_flex_day import ZenFlexDay, ZenFlexDayType
from src.scheduler import SyncScheduler
from src.services import edf_zen_flex
from src.services.sync import SyncService


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


HA = ExportType.HOME_ASSISTANT
MQTT = ExportType.MQTT
VM = ExportType.VICTORIAMETRICS
TOUT_OFF = {"export_rte_tempo": False, "export_edf_tempo": False, "export_zen_flex": False}


@pytest.mark.parametrize("export,config,actif,pdl,offre,attendu", [
    pytest.param(None, {}, True, None, None, (False, False), id="aucune_demande"),
    pytest.param(HA, {}, True, None, None, (True, True), id="ha_ancien_defauts"),
    pytest.param(HA, {**TOUT_OFF}, True, "BASE", None, (False, False), id="issue_272"),
    pytest.param(HA, {**TOUT_OFF, "export_rte_tempo": True}, True, None, None, (True, False), id="ha_rte"),
    pytest.param(HA, {**TOUT_OFF, "export_edf_tempo": True}, True, None, None, (True, False), id="ha_edf"),
    pytest.param(HA, {**TOUT_OFF, "export_zen_flex": True}, True, None, None, (False, True), id="ha_zen"),
    pytest.param(HA, {"mqtt_enabled": False}, True, None, None, (False, False), id="ha_mqtt_desactive"),
    pytest.param(HA, {}, False, None, None, (False, False), id="ha_desactive"),
    pytest.param(MQTT, {}, True, None, None, (True, True), id="mqtt"),
    pytest.param(MQTT, {}, False, None, None, (False, False), id="mqtt_desactive"),
    pytest.param(VM, {}, True, None, None, (True, False), id="vm_defaut"),
    pytest.param(VM, {"export_tempo": False}, True, None, None, (False, False), id="vm_tempo_desactive"),
    pytest.param(VM, {"export_tempo": True}, False, None, None, (False, False), id="vm_desactive"),
    pytest.param(None, {}, True, "TeMpO", None, (True, False), id="pdl_tempo_casse"),
    pytest.param(None, {}, True, "INACTIF_TEMPO", None, (False, False), id="pdl_tempo_inactif"),
    pytest.param(None, {}, True, "OFFRE", ("TEMPO", "Tarif"), (True, False), id="offre_tempo"),
    pytest.param(None, {}, True, "BASE", ("TEMPO", "Tarif"), (False, False), id="option_base_prioritaire"),
    pytest.param(None, {}, True, "OFFRE", ("ZEN_FLEX", "Tarif"), (False, True), id="offre_type_zen"),
    pytest.param(None, {}, True, "OFFRE", ("SEASONAL", "Zen Option Flex"), (False, True), id="offre_nom_zen"),
    pytest.param(None, {}, True, "INACTIF_OFFRE", ("ZEN_FLEX", "Option Flex"), (False, False), id="offre_zen_inactive"),
])
async def test_matrice_des_besoins(sessions, export, config, actif, pdl, offre, attendu):
    calendar_demand = importlib.import_module("src.services.calendar_demand")
    async with sessions() as db:
        if export:
            db.add(ExportConfig(name="export", export_type=export, config=config, is_enabled=actif))
        if pdl:
            db.add(User(id="user", email="a@example.com", hashed_password="x", client_id="client", client_secret="secret"))
            if offre:
                db.add(EnergyProvider(id="provider", name="EDF"))
                db.add(EnergyOffer(id="offer", provider_id="provider", name=offre[1], offer_type=offre[0], subscription_price=1))
            db.add(PDL(usage_point_id="12345678901234", user_id="user", is_active=not pdl.startswith("INACTIF"),
                       pricing_option=None if "OFFRE" in pdl else pdl.removeprefix("INACTIF_"),
                       selected_offer_id="offer" if offre else None))
        await db.commit()
        assert (await calendar_demand.tempo_needed(db), await calendar_demand.zen_flex_needed(db)) == attendu


@pytest.mark.parametrize("kind", ["tempo", "zen_flex"])
@pytest.mark.parametrize("besoin,etat,appels", [
    (False, "vide", 0), (True, "vide", 1), (True, "demain_inconnu", 1), (True, "complet", 0),
])
async def test_planificateur_respecte_la_demande(sessions, monkeypatch, kind, besoin, etat, appels):
    calendar_demand = importlib.import_module("src.services.calendar_demand")
    demande = AsyncMock(return_value=besoin)
    monkeypatch.setattr(calendar_demand, f"{kind}_needed", demande)
    monkeypatch.setattr(database, "async_session_maker", sessions)
    sync = AsyncMock(return_value={"created": 0, "updated": 0})
    monkeypatch.setattr(SyncService, f"sync_{kind}", sync)
    async with sessions() as db:
        if etat != "vide":
            if kind == "tempo":
                jour = datetime.now(UTC) + timedelta(days=1 if etat == "complet" else 0)
                db.add(TempoDay(id=jour.date().isoformat(), date=jour, color=TempoColor.BLUE))
            else:
                debut, aujourd_hui = edf_zen_flex.OFFER_START, edf_zen_flex.paris_today()
                limite = aujourd_hui + timedelta(days=1 if etat == "complet" else 0)
                for n in range((limite - debut).days + 1):
                    jour = debut + timedelta(days=n)
                    db.add(ZenFlexDay(id=jour.isoformat(), date=jour, day_type=ZenFlexDayType.ECO))
            await db.commit()
    await getattr(SyncScheduler(), f"_run_{kind}_sync")()
    demande.assert_awaited_once()
    assert sync.await_count == appels


@pytest.mark.parametrize("kind", ["tempo", "zen_flex"])
async def test_sans_demande_le_job_ne_lit_pas_le_calendrier(sessions, monkeypatch, kind):
    calendar_demand = importlib.import_module("src.services.calendar_demand")
    monkeypatch.setattr(calendar_demand, f"{kind}_needed", AsyncMock(return_value=False))
    async with sessions() as db:
        db.execute = AsyncMock(side_effect=AssertionError("lecture du calendrier inattendue"))
        class Contexte:
            async def __aenter__(self):
                return db

            async def __aexit__(self, *args):
                return False
        monkeypatch.setattr(database, "async_session_maker", Contexte)
        sync = AsyncMock()
        monkeypatch.setattr(SyncService, f"sync_{kind}", sync)
        await getattr(SyncScheduler(), f"_run_{kind}_sync")()
        db.execute.assert_not_awaited()
        sync.assert_not_awaited()
