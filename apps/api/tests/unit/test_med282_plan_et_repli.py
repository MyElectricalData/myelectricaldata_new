"""MED-282 : alias Tempo face au vrai catalogue EDF et motifs d'échec d'une lecture."""

from datetime import UTC, datetime

import pytest

from src.models import EnergyOffer
from src.services.offer_sync_plan import build_plan
from src.services.price_scrapers import AlpiqScraper
from src.services.price_scrapers.base import admin_reason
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


def test_alias_tempo_decide_puissance_par_puissance():
    """Une puissance nommée « Tarif Bleu » n'empêche pas de reconnaître celles nommées « Tempo »."""
    tempo = {"offer_type": "TEMPO", "base_price": None, "tempo_blue_hc": 0.13}
    ouvertes = [grille("bleu-6", **tempo), grille("tempo-9", name="Tempo", power_kva=9, **tempo)]
    plan = build_plan("EDF", ouvertes, [lue(**tempo), lue(power_kva=9, **tempo)])
    assert (plan.unchanged, plan.creations, plan.absent) == (2, [], [])


@pytest.mark.parametrize("champ", ["offer_url", "description", "hc_schedules"])
def test_l_empreinte_couvre_tout_ce_qui_sera_ecrit(champ):
    valeurs = {"offer_url": "https://b.example/x.pdf", "description": "Autre", "hc_schedules": {"lundi": "22-6"}}
    empreintes = {build_plan("EDF", [], [lue(**c)]).fingerprint for c in ({}, {champ: valeurs[champ]})}
    assert len(empreintes) == 2


class GrilleInconnueError(Exception):
    """Exception définie par un scraper : son message est rédigé pour l'admin."""


GrilleInconnueError.__module__ = "src.services.price_scrapers.edf_scraper"


@pytest.mark.parametrize(
    ("erreur", "attendu", "interdit"),
    [
        (GrilleInconnueError("Ligne inattendue : « 6 15,86 »"), "Ligne inattendue : « 6 15,86 »", "Error"),
        (
            Exception(
                "Échec complet du scraping EDF : Échec du téléchargement du PDF Tarif Bleu (HTTP 404)"
                " | Erreur lors du scraping de Zen Week-End : [Errno 8] nodename nor servname provided"
            ),
            "Échec du téléchargement du PDF Tarif Bleu (adresse introuvable, HTTP 404)"
            " | Erreur lors de la lecture de Zen Week-End : site injoignable ou document illisible",
            "Errno",
        ),
        (KeyError("secret_interne"), "erreur inattendue", "secret_interne"),
    ],
    ids=["grille_refusee", "echecs_par_document", "exception_imprevue"],
)
async def test_un_echec_de_lecture_garde_un_motif_lisible(monkeypatch, erreur, attendu, interdit):
    scraper = AlpiqScraper()

    async def echouer():
        raise erreur

    monkeypatch.setattr(scraper, "fetch_offers", echouer)
    assert await scraper.scrape() == []
    assert attendu in scraper.failure_reason and interdit not in scraper.failure_reason


async def test_lecture_vide_ou_incoherente_donne_son_motif(monkeypatch):
    for offres in ([], [lue(base_price=None)]):
        scraper = AlpiqScraper()

        async def lire(offres=offres):
            return offres

        monkeypatch.setattr(scraper, "fetch_offers", lire)
        assert await scraper.scrape() == [] and scraper.failure_reason


def test_motif_sans_identifiants_d_url():
    motif = admin_reason("Échec du téléchargement de https://moi:mdp@octopus.example/eco?jeton=abc (HTTP 503)")
    assert motif == "Échec du téléchargement de octopus.example/eco (HTTP 503)"
