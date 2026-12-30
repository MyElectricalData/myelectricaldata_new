"""Une fiche facultative absente ou nulle est enregistrée comme chaîne vide."""

import pytest

from .med307_support import banc, verifier_contribution  # noqa: F401


@pytest.mark.parametrize("profil", ["is_admin", "moderator", "visitor", "sans_role"])
@pytest.mark.parametrize("operation", ["creer", "modifier"])
@pytest.mark.parametrize("fiche", [{}, {"price_sheet_url": None}], ids=["absente", "nulle"])
async def test_fiche_facultative(banc, profil, operation, fiche):
    """Seuls les comptes privilégiés peuvent omettre la fiche."""
    await verifier_contribution(banc, profil, operation, fiche)
