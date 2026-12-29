"""Cas limites de l'option tarifaire prise sur l'offre choisie (suite de #214, MED-125)

Tests de caractérisation : ils figent le comportement de `_get_pdl_contract_info` hors des cas
couverts par test_export_option_offre_choisie.py (offre BASE, offre inconnue, offre introuvable ou
sans type, option du PDL BASE, code de contrat lisible face à une offre choisie).
"""

import logging
from types import SimpleNamespace

import pytest

from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile
from .med293_support import PRM, Client, client_local as client_local
from tests.unit.test_export_option_offre_choisie import contract, fake_db, make_exporter, offer, pdl


async def contract_info(db: object) -> tuple[TariffProfile, list[tuple[int, int]], int | None]:
    return await make_exporter()._get_pdl_contract_info(db, "123")  # type: ignore[arg-type]


async def test_offre_base_garde_les_plages_du_contrat() -> None:
    profile, ranges, _ = await contract_info(
        fake_db(pdl(None), contract("BTINFMUDT", {"default": "HC (22H00-6H00)"}), offer("BASE", "Base"))
    )
    assert profile == TariffProfile("BASE")
    assert ranges == [(1320, 360)]


async def test_offre_de_type_inconnu_retombe_en_base_avec_avertissement(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        profile, _, _ = await contract_info(fake_db(pdl(None), None, offer("XYZ", "Inconnue")))
    assert profile == TariffProfile("BASE")
    assert "non reconnue 'XYZ'" in caplog.text


async def test_offre_choisie_sans_avertissement_sur_le_code_du_contrat(caplog: pytest.LogCaptureFixture) -> None:
    """Le code d'acheminement remplacé par l'offre choisie ne doit pas annoncer un export en BASE"""
    with caplog.at_level(logging.WARNING):
        profile, _, _ = await contract_info(fake_db(pdl(None), contract("BTINFMUDT"), offer("TEMPO")))
    assert profile.family == "TEMPO"
    assert "non reconnue" not in caplog.text


async def test_offre_hc_hp_choisie_sur_option_base(client: Client) -> None:
    await client.choisir("HC_HP")
    client.pdl.pricing_option = "BASE"
    await client.db.delete(client.contrat)
    await client.db.commit()
    profile, _, _ = await HomeAssistantExporter({})._get_pdl_contract_info(client.db, PRM)
    assert profile == TariffProfile("HC_HP")


async def test_offre_introuvable_garde_le_code_du_contrat() -> None:
    profile, _, _ = await contract_info(fake_db(pdl(None), contract("TEMPO", None), None))
    assert profile.family == "TEMPO"


async def test_offre_sans_type_garde_le_code_du_contrat() -> None:
    sans_type = SimpleNamespace(offer_type="", name="Sans type", hc_schedules=None)
    profile, _, _ = await contract_info(fake_db(pdl(None), contract("TEMPO", None), sans_type))
    assert profile.family == "TEMPO"


async def test_offre_choisie_l_emporte_sur_un_code_de_contrat_lisible() -> None:
    """Sans option de la passerelle, l'offre choisie passe avant tout code du contrat, même lisible"""
    profile, _, _ = await contract_info(fake_db(pdl(None), contract("TEMPO", None), offer("HC_HP", "HC")))
    assert profile == TariffProfile("HC_HP")
