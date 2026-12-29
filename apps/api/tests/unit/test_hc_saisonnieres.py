"""Heures creuses saisonnières (réforme TURPE 7) : plages été / hiver saisies dans le client"""

from datetime import date
from types import SimpleNamespace

import pytest

from src.services import enedis_contract
from src.services.effective_contract import without_marks
from src.services.exporters.tariff import (
    DEFAULT_OFFPEAK_RANGES,
    SeasonalRanges,
    is_offpeak,
    offpeak_fraction,
    offpeak_slot_fraction,
    parse_offpeak_ranges,
    ranges_for_day,
    season_of,
    split_hp_hc_wh,
    with_seasons,
)
from src.services.sync import SyncService

SEASONS = {
    "since": "2026-11-01",
    "winter": ["00:00-06:00", "22:00-24:00"],
    "summer": ["02:00-06:00", "11:00-15:00"],
}
RAW = {"ranges": ["22:00-06:00"], "seasons": SEASONS}


def test_saison_ete_du_1er_avril_au_31_octobre():
    assert season_of(date(2027, 3, 31)) == "winter"
    assert season_of(date(2027, 4, 1)) == "summer"
    assert season_of(date(2027, 10, 31)) == "summer"
    assert season_of(date(2027, 11, 1)) == "winter"


def test_plages_habituelles_sans_les_saisons():
    # la clé « seasons » ne se mélange pas aux plages habituelles
    assert parse_offpeak_ranges(RAW) == [(22 * 60, 6 * 60)]
    assert parse_offpeak_ranges({"default": "HC (22H00-6H00)", "seasons": SEASONS}) == [(22 * 60, 6 * 60)]


def test_sans_saison_les_plages_restent_une_liste_simple():
    ranges = [(22 * 60, 6 * 60)]
    assert with_seasons(ranges, {"ranges": ["22:00-06:00"]}) is ranges
    assert with_seasons(ranges, {"ranges": ["22:00-06:00"], "seasons": {"summer": [], "winter": []}}) is ranges


def test_plages_du_jour_selon_la_saison_et_la_date_de_debut():
    ranges = with_seasons(parse_offpeak_ranges(RAW), RAW)
    assert isinstance(ranges, SeasonalRanges)
    assert ranges  # vraie comme une liste non vide
    # avant la date de début : plages habituelles
    assert ranges_for_day(ranges, date(2026, 10, 31)) == [(22 * 60, 6 * 60)]
    # hiver
    assert ranges_for_day(ranges, date(2026, 12, 15)) == [(0, 6 * 60), (22 * 60, 24 * 60)]
    # été
    assert ranges_for_day(ranges, date(2027, 7, 14)) == [(2 * 60, 6 * 60), (11 * 60, 15 * 60)]


def test_is_offpeak_suit_la_saison():
    ranges = with_seasons(parse_offpeak_ranges(RAW), RAW)
    ete, hiver, avant = date(2027, 7, 14), date(2027, 1, 14), date(2026, 10, 1)
    assert is_offpeak(ete, 12, 0, ranges)
    assert not is_offpeak(ete, 23, 0, ranges)
    assert not is_offpeak(hiver, 12, 0, ranges)
    assert is_offpeak(hiver, 23, 0, ranges)
    assert not is_offpeak(avant, 12, 0, ranges)
    assert is_offpeak(avant, 23, 0, ranges)


def test_fraction_de_creneau_et_ventilation():
    ranges = with_seasons(parse_offpeak_ranges(RAW), RAW)
    assert offpeak_slot_fraction(date(2027, 7, 14), "14:30", ranges) == 1.0
    assert offpeak_slot_fraction(date(2027, 1, 14), "14:30", ranges) == 0.0
    records = [
        SimpleNamespace(date=date(2027, 7, 14), interval_start="12:00", value=1000, raw_data=None),
        SimpleNamespace(date=date(2027, 1, 14), interval_start="12:00", value=1000, raw_data=None),
    ]
    assert split_hp_hc_wh(records, ranges) == {"hp": 500.0, "hc": 500.0}


def test_saison_non_saisie_et_sans_date_de_debut():
    raw = {"seasons": {"summer": ["11:00-17:00"]}}
    ranges = with_seasons(parse_offpeak_ranges(raw), raw)
    # aucune plage habituelle : 22h-6h pour l'hiver, non saisi
    assert list(ranges) == DEFAULT_OFFPEAK_RANGES
    assert is_offpeak(date(2025, 6, 1), 12, 0, ranges)
    assert is_offpeak(date(2027, 1, 14), 23, 0, ranges)


def test_date_de_debut_illisible_les_saisons_s_appliquent():
    raw = {"ranges": ["22:00-06:00"], "seasons": {"since": "bientôt", "summer": ["11:00-17:00"]}}
    ranges = with_seasons(parse_offpeak_ranges(raw), raw)
    assert is_offpeak(date(2020, 6, 1), 12, 0, ranges)


@pytest.mark.asyncio
async def test_synchro_conserve_les_saisons():
    service = SyncService.__new__(SyncService)
    service.db = None
    pdl = SimpleNamespace(name="PDL", selected_offer_id=None, activation_date=None, offpeak_hours=dict(RAW))
    await service._apply_remote_fields(pdl, {"offpeak_hours": {"ranges": ["23:00-07:00"]}})
    assert pdl.offpeak_hours == {"ranges": ["23:00-07:00"], "seasons": SEASONS}
    await service._apply_remote_fields(pdl, {"offpeak_hours": ["22:30-06:30"]})
    assert pdl.offpeak_hours == {"ranges": ["22:30-06:30"], "seasons": SEASONS}


def test_contrat_enedis_conserve_les_saisons(monkeypatch):
    monkeypatch.setattr(
        enedis_contract,
        "parse_contract",
        lambda _c: {"subscribed_power": 6, "offpeak_hours": {"default": "HC (23H00-7H00)"}, "activation_date": None},
    )
    pdl = SimpleNamespace(subscribed_power=None, offpeak_hours=dict(RAW), activation_date=None)
    enedis_contract.apply_contract_to_pdl(pdl, {})
    assert pdl.offpeak_hours == {"default": "HC (23H00-7H00)", "seasons": SEASONS}


# --- Exports : plages saisonnières selon l'option tarifaire (cf. exporters/base.py) ---

def _fake_db(pdl_row, contract_row, offer_row):
    from unittest.mock import AsyncMock, MagicMock, patch

    results = []
    for value in (pdl_row, contract_row, offer_row):
        result = MagicMock()
        result.first.return_value = value
        results.append(result)
    db = MagicMock()
    db.execute = AsyncMock(side_effect=results)
    return db


def _exporter():
    from src.services.exporters.home_assistant import HomeAssistantExporter

    exporter = HomeAssistantExporter.__new__(HomeAssistantExporter)
    exporter.config = {}
    exporter.prefix = "myelectricaldata"
    return exporter


def _pdl(option):
    return SimpleNamespace(pricing_option=option, offpeak_hours=dict(RAW), subscribed_power=6, selected_offer_id=None)


@pytest.mark.asyncio
async def test_export_hc_hp_applique_les_saisons():
    _, ranges, _ = await _exporter()._get_pdl_contract_info(_fake_db(_pdl("HC_HP"), None, None), "123")
    assert isinstance(ranges, SeasonalRanges)
    assert is_offpeak(date(2027, 7, 14), 12, 0, ranges)


@pytest.mark.asyncio
async def test_export_tempo_ignore_les_saisons():
    # Tempo : 22h-6h toute l'année, hors réforme des heures creuses
    _, ranges, _ = await _exporter()._get_pdl_contract_info(_fake_db(_pdl("TEMPO"), None, None), "123")
    assert not isinstance(ranges, SeasonalRanges)
    assert not is_offpeak(date(2027, 7, 14), 12, 0, ranges)
    assert is_offpeak(date(2027, 7, 14), 23, 0, ranges)


# --- Extension MED-146 : Zen Flex et BASE, stats serveur, route PATCH /pdl/{id}/contract ---


@pytest.mark.asyncio
async def test_export_zen_flex_ignore_les_saisons():
    # Zen Flex : grille EDF fixe (13h-18h, 20h-8h), même sur un PDL saisi en HC_HP
    pdl = SimpleNamespace(pricing_option="HC_HP", offpeak_hours=dict(RAW), subscribed_power=6, selected_offer_id="o1")
    offer = SimpleNamespace(offer_type="ZEN_FLEX", name="Zen Flex", hc_schedules=None)
    _, ranges, _ = await _exporter()._get_pdl_contract_info(_fake_db(pdl, None, offer), "123")
    assert not isinstance(ranges, SeasonalRanges)
    assert is_offpeak(date(2027, 7, 14), 14, 0, ranges)  # 13h-18h Zen Flex, pas 11h-15h d'été
    assert not is_offpeak(date(2027, 7, 14), 11, 0, ranges)


@pytest.mark.asyncio
async def test_export_base_ignore_les_saisons():
    _, ranges, _ = await _exporter()._get_pdl_contract_info(_fake_db(_pdl("BASE"), None, None), "123")
    assert not isinstance(ranges, SeasonalRanges)


@pytest.mark.asyncio
async def test_export_sans_saisons_inchange():
    # Témoin : un PDL sans « seasons » garde une liste simple, identique à avant
    pdl = SimpleNamespace(pricing_option="HC_HP", offpeak_hours={"ranges": ["22:00-06:00"]}, subscribed_power=6, selected_offer_id=None)
    _, ranges, _ = await _exporter()._get_pdl_contract_info(_fake_db(pdl, None, None), "123")
    assert type(ranges) is list
    assert ranges == [(22 * 60, 6 * 60)]


def test_stats_serveur_ventilent_selon_la_saison():
    # StatisticsService._split_hp_hc (HP/HC de l'année des capteurs HA) reçoit les plages de
    # _get_pdl_contract_info : midi est HC en été, HP en hiver, 23h l'inverse
    from src.services.statistics import StatisticsService

    ranges = with_seasons(parse_offpeak_ranges(RAW), RAW)
    rows = [
        SimpleNamespace(date=date(2027, 7, 14), interval_start="12:00", value=1000, raw_data=None),
        SimpleNamespace(date=date(2027, 1, 14), interval_start="12:00", value=2000, raw_data=None),
        SimpleNamespace(date=date(2027, 1, 14), interval_start="23:00", value=4000, raw_data=None),
    ]
    assert StatisticsService._split_hp_hc(rows, ranges) == (2000, 5000)
    # mêmes relevés, plages habituelles 22h-6h seules : seul 23h est HC
    assert StatisticsService._split_hp_hc(rows, parse_offpeak_ranges(RAW)) == (3000, 4000)


def test_bascule_au_1er_avril_et_au_1er_novembre():
    ranges = with_seasons(parse_offpeak_ranges(RAW), RAW)
    # hiver jusqu'au 31/3 inclus (23h HC), été dès le 1/4 (23h HP) ; retour en hiver le 1/11
    assert is_offpeak(date(2027, 3, 31), 23, 0, ranges)
    assert not is_offpeak(date(2027, 4, 1), 23, 0, ranges)
    assert not is_offpeak(date(2027, 10, 31), 23, 0, ranges)
    assert is_offpeak(date(2027, 11, 1), 23, 0, ranges)


async def _patch_contract(offpeak_before, body):
    from unittest.mock import AsyncMock, MagicMock, patch

    from src.config import settings
    from src.routers.pdl import PDLUpdateContract, update_pdl_contract

    pdl = SimpleNamespace(id="p1", usage_point_id="123", subscribed_power=6, offpeak_hours=offpeak_before)
    result = MagicMock()
    result.scalar_one_or_none.return_value = pdl
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    # Mode serveur : règle de fusion seule. Le client passe d'abord par la passerelle (test_med294_*)
    with patch.object(settings, "SERVER_MODE", True):
        response = await update_pdl_contract(
            pdl_id="p1", contract_data=PDLUpdateContract(**body), current_user=SimpleNamespace(id="u1"), db=db
        )
    assert response.success
    return pdl.offpeak_hours


@pytest.mark.asyncio
async def test_route_contrat_conserve_les_saisons_quand_les_plages_habituelles_changent():
    # PDLCard envoie une liste de plages : les saisons saisies restent (marque de saisie : tests MED-295)
    assert without_marks(await _patch_contract(dict(RAW), {"offpeak_hours": ["23:00-07:00"]})) == {
        "ranges": ["23:00-07:00"],
        "seasons": SEASONS,
    }


@pytest.mark.asyncio
async def test_route_contrat_enregistre_et_retire_les_saisons():
    # SeasonalOffpeakEditor : {ranges, seasons} pour enregistrer, seasons null pour désactiver
    saved = await _patch_contract({"ranges": ["22:00-06:00"]}, {"offpeak_hours": dict(RAW)})
    assert saved == RAW
    removed = await _patch_contract(dict(RAW), {"offpeak_hours": {"ranges": ["22:00-06:00"], "seasons": None}})
    assert removed == {"ranges": ["22:00-06:00"]}


def test_plages_qui_se_chevauchent_comptent_chaque_minute_une_fois():
    # plages qui se recouvrent : l'union compte, pas la somme (12h30-13h = 30 min creuses sur 60, pas 60)
    assert offpeak_fraction(date(2026, 12, 1), 12 * 60 + 30, 60, [(12 * 60, 14 * 60), (13 * 60, 15 * 60)]) == 1.0
    assert offpeak_fraction(date(2026, 12, 1), 12 * 60 + 30, 60, [(12 * 60 + 30, 13 * 60), (13 * 60, 15 * 60)]) == 1.0
    chevauchement = [(12 * 60, 13 * 60), (12 * 60 + 30, 13 * 60)]
    assert offpeak_fraction(date(2026, 12, 1), 12 * 60 + 30, 60, chevauchement) == 0.5


def test_releve_a_cheval_sur_minuit_suit_les_plages_du_lendemain():
    ranges = with_seasons(parse_offpeak_ranges(RAW), {"ranges": ["22:00-06:00"], "seasons": {**SEASONS, "since": None}})
    # 31/03 (hiver) 23h30 + 60 min : 23h30-24h00 en hiver (HC), 0h00-0h30 le 1/04 en été (HP, l'été ne creuse que 2h-6h)
    assert offpeak_fraction(date(2027, 3, 31), 23 * 60 + 30, 60, ranges) == pytest.approx(0.5)
    # 31/10 (été) 23h30 + 60 min : 23h30-24h00 en été (HP), 0h00-0h30 le 1/11 en hiver (HC)
    assert offpeak_fraction(date(2027, 10, 31), 23 * 60 + 30, 60, ranges) == pytest.approx(0.5)
    # même saison des deux côtés : inchangé
    assert offpeak_fraction(date(2027, 12, 10), 23 * 60 + 30, 60, ranges) == 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize("option", ["TEMPO", "HC_HP"])
async def test_export_sans_plages_selon_option(option):
    # MED-236 (#274) : Tempo utilise 22 h-6 h, HC_HP conserve une liste vide.
    pdl = SimpleNamespace(pricing_option=option, offpeak_hours=None, subscribed_power=6, selected_offer_id=None)
    _, ranges, _ = await _exporter()._get_pdl_contract_info(_fake_db(pdl, None, None), "123")
    if option == "TEMPO":
        assert ranges == list(DEFAULT_OFFPEAK_RANGES)
        assert is_offpeak(date(2027, 7, 14), 23, 0, ranges)
        assert not is_offpeak(date(2027, 7, 14), 12, 0, ranges)
    else:
        assert ranges == []
