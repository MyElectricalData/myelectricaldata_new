"""Droits de contribution selon le rôle du compte authentifié."""

import pytest

from .med307_support import GRILLE, PROFILS, banc, verifier_contribution  # noqa: F401


@pytest.mark.parametrize("profil", PROFILS)
@pytest.mark.parametrize("operation", ["creer", "modifier"])
@pytest.mark.parametrize("lien", [GRILLE, ""], ids=["avec_lien", "lien_vide"])
async def test_contribution_individuelle(banc, profil, operation, lien):
    """Le lien est facultatif pour les comptes privilégiés."""
    await verifier_contribution(banc, profil, operation, {"price_sheet_url": lien})


@pytest.mark.parametrize("profil", PROFILS)
@pytest.mark.parametrize(("fiche", "automatique"), [
    pytest.param({"price_sheet_url": GRILLE}, False, id="avec_lien"),
    pytest.param({"price_sheet_url": GRILLE}, True, id="approbation_directe"),
    pytest.param({}, False, id="sans_lien"),
])
async def test_contribution_par_lot(banc, profil, fiche, automatique):
    """Le lot applique les droits au lien et à l'approbation directe."""
    await verifier_contribution(banc, profil, "lot", fiche, automatique=automatique)


@pytest.mark.parametrize("profil", PROFILS)
async def test_modification_interdite_a_autrui(banc, profil):
    """Seul le contributeur peut modifier sa proposition."""
    await verifier_contribution(banc, profil, "modifier", {"price_sheet_url": GRILLE}, autrui=True)
