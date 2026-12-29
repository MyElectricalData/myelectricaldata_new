"""Calendrier Tempo à la demande : offre Tempo choisie sur un PDL à option HC_HP (issue #280, MED-246)

La carte Linky compte les coûts d'une offre Tempo choisie au prix de la couleur du jour, même si la
passerelle donne l'option HC_HP au PDL : le client doit alors synchroniser les couleurs Tempo, sans
quoi les coûts restent à -1 quand les capteurs Tempo de Home Assistant sont coupés.
Depuis MED-293 (#294), c'est vrai aussi d'une option BASE : l'offre choisie décide. Une offre Base garde une
option Tempo, dont les séries par couleur ont encore besoin du calendrier.
"""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import PDL, Base, EnergyOffer, EnergyProvider, ExportConfig, ExportType, User
from src.services.calendar_demand import tempo_needed

HA_SANS_TEMPO = {"mqtt_enabled": True, "export_rte_tempo": False, "export_edf_tempo": False}


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.mark.parametrize("ha_config", [None, HA_SANS_TEMPO], ids=["sans_export", "ha_sans_capteur_tempo"])
@pytest.mark.parametrize("option,offre,attendu", [
    pytest.param("HC_HP", "TEMPO", True, id="cas_a_option_hc_hp_offre_tempo"),
    pytest.param("HC_HP", "HC_HP", False, id="option_hc_hp_offre_hc_hp"),
    pytest.param("BASE", "TEMPO", True, id="base_offre_tempo"),
    pytest.param("TEMPO", "BASE", True, id="tempo_offre_base"),
    pytest.param("TEMPO", "HC_HP", False, id="tempo_offre_hc_hp"),
    pytest.param(None, "TEMPO", True, id="sans_option_offre_tempo"),
])
async def test_tempo_needed_offre_tempo_choisie(sessions, ha_config, option, offre, attendu) -> None:
    async with sessions() as db:
        if ha_config is not None:
            db.add(ExportConfig(name="ha", export_type=ExportType.HOME_ASSISTANT, config=ha_config, is_enabled=True))
        db.add_all([
            User(id="user", email="a@example.com", hashed_password="x", client_id="client", client_secret="secret"),
            EnergyProvider(id="edf", name="EDF"),
            EnergyOffer(id="offre", provider_id="edf", name="Offre", offer_type=offre, subscription_price=1),
            PDL(usage_point_id="12345678901234", user_id="user", is_active=True, pricing_option=option,
                selected_offer_id="offre"),
        ])
        await db.commit()
        assert await tempo_needed(db) is attendu
