"""Synchro des calendriers Tempo et Zen Flex pour un PDL inactif qu'un export Home Assistant lit encore (MED-286).

Sans couleur ni type de jour, l'export d'un PDL Tempo ou Zen Flex s'arrête : la synchro planifiée doit donc
suivre les PDL réellement exportés, sinon la consommation d'un PDL inactif resterait bloquée.
"""

from datetime import date
from itertools import product

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import PDL, Base, EnergyOffer, EnergyProvider, ExportConfig, ExportType, User
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity
from src.services.calendar_demand import tempo_needed, zen_flex_needed
from src.services.exporters.home_assistant import HomeAssistantExporter

PRM, OTHER = "99999999999991", "99999999999992"
HA, VM = ExportType.HOME_ASSISTANT, ExportType.VICTORIAMETRICS
ENERGY = {
    "mqtt_enabled": True, "export_rte_tempo": False, "export_edf_tempo": False,
    "energy_enabled": True, "ha_url": "http://ha.invalid", "ha_token": "x",
}


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def fill(db, *, option, offer=None, active=False, contract=None, reading=True, export=HA, **fields):
    db.add_all([
        User(id="u", email="a@example.org", hashed_password="x", client_id="id", client_secret="x"),
        EnergyProvider(id="edf", name="EDF"),
    ])
    await db.flush()
    if offer:
        db.add(EnergyOffer(id="offer", provider_id="edf", name="Offre", offer_type=offer, subscription_price=1))
        await db.flush()
    db.add(PDL(usage_point_id=PRM, user_id="u", is_active=active, pricing_option=option, selected_offer_id="offer" if offer else None))
    if contract:
        db.add(ContractData(usage_point_id=PRM, pricing_option=contract))
    if reading:
        db.add(ConsumptionData(usage_point_id=PRM, date=date(2026, 11, 1), granularity=DataGranularity.DAILY, value=1000))
    if export:
        db.add(ExportConfig(name="export", export_type=export, **{"config": ENERGY, "is_enabled": True, **fields}))
    await db.commit()


@pytest.mark.parametrize("case,expected", [
    pytest.param({"option": "TEMPO", "usage_point_ids": [PRM]}, True, id="pdl_choisi_dans_l_export"),
    pytest.param({"option": "TEMPO"}, True, id="export_de_tous_les_pdl"),
    pytest.param({"option": "HC_HP", "offer": "TEMPO"}, True, id="option_hc_hp_offre_tempo"),
    pytest.param({"option": "TEMPO", "config": {**ENERGY, "mqtt_enabled": False}}, True, id="panneau_energie_seul"),
    pytest.param({"option": "TEMPO", "export": None}, False, id="aucun_export"),
    pytest.param({"option": "TEMPO", "is_enabled": False}, False, id="export_desactive"),
    pytest.param({"option": "TEMPO", "usage_point_ids": [OTHER]}, False, id="autre_pdl_choisi"),
    pytest.param({"option": "TEMPO", "reading": False}, False, id="tous_les_pdl_mais_aucun_releve"),
    pytest.param(
        {"option": "TEMPO", "config": {**ENERGY, "mqtt_enabled": False, "energy_enabled": False}}, False, id="export_sans_partie_active"
    ),
    pytest.param({"option": "TEMPO", "export": VM, "config": {"export_tempo": False}}, False, id="export_victoriametrics"),
    pytest.param({"option": "BASE", "offer": "TEMPO"}, False, id="option_base_prioritaire"),
    pytest.param({"option": "HC_HP"}, False, id="hors_tempo"),
])
async def test_pdl_inactif(sessions, case, expected):
    """Un PDL inactif ne demande le calendrier que si un export Home Assistant activé le lit."""
    async with sessions() as db:
        await fill(db, **case)
        assert await tempo_needed(db) is expected


@pytest.mark.parametrize("selected,expected", [
    pytest.param([PRM], True, id="pdl_choisi_dans_l_export"),
    pytest.param([OTHER], False, id="autre_pdl_choisi"),
])
async def test_pdl_inactif_zen_flex(sessions, selected, expected):
    """Même règle pour Zen Flex, sur l'offre choisie seule. Capteurs Zen Flex coupés : ils suffiraient à demander."""
    async with sessions() as db:
        await fill(
            db, option="BASE", offer="ZEN_FLEX", usage_point_ids=selected, config={**ENERGY, "export_zen_flex": False}
        )
        assert await zen_flex_needed(db) is expected


@pytest.mark.parametrize("active", [True, False], ids=["actif", "inactif"])
@pytest.mark.parametrize("contract", [None, "TEMPO"], ids=["sans_contrat", "contrat_tempo"])
async def test_un_pdl_exporte_en_tempo_demande_toujours_le_calendrier(sessions, active, contract):
    """Aucune combinaison option × offre ne laisse un PDL exporté en Tempo sans synchro des couleurs."""
    options = (None, "", "BASE", "HC_HP", "TEMPO", "tempo", "HC_NUIT_WEEKEND", "INCONNU")
    exported, stuck = 0, []
    for option, offer in product(options, (None, "BASE", "HC_HP", "TEMPO")):
        async with sessions() as db:
            await fill(db, option=option, offer=offer, active=active, contract=contract)
            profile, _, _ = await HomeAssistantExporter(ENERGY)._get_pdl_contract_info(db, PRM)
            if profile.family == "TEMPO":
                exported += 1
                if not await tempo_needed(db):
                    stuck.append((option, offer))
            for table in reversed(Base.metadata.sorted_tables):
                await db.execute(table.delete())
            await db.commit()
    assert exported >= 10
    assert not stuck
