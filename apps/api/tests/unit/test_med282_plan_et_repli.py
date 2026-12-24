"""MED-282 : alias Tempo face au vrai catalogue EDF, et prix codés en dur signalés par chaque scraper."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.models import EnergyOffer
from src.services.offer_sync_plan import build_plan
from src.services.price_scrapers import AlpiqScraper, PrimeoEnergiePriceScraper, VattenfallScraper, alpiq_scraper
from tests.unit.med282_support import DECEMBRE, FEVRIER, lue


def grille(identifiant, **champs):
    return EnergyOffer(id=identifiant, **(lue(valid_from=FEVRIER).to_dict() | champs))


def test_alias_tempo_a_cote_du_tarif_bleu_base():
    """En prod, « Tarif Bleu » est ouvert en BASE : l'alias se décide sur le type TEMPO, pas sur le nom seul."""
    ouvertes = [
        grille("base"),
        grille("tempo-6", name="Tempo", offer_type="TEMPO", base_price=None, tempo_blue_hc=0.13),
    ]
    lecture = [
        lue(),
        lue(offer_type="TEMPO", base_price=None, tempo_blue_hc=0.14),
        lue(offer_type="TEMPO", base_price=None, tempo_blue_hc=0.14, power_kva=9),
    ]
    plan = build_plan("EDF", ouvertes, lecture)
    assert [(c.offer.id, c.action) for c in plan.changes] == [("tempo-6", "replace")]
    assert [tuple(c.key) for c in plan.creations] == [("Tempo", "TEMPO", 9)], "Une puissance neuve suit le nom du catalogue"
    assert plan.absent == [] and plan.unchanged == 1


def test_lecture_en_double_identique_compte_une_fois():
    plan = build_plan("EDF", [grille("base")], [lue(), lue()])
    assert plan.unchanged == 1 and plan.conflicts == []


def test_lecture_sans_date_commence_aujourd_hui():
    soir = datetime(2026, 12, 24, 23, 30, tzinfo=UTC)  # déjà le 25 à Paris
    plan = build_plan("EDF", [grille("base")], [lue(valid_from=None, base_price=0.3)], now=soir)
    assert plan.changes[0].day.isoformat() == "2026-12-25"


def test_ordre_et_horodatage_sans_effet_sur_l_empreinte():
    ouvertes = [grille("a"), grille("b", name="Zen")]
    lecture = [lue(base_price=0.3, valid_from=DECEMBRE), lue(name="Zen")]
    empreinte = build_plan("EDF", ouvertes, lecture).fingerprint
    assert build_plan("EDF", ouvertes[::-1], lecture[::-1]).fingerprint == empreinte
    lecture[0].valid_from = datetime(2026, 12, 2, tzinfo=UTC)
    assert build_plan("EDF", ouvertes, lecture).fingerprint != empreinte, "La date de début fait partie de l'aperçu"


def test_primeo_signale_les_prix_absents_du_pdf():
    scraper = PrimeoEnergiePriceScraper()
    assert scraper._parse_pdf("grille devenue illisible"), "Le scraper complète avec ses constantes"
    assert scraper.used_fallback is True
    assert "abonnement" in scraper.fallback_reason and "kWh" in scraper.fallback_reason


@pytest.mark.parametrize("change", [False, True], ids=["pdf_connu", "prix_change"])
def test_vattenfall_constantes_valables_seulement_si_le_pdf_les_montre(change):
    scraper = VattenfallScraper()
    offres = scraper._get_fallback_offers()
    prix = [f"{o.subscription_price:.2f}" for o in offres]
    prix += [f"{p * 100:.2f}" for o in offres for p in (o.base_price, o.hp_price, o.hc_price) if p]
    texte = " ".join(prix).replace(".", ",")
    if change:
        texte = texte.replace("18,72", "19,05")
    assert scraper._parse_pdf(texte)
    assert scraper.used_fallback is change
    assert (scraper.fallback_reason or "").endswith("18.72" if change else "")


def test_alpiq_refuse_un_prix_absent_du_pdf():
    assert AlpiqScraper._read_price({"hp_alpiq": 0.2}, "hp_alpiq") == 0.2
    with pytest.raises(ValueError):
        AlpiqScraper._read_price({"hp_alpiq": 0.2}, "hc_alpiq")


def test_alpiq_garde_l_offre_lisible_du_pdf_commun(monkeypatch):
    class Pdf:
        pages = [SimpleNamespace(extract_text=lambda texte=texte: texte) for texte in ("stable", "", "reference", "")]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    lus = {"stable": {"base_alpiq": 0.18, "hp_alpiq": 0.19, "hc_alpiq": 0.15}, "reference": {"hp_alpiq": 0.2}}
    scraper = AlpiqScraper()
    monkeypatch.setattr(alpiq_scraper.pdfplumber, "open", lambda *_: Pdf())
    monkeypatch.setattr(scraper, "_extract_prices_from_text", lus.get)
    offres = scraper._parse_general_pdf(b"")
    assert {o.name for o in offres} == {"Électricité Stable -8%"}, "Une offre illisible ne fait pas perdre l'autre"
    assert {o.base_price for o in offres if o.offer_type == "BASE"} == {0.18}
