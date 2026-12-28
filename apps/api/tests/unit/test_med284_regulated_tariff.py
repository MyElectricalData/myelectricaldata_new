"""Identification et validité des grilles réglementées d'EDF."""

from datetime import UTC, date, datetime, timedelta

import pytest

from src.models.energy_provider import EnergyProvider
from src.services.regulated_tariff import grid_for_day, is_regulated_offer, load_regulated_grids
from tests.unit.test_med284_ha_cout_par_grille import ANCIENS, BASCULE, FIN, catalogue, grille, session_sqlite


@pytest.mark.parametrize(
    ("fournisseur", "nom", "famille", "attendu"),
    [
        ("EDF", "Tarif Bleu", "BASE", True),
        ("EDF", "Tarif Bleu", "HC_HP", True),
        ("EDF", "Tarif Bleu", "TEMPO", True),
        ("EDF", "Autre nom", "TEMPO", True),
        ("Concurrent", "Tarif Bleu", "BASE", False),
        ("Concurrent", "Tempo", "TEMPO", False),
        (None, "Tarif Bleu", "BASE", False),
        ("EDF", "Zen Fixe", "HC_HP", False),
        ("EDF", "Tarif Bleu", "EJP", False),
    ],
)
def test_identification(fournisseur, nom, famille, attendu):
    offre = grille("choisie", famille, name=nom, tarifs={})
    assert is_regulated_offer(offre, fournisseur) is attendu


@pytest.mark.parametrize(
    ("jour", "debut_utc"),
    [
        (date(2026, 8, 1), BASCULE),
        (date(2026, 2, 1), datetime(2026, 1, 31, 23, tzinfo=UTC)),
        (date(2026, 3, 29), datetime(2026, 3, 28, 23, tzinfo=UTC)),
        (date(2026, 10, 25), datetime(2026, 10, 24, 22, tzinfo=UTC)),
    ],
)
def test_derniere_seconde_et_minuit_de_paris(jour, debut_utc):
    ancienne = grille("ancienne", valid_to=debut_utc - timedelta(seconds=1))
    nouvelle = grille("nouvelle", valid_from=debut_utc)
    assert grid_for_day([nouvelle, ancienne], jour - timedelta(days=1)) is ancienne
    assert grid_for_day([ancienne, nouvelle], jour) is nouvelle


@pytest.mark.parametrize(("jour", "heure_utc"), [(date(2026, 3, 29), 10), (date(2026, 10, 25), 11)])
def test_instant_de_reference_a_midi(jour, heure_utc):
    midi = datetime(jour.year, jour.month, jour.day, heure_utc, tzinfo=UTC)
    # Une fenêtre étroite distingue midi à Paris de midi UTC et de minuit.
    offre = grille("midi", valid_from=midi, valid_to=midi + timedelta(seconds=1))
    assert grid_for_day([offre], jour) is offre


def test_chevauchement_et_trou():
    ancienne = grille("ancienne", valid_to=FIN)
    suivante = grille("suivante", valid_from=FIN - timedelta(days=60), valid_to=FIN)
    recente = grille("recente", valid_from=FIN - timedelta(days=30), valid_to=FIN)
    for offres in ([ancienne, suivante, recente], [recente, ancienne, suivante]):
        assert grid_for_day(offres, date(2026, 7, 31)) is recente
        assert grid_for_day(offres, date(2026, 8, 1)) is None


@pytest.mark.parametrize("famille", ["BASE", "HC_HP", "TEMPO"])
async def test_chargement_de_la_chaine_utilisable(famille):
    ancienne, courante = catalogue(famille)
    offres = [
        ancienne,
        courante,
        grille("puissance", famille, power_kva=9),
        grille("concurrent", famille, provider_id="autre"),
        grille("type", "BASE" if famille != "BASE" else "HC_HP"),
        grille("inactive", famille, is_active=False),
        grille("vide", famille, valid_from=FIN, valid_to=FIN),
        grille("inversee", famille, valid_from=BASCULE, valid_to=FIN),
    ]
    if famille != "TEMPO":
        offres.append(grille("marche", famille, name="Zen Fixe"))
    for tag in ANCIENS[famille]:
        for anomalie in (None, 0):
            tarifs = ANCIENS[famille] | {tag: anomalie}
            offres.append(grille(f"{tag}-{anomalie}", famille, tarifs=tarifs))
    async with session_sqlite() as db:
        db.add_all([EnergyProvider(id="edf-local", name="EDF"), EnergyProvider(id="autre", name="Concurrent"), *offres])
        await db.commit()
        chargees = await load_regulated_grids(db, courante)
        assert sorted(offre.id for offre in chargees) == ["close", "courante"]


@pytest.mark.parametrize(("provider", "nom"), [("autre", "Tarif Bleu"), ("edf-local", "Zen Fixe")])
async def test_aucune_chaine_pour_une_offre_de_marche(provider, nom):
    choisie = grille("choisie", provider_id=provider, name=nom)
    async with session_sqlite() as db:
        db.add_all(
            [
                EnergyProvider(id="edf-local", name="EDF"),
                EnergyProvider(id="autre", name="Concurrent"),
                choisie,
                *catalogue("BASE"),
            ]
        )
        await db.commit()
        assert await load_regulated_grids(db, choisie) == []
