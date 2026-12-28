"""Lecture des grilles publiques EDF de 2026."""

import logging

import pytest
from src.services.price_scrapers import base, safe_download
from src.services.price_scrapers.base import GrilleInattendueError
from src.services.price_scrapers.edf_scraper import EDFPriceScraper

pytestmark = pytest.mark.usefixtures("grilles_edf")

# Titre et date, sans lesquels un document n'est pas reconnu (MED-283)
ENTETE = "« Tarif Bleu »\nApplicable au 1er aout 2026\n"
LIRE_DANS_UN_PROCESSUS = base.run_sync_in_process  # La vraie, avant que grilles_edf ne la remplace


@pytest.mark.asyncio
async def test_edf_scraper_offers():
    """Toutes les options et puissances de la grille du 01/08/2026"""
    scraper = EDFPriceScraper()
    offers = await scraper.scrape()

    # Should have offers for BASE, HC_HP, and TEMPO
    assert len(offers) > 0

    # Check BASE offers
    base_offers = [o for o in offers if o.offer_type == "BASE"]
    assert len(base_offers) == 9  # 9 power levels (3, 6, 9, 12, 15, 18, 24, 30, 36)

    # Check HC_HP offers
    hc_hp_offers = [o for o in offers if o.offer_type == "HC_HP"]
    assert len(hc_hp_offers) == 9  # 9 power levels (3-36, 3 kVA ajoutée par la grille du 01/08/2026)

    # Check TEMPO offers
    tempo_offers = [o for o in offers if o.offer_type == "TEMPO"]
    assert len(tempo_offers) == 8  # 8 power levels

    # Validate a BASE offer
    base_6kva = next((o for o in base_offers if o.power_kva == 6), None)
    assert base_6kva is not None
    assert base_6kva.name == "Tarif Bleu"
    assert base_6kva.subscription_price > 0
    assert base_6kva.base_price is not None
    assert base_6kva.base_price > 0
    assert base_6kva.hc_price is None
    assert base_6kva.hp_price is None


@pytest.mark.asyncio
async def test_edf_scraper_validate_data():
    """Test data validation"""
    scraper = EDFPriceScraper()
    offers = await scraper.scrape()

    # Validation should pass for the published grid
    is_valid = await scraper.validate_data(offers)
    assert is_valid is True


@pytest.mark.asyncio
async def test_edf_scraper_base_offer_structure():
    """Test BASE offer structure"""
    scraper = EDFPriceScraper()
    offers = await scraper.scrape()

    base_offer = next((o for o in offers if o.offer_type == "BASE"), None)
    assert base_offer is not None
    assert base_offer.offer_type == "BASE"
    assert base_offer.base_price is not None
    assert base_offer.base_price > 0
    assert base_offer.hc_price is None
    assert base_offer.hp_price is None
    assert base_offer.power_kva in [3, 6, 9, 12, 15, 18, 24, 30, 36]


@pytest.mark.asyncio
async def test_edf_scraper_hchp_offer_structure():
    """Test HC/HP offer structure"""
    scraper = EDFPriceScraper()
    offers = await scraper.scrape()

    hchp_offer = next((o for o in offers if o.offer_type == "HC_HP"), None)
    assert hchp_offer is not None
    assert hchp_offer.offer_type == "HC_HP"
    assert hchp_offer.base_price is None
    assert hchp_offer.hc_price is not None
    assert hchp_offer.hp_price is not None
    assert hchp_offer.hc_price > 0
    assert hchp_offer.hp_price > 0
    assert hchp_offer.hc_price < hchp_offer.hp_price  # HC should be cheaper than HP


@pytest.mark.asyncio
async def test_edf_scraper_tempo_offer_structure():
    """Test TEMPO offer structure"""
    scraper = EDFPriceScraper()
    offers = await scraper.scrape()

    tempo_offer = next((o for o in offers if o.offer_type == "TEMPO"), None)
    assert tempo_offer is not None
    assert tempo_offer.offer_type == "TEMPO"
    assert tempo_offer.tempo_blue_hc is not None
    assert tempo_offer.tempo_blue_hp is not None
    assert tempo_offer.tempo_white_hc is not None
    assert tempo_offer.tempo_white_hp is not None
    assert tempo_offer.tempo_red_hc is not None
    assert tempo_offer.tempo_red_hp is not None

    # Verify price progression: Blue < White < Red
    assert tempo_offer.tempo_blue_hp < tempo_offer.tempo_white_hp
    assert tempo_offer.tempo_white_hp < tempo_offer.tempo_red_hp

    # Verify HC < HP for each color
    assert tempo_offer.tempo_blue_hc < tempo_offer.tempo_blue_hp
    assert tempo_offer.tempo_white_hc < tempo_offer.tempo_white_hp
    assert tempo_offer.tempo_red_hc < tempo_offer.tempo_red_hp


ABONNEMENTS = {3: 12.13, 6: 15.86, 9: 19.88, 12: 23.76, 15: 27.40, 18: 31.14, 24: 39.14, 30: 46.47, 36: 53.88}


@pytest.mark.parametrize("option", ["BASE", "HC_HP"])
async def test_prix_aout_2026(option):
    offres = await EDFPriceScraper().fetch_offers()
    tarifs = {o.power_kva: o for o in offres if o.name == "Tarif Bleu" and o.offer_type == option}
    assert tarifs.keys() == ABONNEMENTS.keys()
    for puissance, abonnement in ABONNEMENTS.items():
        offre = tarifs[puissance]
        assert offre.subscription_price == pytest.approx(abonnement)
        if option == "BASE":
            assert offre.base_price == pytest.approx(0.2001 if puissance <= 6 else 0.1985)
        else:
            assert (offre.hp_price, offre.hc_price) == pytest.approx((0.2142, 0.1589))


@pytest.mark.parametrize(("puissance", "abonnement"), [(6, 15.80), (36, 53.76)])
async def test_prix_tempo_aout_2026(puissance, abonnement):
    offres = await EDFPriceScraper().fetch_offers()
    offre = next(o for o in offres if o.offer_type == "TEMPO" and o.power_kva == puissance)
    assert (
        offre.subscription_price, offre.tempo_blue_hc, offre.tempo_blue_hp,
        offre.tempo_white_hc, offre.tempo_white_hp, offre.tempo_red_hc, offre.tempo_red_hp,
    ) == pytest.approx((abonnement, 0.1356, 0.1654, 0.1536, 0.1921, 0.1615, 0.7295))


async def test_ancienne_grille(grilles_edf):
    url = EDFPriceScraper.TARIFF_BLEU_URL
    entete = "Option Tempo (TTC)"
    tempo = grilles_edf[url].split(entete, 1)[1]
    lignes = [ENTETE, "Option Base (TTC) Option Heures Creuses (TTC)", "Pleines Creuses", "3 11,73 19,52"]
    for puissance in list(ABONNEMENTS)[1:]:
        entier = puissance + 9
        lignes.append(f"{puissance} {entier},47 19,52 {puissance} {entier},74 20,81 16,35")
    grilles_edf[url] = "\n".join([*lignes, entete + tempo])
    offres = await EDFPriceScraper().fetch_offers()
    base = {o.power_kva: o for o in offres if o.name == "Tarif Bleu" and o.offer_type == "BASE"}
    heures = {o.power_kva: o for o in offres if o.name == "Tarif Bleu" and o.offer_type == "HC_HP"}
    assert base.keys() == ABONNEMENTS.keys()
    assert heures.keys() == ABONNEMENTS.keys() - {3}
    for puissance, offre in base.items():
        abonnement = 11.73 if puissance == 3 else puissance + 9.47
        assert (offre.subscription_price, offre.base_price) == pytest.approx((abonnement, 0.1952))
    for puissance, offre in heures.items():
        assert (offre.subscription_price, offre.hp_price, offre.hc_price) == pytest.approx(
            (puissance + 9.74, 0.2081, 0.1635)
        )


@pytest.mark.parametrize(("originale", "fautive"), [
    ("36 53,88 21,42 15,89", "36"),
    ("36 53,88 21,42 15,89", "36 53,88"),
    ("36 53,88 21,42 15,89", "36 53,88 21,42"),
    ("36 53,88 21,42 15,89", "42 53,88 21,42 15,89"),
    ("36 53,88 21,42 15,89", "36 53,88 21,42 15,89 1"),
    ("36 53,88 21,42 15,89", "36 53,88 21,42 15,89 1 2"),
    ("36 53,76 13,56 16,54 15,36 19,21 16,15 72,95", "36 53,76 13,56 16,54 15,36 19,21 16,15"),
], ids=["puissance-seule", "base-hc-2", "hc-amputee-vue-comme-base", "puissance-inconnue", "base-hc-5", "base-hc-6", "tempo-7"])
async def test_rejette_ligne_inattendue(grilles_edf, originale, fautive, caplog):
    url = EDFPriceScraper.TARIFF_BLEU_URL
    assert originale in grilles_edf[url].splitlines()
    grilles_edf[url] = grilles_edf[url].replace(originale, fautive)
    scraper = EDFPriceScraper()
    with pytest.raises(GrilleInattendueError) as erreur:
        scraper.parse_document([grilles_edf[url].splitlines()])
    assert f"« {fautive} »" in str(erreur.value)
    with caplog.at_level(logging.ERROR):
        assert await EDFPriceScraper(scraper_urls=[url]).scrape() == []
    assert any(r.levelno >= logging.ERROR for r in caplog.records)
    offres = await scraper.scrape()
    assert {offre.offer_url for offre in offres} == {EDFPriceScraper.ZEN_WEEKEND_URL}
    assert any(f"« {fautive} »" in motif for motif in scraper.unread)


async def test_intitule_base_renomme(grilles_edf):
    """Les deux tableaux sont côte à côte : un seul intitulé reconnu suffit à les lire"""
    url = EDFPriceScraper.TARIFF_BLEU_URL
    assert "Option Base (TTC)" in grilles_edf[url]
    grilles_edf[url] = grilles_edf[url].replace("Option Base (TTC)", "Option de Base (TTC)")
    offres = [o for o in await EDFPriceScraper().fetch_offers() if o.name == "Tarif Bleu"]
    for option in ("BASE", "HC_HP"):
        assert {o.power_kva for o in offres if o.offer_type == option} == ABONNEMENTS.keys()


@pytest.mark.parametrize(("grille", "manquantes"), [
    ("Base 36\nOption Tempo\n36 53,76 13,56 16,54 15,36 19,21 16,15 72,95", "Base, Heures Creuses"),
    ("Option Base\n36 53,88 19,85\nOption Tempo\n36 53,76 13,56 16,54 15,36 19,21 16,15 72,95", "Heures Creuses"),
    ("Option Base Option Heures Creuses\n36 53,88 19,85 36 53,88 21,42 15,89", "Tempo"),
    ("", "Base, Heures Creuses, Tempo"),
], ids=["base-et-hc", "hc", "tempo", "vide"])
async def test_rejette_option_sans_ligne(grilles_edf, grille, manquantes):
    """Une option disparue sans erreur ferait désactiver toutes ses offres"""
    grilles_edf[EDFPriceScraper.TARIFF_BLEU_URL] = ENTETE + grille
    scraper = EDFPriceScraper()
    with pytest.raises(GrilleInattendueError, match=f": {manquantes}$"):
        scraper.parse_document([(ENTETE + grille).splitlines()])
    offres = await scraper.scrape()
    assert {offre.offer_url for offre in offres} == {EDFPriceScraper.ZEN_WEEKEND_URL}
    assert any(motif.endswith(f": {manquantes}") for motif in scraper.unread)


def _pdf(lignes):
    """PDF minimal d'une page, une ligne de texte par ligne du tableau (ASCII, sans parenthèse)."""
    texte = "BT /F1 9 Tf 12 TL 40 800 Td " + " ".join(f"({ligne}) Tj T*" for ligne in lignes) + " ET"
    objets = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        f"<</Length {len(texte)}>>stream\n{texte}\nendstream\n",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
    ]
    corps, positions = "%PDF-1.4\n", []
    for numero, objet in enumerate(objets, 1):
        positions.append(len(corps))
        corps += f"{numero} 0 obj{objet}endobj\n"
    table = "".join(f"{position:010d} 00000 n \n" for position in positions)
    fin = f"xref\n0 6\n0000000000 65535 f \n{table}trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(corps)}\n%%EOF"
    return (corps + fin).encode("ascii")


async def test_lecture_dans_le_processus_pdf(monkeypatch):
    """Le PDF est lu dans un autre processus, l'analyse et ses éléments non lus restent dans celui du serveur."""
    tempo = "36 53,76 13,56 16,54 15,36 19,21 16,15 72,95"
    contenu = _pdf([
        "\\253 Tarif Bleu \\273", "Applicable au 1er aout 2026", "Option Base Option Heures Creuses", "Pleines Creuses",
        "36 53,88 19,85", "36 53,88 21,42 15,89", "Option Tempo",
        "Bleu Bleu Blanc Blanc Rouge Rouge", "HC HP HC HP HC HP", tempo,
    ])

    async def telecharger(url):
        return contenu

    monkeypatch.setattr(safe_download, "download", telecharger)
    monkeypatch.setattr(base, "run_sync_in_process", LIRE_DANS_UN_PROCESSUS)
    scraper = EDFPriceScraper(scraper_urls=[EDFPriceScraper.TARIFF_BLEU_URL])
    offres = await scraper.fetch_offers()
    assert {(o.offer_type, o.power_kva) for o in offres} == {("BASE", 36), ("HC_HP", 36), ("TEMPO", 36)}
    assert next(o for o in offres if o.offer_type == "BASE").base_price == pytest.approx(0.1985)
    manquantes = "6 kVA, 9 kVA, 12 kVA, 15 kVA, 18 kVA, 24 kVA, 30 kVA"
    assert scraper.unread == [
        f"Tarif Bleu, option Base : 3 kVA, {manquantes}",
        f"Tarif Bleu, option Heures Creuses : 3 kVA, {manquantes}",
        f"Tarif Bleu, option Tempo : {manquantes}",
    ]


async def test_document_qui_n_est_pas_un_pdf(monkeypatch):
    """Une page web servie à la place du PDF : le refus revient du processus de lecture (pickle)."""

    async def telecharger(url):
        return b"<html>Maintenance</html>"

    monkeypatch.setattr(safe_download, "download", telecharger)
    monkeypatch.setattr(base, "run_sync_in_process", LIRE_DANS_UN_PROCESSUS)
    scraper = EDFPriceScraper()
    assert await scraper.scrape() == []
    assert "Grille_prix_Tarif_Bleu.pdf" in scraper.failure_reason and "PDF lisible" in scraper.failure_reason
