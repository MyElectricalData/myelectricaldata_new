# ruff: noqa: F811
# Les fixtures importées sont injectées par pytest sous leur nom.
"""MED-282 : remplacement transactionnel et concurrence entre deux processus sur PostgreSQL."""

import asyncio

import pytest
from sqlalchemy import update

from src.models import EnergyOffer
from src.routers import admin
from tests.unit.med282_support import DECEMBRE, lue, ouvertes, ouvrir_banc, refus, totaux, verifier_remplacement
from tests.unit.postgres_reel import postgres_url as postgres_url


class RendezVous:
    """Laisse entrer les deux requêtes ensemble, comme avec deux mutex de processus distincts."""

    def __init__(self):
        self.barriere = asyncio.Barrier(2)

    def locked(self):
        return False

    async def __aenter__(self):
        await self.barriere.wait()

    async def __aexit__(self, *exc):
        pass


async def test_remplacement_sur_postgres(monkeypatch, postgres_url):
    async with ouvrir_banc(monkeypatch, "Engie", postgres_url) as banc:
        ancienne = await banc.offre()
        banc.simuler([lue(base_price=0.25)])
        _, rep = await asyncio.wait_for(banc.synchroniser(), timeout=10)
        verifier_remplacement(await banc.photo(), ancienne, DECEMBRE, 0.25)
        totaux(rep, creees=1, closes=1)


async def test_deux_applications_simultanees_une_seule_validee(monkeypatch, postgres_url):
    async with ouvrir_banc(monkeypatch, "EDF", postgres_url) as banc:
        ancienne = await banc.offre()
        banc.simuler([lue(base_price=0.25)])
        plan = await banc.apercu()
        corps = {"fingerprint": plan.get("fingerprint"), "create": [], "close": []}
        monkeypatch.setattr(admin, "_scraper_lock", RendezVous())
        try:
            reponses = await asyncio.wait_for(asyncio.gather(banc.appliquer(corps), banc.appliquer(corps)), timeout=10)
        except TimeoutError:
            pytest.fail("Les deux transactions concurrentes doivent se terminer en moins de dix secondes")
        photo = {i: o for i, o in (await banc.photo()).items() if o["provider_id"] == banc.fournisseur.id}
        assert len(ouvertes(photo)) == 1 and len(photo) == 2, "Un seul remplacement doit être persisté"
        succes = [r for r in reponses if r.get("success") is True]
        assert len(succes) == 1, reponses
        echecs = [r for r in reponses if r.get("success") is False]
        assert len(echecs) == 1, reponses
        refus(echecs[0], "PREVIEW_STALE")
        verifier_remplacement(photo, ancienne, DECEMBRE, 0.25)
        totaux(succes[0], creees=1, closes=1)


async def test_edition_manuelle_concurrente_jamais_ecrasee(monkeypatch, postgres_url):
    """Une édition en cours fait attendre la synchro, qui refuse ensuite l'aperçu devenu périmé."""
    async with ouvrir_banc(monkeypatch, "Mint Énergie", postgres_url) as banc:
        offre = await banc.offre(valid_from=DECEMBRE)
        banc.simuler([lue(base_price=0.25)])
        plan = await banc.apercu()
        async with banc.sessions() as edition:
            await edition.execute(update(EnergyOffer).where(EnergyOffer.id == offre).values(base_price=0.31))
            synchro = asyncio.create_task(
                banc.appliquer({"fingerprint": plan["fingerprint"], "create": [], "close": []})
            )
            await asyncio.wait({synchro}, timeout=1)
            assert not synchro.done(), "La synchro doit attendre la fin de l'édition"
            await edition.commit()
        refus(await asyncio.wait_for(synchro, timeout=10), "PREVIEW_STALE")
        assert float((await banc.photo())[offre]["base_price"]) == 0.31
