"""Droits de contribution selon le rôle du compte authentifié."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from src.models import EnergyOffer, Role, User
from src.models.seed import init_default_roles_and_permissions
from src.routers import energy_offers

from .med307_support import GRILLE, OFFRE, PROFILS, autorisation, banc, verifier_contribution  # noqa: F401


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


@pytest.mark.parametrize(("profil", "applique"), [("moderator", True), ("visitor", False)])
async def test_application_directe_jusqu_au_catalogue(banc, monkeypatch, profil, applique):
    """Le lot crée des propositions en attente ; bulk-approve, appelé ensuite par le site, les applique."""
    monkeypatch.setattr(energy_offers, "send_batch_approval_notification", AsyncMock())
    compte = await banc.compte("sans_role", nom=profil)
    async with banc.sessions() as db:
        await init_default_roles_and_permissions(db)
        role_id = await db.scalar(select(Role.id).where(Role.name == profil))
        (await db.get(User, compte.id)).role_id = role_id
        await db.commit()

    corps = {"contributions": [{**OFFRE, "contribution_type": "NEW_PROVIDER", "provider_name": "Fournisseur neuf",
                                "pricing_data": {"subscription_price": 15, "base_price": 0.2}}],
             "price_sheet_url": GRILLE, "auto_approve": applique}
    lot = await banc.client.post("/energy/contribute/batch", headers=autorisation(compte), json=corps)
    assert lot.status_code == 201, lot.text
    assert lot.json()["data"]["created"] == 1, lot.text

    reponse = await banc.client.post("/energy/contributions/bulk-approve", headers=autorisation(compte),
                                     json={"contribution_ids": lot.json()["data"]["contribution_ids"]})
    assert reponse.status_code == (200 if applique else 403), reponse.text
    if applique:
        assert reponse.json()["data"]["processed"] == 1, reponse.text
    ligne, = await banc.contributions()
    assert ligne["status"] == ("approved" if applique else "pending")
    async with banc.sessions() as db:
        assert (await db.scalars(select(EnergyOffer.name))).all() == ([OFFRE["offer_name"]] if applique else [])
