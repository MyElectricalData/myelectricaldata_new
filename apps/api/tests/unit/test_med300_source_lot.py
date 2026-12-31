# ruff: noqa: F811
"""Dans un lot, la source d'un prix est écrite ou annulée avec sa contribution (points de sauvegarde de MED-314)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models import EnergyOffer, OfferContribution

from .med312_support import FEVRIER, FICHE, JANVIER, ouvrir_banc
from .med314_support import NOMS, panne_python, preparer, succes
from .postgres_reel import postgres_url  # noqa: F401

ANCIENNE = ("https://example.test/avant.pdf", date(2025, 1, 1), "cd" * 32)
LUE = (FICHE, date(2025, 12, 12), "ab" * 32)


# Fixture synchrone : postgres_url lance sa propre boucle asyncio, et sauterait le test depuis une fixture asynchrone
@pytest.fixture(params=["sqlite", "postgresql"])
def url_base(request, tmp_path):
    if request.param == "sqlite":
        return f"sqlite+aiosqlite:///{tmp_path / 'lot.db'}"
    return request.getfixturevalue("postgres_url")


@pytest.fixture
async def banc(url_base, monkeypatch):
    async with ouvrir_banc(url_base, monkeypatch) as instance:
        yield instance


@pytest.mark.parametrize("geste", ["correction", "mise-a-jour", "remplacement"])
@pytest.mark.parametrize("ordre", ["abc", "bac", "acb"])
async def test_echec_au_milieu_annule_aussi_la_source(banc, monkeypatch, geste, ordre):
    await preparer(banc, monkeypatch)
    async with banc.sessions.begin() as db:
        for i in "abc":
            offre = EnergyOffer(id=i, provider_id=banc.fournisseur.id, name=NOMS[i], offer_type="BASE", power_kva=6,
                                subscription_price=5, valid_from=JANVIER if geste == "remplacement" else FEVRIER)
            offre.source_url, offre.source_read_on, offre.source_sha256 = ANCIENNE
            db.add(offre)
            contribution = await db.get(OfferContribution, i)
            contribution.offer_type = "BASE"
            contribution.source_read_on, contribution.source_sha256 = LUE[1:]
            contribution.power_variants = None
            contribution.pricing_data, contribution.power_kva = {"subscription_price": 16}, 6
            if geste == "mise-a-jour":
                contribution.contribution_type, contribution.existing_offer_id = "UPDATE_OFFER", i
    panne_python(monkeypatch)

    bilan = succes(await banc.appeler("bulk-approve", *ordre))
    assert (bilan["processed"], [e["contribution_id"] for e in bilan["errors"]]) == (2, ["b"])

    async with banc.sessions() as db:
        grilles = {}
        for o in await db.scalars(select(EnergyOffer)):
            grilles.setdefault(o.name, set()).add(
                (o.subscription_price, o.valid_to is None, (o.source_url, o.source_read_on, o.source_sha256)))
        statuts = {c.id: c.status for c in await db.scalars(select(OfferContribution))}
    intacte, corrigee = (Decimal(5), True, ANCIENNE), (Decimal(16), True, LUE)
    traitee = {(Decimal(5), False, ANCIENNE), corrigee} if geste == "remplacement" else {corrigee}
    assert grilles == {NOMS["a"]: traitee, NOMS["b"]: {intacte}, NOMS["c"]: traitee}
    assert statuts == {"a": "approved", "b": "pending", "c": "approved"}
