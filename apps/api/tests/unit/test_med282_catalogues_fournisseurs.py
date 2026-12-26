"""MED-282 : applique les deux scénarios à chaque catalogue de référence, sans téléchargement."""

import json
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import Numeric

from src.models import EnergyOffer
from src.services.price_scrapers.base import OfferData
from src.services.price_update_service import PriceUpdateService
from tests.unit.med282_support import DECEMBRE, FEVRIER, debut_paris, ouvertes, ouvrir_banc, totaux


PRIX = [c.name for c in EnergyOffer.__table__.columns if isinstance(c.type, Numeric)]


def cle(offre):
    return offre["name"], offre["offer_type"], offre["power_kva"]


CATALOGUES = json.loads((Path(__file__).parents[1] / "fixtures/grilles_2026/attendus.json").read_text("utf-8"))


def catalogue(nom):
    lecture = []
    for document in CATALOGUES["documents"]:
        if document["provider"] != nom:
            continue
        for offre, types in document["offers"].items():
            for type_offre, puissances in types.items():
                champs = CATALOGUES["fields"][type_offre]
                for puissance, valeurs in puissances.items():
                    prix = dict(zip(champs, map(float, valeurs), strict=True))
                    lecture.append(OfferData(name=offre, offer_type=type_offre, power_kva=int(puissance),
                                             valid_from=FEVRIER, **prix))
    return lecture


@pytest.mark.parametrize("nom", ["EDF", "TotalEnergies", "Mint Énergie", "Alterna", "ALPIQ"])
@pytest.mark.parametrize("hausse", [False, True], ids=["identique", "hausse"])
async def test_catalogue_du_fournisseur(monkeypatch, nom, hausse):
    lecture = catalogue(nom)
    assert lecture, f"Catalogue vide pour {nom}"
    async with ouvrir_banc(monkeypatch, nom) as banc:
        grilles = [o.to_dict() for o in lecture]
        anciennes = await banc.semer(*grilles)
        historiques = await banc.semer(
            *(
                o | {"valid_from": FEVRIER - timedelta(days=31), "valid_to": FEVRIER - timedelta(seconds=1)}
                for o in grilles
            )
        )
        inconnue = await banc.offre(name="Contrat local hors catalogue")
        pdl = await banc.pdl(anciennes[0])
        avant = await banc.photo()
        if hausse:
            for offre in lecture:
                offre.valid_from = DECEMBRE
                for champ in PRIX:
                    prix = getattr(offre, champ)
                    if prix is not None:
                        setattr(
                            offre, champ, float((Decimal(str(prix)) * Decimal("1.10")).quantize(Decimal("0.00001")))
                        )
        async def lire(scraper):
            scraper.unread = []
            return lecture

        monkeypatch.setattr(PriceUpdateService.SCRAPERS[nom], "scrape", lire)
        plan, rep = await banc.synchroniser()
        apres = await banc.photo()
        assert await banc.selection(pdl) == anciennes[0], "La sélection du PDL a changé"
        if not hausse:
            assert apres == avant, f"La lecture identique de {nom} a modifié energy_offers"
            assert plan.get("summary", {}).get("unchanged") == len(grilles)
            totaux(rep)
            return

        assert apres.get(inconnue) == avant[inconnue], f"{nom} a fermé l'offre locale sans confirmation"
        assert all(apres.get(i) == avant[i] for i in historiques), f"{nom} a modifié l'historique"
        actives = ouvertes(apres)
        assert Counter(map(cle, actives.values())) == Counter(map(cle, ouvertes(avant).values()))
        assert len(apres) == len(avant) + len(lecture)
        par_cle = {cle(o): o for o in actives.values()}
        debut = debut_paris(DECEMBRE)
        for ancienne, offre in zip(anciennes, lecture, strict=True):
            nouvelle = par_cle[cle(avant[ancienne])]
            assert nouvelle["id"] not in avant and nouvelle["valid_from"] == debut
            assert apres[ancienne]["is_active"] and apres[ancienne]["valid_to"] == debut - timedelta(seconds=1)
            assert all(apres[ancienne][k] == avant[ancienne][k] for k in PRIX)
            for champ in PRIX:
                prix = getattr(offre, champ)
                assert (nouvelle[champ] or 0) == Decimal(str(prix or 0)), (nom, cle(nouvelle), champ)
        totaux(rep, creees=len(lecture), closes=len(lecture))
