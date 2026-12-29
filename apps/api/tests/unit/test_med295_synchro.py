"""Montée de version d'un compte dont la saisie ancienne diverge du contrat quotidien."""

import pytest

from src.services.sync import SyncService

from .med294_support import PLAGES, UTILISATEUR
from .med295_support import ENEDIS, H, P, contrat, donnees, export, page

pytest_plugins = ("tests.unit.med294_support",)


async def synchroniser(banc):
    async with banc.sessions() as db:
        resultat = await SyncService(db).sync_pdl_list(UTILISATEUR)
        assert [pdl["action"] for pdl in resultat] == ["updated"]


async def verifier(banc, affichage, exportation):
    vue = await page(banc)
    assert (vue[P], vue[H]["ranges"]) == affichage
    assert await export(banc) == exportation


@pytest.mark.parametrize("geste", ["garder", "suivre"])
async def test_montee_de_version_et_choix_durable(banc, geste):
    await contrat(banc)
    compte = (6, PLAGES)
    enedis = (9, {(1434, 534)})
    await verifier(banc, compte, enedis)
    await synchroniser(banc)
    await verifier(banc, compte, enedis)
    if geste == "garder":
        donnees(await banc.saisir({"keep": [P, H]}))
        affichage, exportation = compte, (6, {(1350, 390)})
    else:
        donnees(await banc.saisir({P: 9, H: ENEDIS}))
        affichage, exportation = (9, ENEDIS), enedis
    await verifier(banc, affichage, exportation)
    await synchroniser(banc)
    await verifier(banc, affichage, exportation)
