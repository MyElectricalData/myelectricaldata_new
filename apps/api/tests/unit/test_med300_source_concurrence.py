# ruff: noqa: F811
"""Deux écritures concurrentes d'une grille ne mêlent pas le prix de l'une à la source de l'autre (PostgreSQL)."""

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models import EnergyOffer

from .med312_support import FICHE, JANVIER, ouvrir_banc, taches
from .postgres_reel import postgres_url  # noqa: F401
from .test_med300_source_api import SOURCE, VIDE, ajouter
from .test_med300_source_contributions import envoyer, proposition

PRIX = {"subscription_price": 15, "base_price": 0.22}


@pytest.fixture
async def pg(postgres_url, monkeypatch):
    async with ouvrir_banc(postgres_url, monkeypatch) as banc:
        banc.client.headers["Authorization"] = f"Bearer {banc.admin.client_secret}"
        yield banc


@pytest.mark.parametrize("voie", ["edition", "mise-a-jour", "meme-jour"])
async def test_la_seconde_ecriture_repart_de_la_grille_ecrite_par_la_premiere(pg, voie):
    await ajouter(pg, source=VIDE)
    if voie == "edition":
        methode, chemin, corps, attendu = "PUT", "/energy/offers/a", {"base_price": 0.22}, VIDE
    else:
        champs = dict(contribution_type="UPDATE_OFFER", existing_offer_id="a") if voie == "mise-a-jour" else {}
        identifiant = await envoyer(pg, proposition(pg, pricing_data=PRIX, valid_from=JANVIER.date().isoformat(), **champs))
        methode, chemin, corps = "POST", f"/energy/contributions/{identifiant}/approve", None
        attendu = (FICHE, None, None)

    async with taches() as lancer, pg.sessions() as premiere:
        offre = await premiere.scalar(select(EnergyOffer).where(EnergyOffer.id == "a").with_for_update())
        offre.base_price = Decimal("0.21")
        offre.source_url, offre.source_read_on, offre.source_sha256 = SOURCE
        await premiere.flush()

        seconde = lancer(pg.client.request(methode, chemin, json=corps))
        await pg.attendre_verrou(seconde)
        await premiere.commit()
        async with asyncio.timeout(10):
            reponse = await seconde

    assert reponse.json()["success"], reponse.text
    async with pg.sessions() as db:
        offre = await db.get(EnergyOffer, "a")
        assert offre.base_price == Decimal("0.22")
        assert (offre.source_url, offre.source_read_on, offre.source_sha256) == attendu
