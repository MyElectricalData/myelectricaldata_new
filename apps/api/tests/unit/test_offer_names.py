"""Noms d'offres canoniques : le nom commercial seul (MED-22).

La puissance est portée par `power_kva` et l'option par `offer_type` : ni l'une ni l'autre
ne doit se retrouver dans `name`, sinon une même offre existe sous plusieurs noms
(ex. "Tarif Bleu" et "Tarif Bleu - 9 kVA" actives en même temps).
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.routers import energy_offers
from src.services.price_scrapers import edf_scraper
from src.services.price_scrapers.edf_scraper import EDFPriceScraper


class _FakePdf:
    pages: list = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def zen_offers(monkeypatch):
    """Offres Zen Week-End construites par le scraper, sans PDF ni réseau."""
    monkeypatch.setattr(edf_scraper.pdfplumber, "open", lambda *_: _FakePdf())
    scraper = EDFPriceScraper()
    monkeypatch.setattr(
        scraper, "_extract_zen_weekend_prices",
        lambda _: {6: {"subscription": 15.0, "semaine": 0.25, "weekend": 0.18}},
    )
    monkeypatch.setattr(
        scraper, "_extract_zen_hc_weekend_prices",
        lambda _: {6: {"subscription": 15.5, "hp_semaine": 0.27, "hc_semaine": 0.20,
                       "hp_weekend": 0.19, "hc_weekend": 0.17}},
    )
    monkeypatch.setattr(
        scraper, "_extract_zen_flex_prices",
        lambda _: {6: {"subscription": 14.0, "hc_eco": 0.16, "hp_eco": 0.21,
                       "hc_sobriete": 0.20, "hp_sobriete": 0.70}},
    )
    return scraper._parse_zen_weekend_pdf(b"%PDF")


def test_zen_weekend_trois_options(zen_offers):
    assert sorted(o.offer_type for o in zen_offers) == ["BASE_WEEKEND", "HC_WEEKEND", "SEASONAL"]


def test_zen_weekend_nom_commercial_seul(zen_offers):
    noms = {o.offer_type: o.name for o in zen_offers}
    assert noms == {
        "BASE_WEEKEND": "Zen Week-End",
        "HC_WEEKEND": "Zen Week-End",
        # Type SEASONAL voulu depuis MED-33, ZEN_FLEX dupliquerait les offres en base.
        # "Option Flex" dans le nom est le seul repère Zen Flex pour is_zen_flex_offer
        # dans l'export Home Assistant (MED-21).
        "SEASONAL": "Zen Week-End - Option Flex",
    }


def test_zen_flex_du_scraper_reconnue_par_is_zen_flex_offer(zen_offers):
    """Garde-fou MED-179 : l'offre Flex du scraper doit rester reconnue par l'export
    alors qu'elle est typée SEASONAL."""
    from src.services.exporters.tariff import is_zen_flex_offer

    reconnues = [o for o in zen_offers if is_zen_flex_offer(o.offer_type, o.name)]
    assert len(reconnues) == 1
    assert reconnues[0].offer_type == "SEASONAL"
    assert all(
        not is_zen_flex_offer(o.offer_type, o.name)
        for o in zen_offers if o.offer_type in {"BASE_WEEKEND", "HC_WEEKEND"}
    )


def test_zen_weekend_puissance_dans_power_kva(zen_offers):
    assert all(o.power_kva == 6 for o in zen_offers)
    assert not any("kVA" in o.name for o in zen_offers)


@pytest.mark.asyncio
async def test_contribution_multi_puissances_sans_kva_dans_le_nom(monkeypatch):
    monkeypatch.setattr(energy_offers, "deactivate_previous_offers", AsyncMock(return_value=0))
    monkeypatch.setattr(energy_offers, "find_same_day_offer", AsyncMock(return_value=None))
    monkeypatch.setattr(energy_offers, "check_weekend_family", AsyncMock(return_value=None))
    db = MagicMock()
    db.flush = AsyncMock()
    db.execute = AsyncMock()
    contribution = SimpleNamespace(
        id="c1",
        contribution_type="NEW_OFFER",
        existing_provider_id="p1",
        provider_name=None,
        provider_website=None,
        offer_name="Classique",
        offer_type="BASE",
        description=None,
        pricing_data={},
        power_variants=[
            {"power_kva": 6, "subscription_price": 12.0, "base_price": 0.2},
            {"power_kva": 9, "subscription_price": 15.0, "base_price": 0.2},
        ],
        hc_schedules=None,
        valid_from=None,
        price_sheet_url=None,
        status="PENDING",
    )

    await energy_offers.apply_contribution_changes(contribution, db, reviewer_id="admin")

    created = [c.args[0] for c in db.add.call_args_list if c.args[0].__class__.__name__ == "EnergyOffer"]
    assert [(o.name, o.power_kva) for o in created] == [("Classique", 6), ("Classique", 9)]


# Mêmes cas que la migration f4a9c1d7b3e5 : le backend doit produire les noms qu'elle produit
from tests.integration.test_migration_clean_offer_names_v2 import CAS  # noqa: E402


@pytest.mark.parametrize(("brut", "_type", "attendu"), CAS)
def test_clean_offer_name_meme_regle_que_la_migration(brut, _type, attendu):
    from src.services.offer_names import clean_offer_name

    assert clean_offer_name(brut) == attendu


@pytest.mark.parametrize("marqueur", [
    "[SUPPRESSION] EDF - Tarif Bleu - 6 kVA",
    "[RENOMMAGE] Classique - 6 kVA",
    "[SUPPRESSION FOURNISSEUR] OHM",
])
def test_clean_offer_name_laisse_les_marqueurs(marqueur):
    from src.services.offer_names import clean_offer_name

    assert clean_offer_name(marqueur) == marqueur


@pytest.mark.asyncio
async def test_contribution_une_seule_offre_nom_normalise(monkeypatch):
    monkeypatch.setattr(energy_offers, "deactivate_previous_offers", AsyncMock(return_value=0))
    monkeypatch.setattr(energy_offers, "find_same_day_offer", AsyncMock(return_value=None))
    monkeypatch.setattr(energy_offers, "check_weekend_family", AsyncMock(return_value=None))
    db = MagicMock()
    db.flush = AsyncMock()
    db.execute = AsyncMock()
    contribution = SimpleNamespace(
        id="c2",
        contribution_type="NEW_OFFER",
        existing_provider_id="p1",
        provider_name=None,
        provider_website=None,
        offer_name="Zen Fixe - Option Base - 9 kVA",
        offer_type="BASE",
        description=None,
        pricing_data={"subscription_price": 15.0, "base_price": 0.2},
        power_variants=None,
        power_kva=9,
        hc_schedules=None,
        valid_from=None,
        price_sheet_url=None,
        status="PENDING",
    )

    await energy_offers.apply_contribution_changes(contribution, db, reviewer_id="admin")

    created = [c.args[0] for c in db.add.call_args_list if c.args[0].__class__.__name__ == "EnergyOffer"]
    assert [(o.name, o.power_kva) for o in created] == [("Zen Fixe", 9)]


@pytest.mark.parametrize("brut", ["Zen Week-End - Option Flex - 6 kVA", "Zen Week-End - Option Flex 6 kVA"])
def test_zen_flex_nettoyee_reste_reconnue_par_l_export_home_assistant(brut):
    """MED-21 / MED-27 : une Zen Flex servie en SEASONAL se reconnaît à « Option Flex » dans le nom
    (is_zen_flex_offer). Le nom nettoyé par la migration et les contributions doit garder ce repère,
    clients déjà déployés compris."""
    from src.services.exporters.tariff import is_zen_flex_offer
    from src.services.offer_names import clean_offer_name

    nettoye = clean_offer_name(brut)
    assert nettoye == "Zen Week-End - Option Flex"
    assert is_zen_flex_offer("SEASONAL", nettoye)
    # et une offre qui ne l'est pas ne le devient pas
    assert not is_zen_flex_offer("SEASONAL", clean_offer_name("FlexiWatt 2 saisons - 6 kVA"))


def test_repli_tarif_bleu_de_l_export_ha_prend_la_grille_courante():
    """Après la migration, "Tarif Bleu" désigne aussi l'ancienne grille désactivée et l'historique :
    le repli de l'export HA (PDL sans offre choisie) ne doit retenir que la grille courante la plus récente."""
    from sqlalchemy.dialects import postgresql

    from src.services.exporters.home_assistant import tarif_bleu_fallback_query

    sql = str(tarif_bleu_fallback_query("BASE", 6).compile(dialect=postgresql.dialect())).lower()
    assert "energy_offers.is_active" in sql
    assert "energy_offers.valid_to is null" in sql
    assert "order by energy_offers.valid_from desc nulls last" in sql
