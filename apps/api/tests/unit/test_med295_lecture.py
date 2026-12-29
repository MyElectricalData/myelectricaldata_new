"""Valeurs présentées au client et origine de chaque champ du contrat."""

from datetime import date

import pytest

from .med294_support import HC, PLAGES
from .med295_support import (
    DATE,
    ENEDIS,
    H,
    MIN_COMPTE,
    MIN_ENEDIS,
    P,
    compte,
    contrat,
    donnees,
    export,
    marque,
    page,
)

pytest_plugins = ("tests.unit.med294_support",)


def source(nom, enedis=None, *, depuis=None, differe=False, reforme=False):
    return {"source": nom, "since": depuis, "enedis": enedis, "enedis_changed": reforme, "differs": differe}


@pytest.mark.parametrize("route", ["liste", "detail", "saisie"])
async def test_sources_independantes_et_marques_privees_sur_les_trois_routes(banc, route):
    plages = [*PLAGES, "12:00-14:00"]
    # Ordre inverse dans la marque valide des plages, puissance du compte modifiée depuis sa marque.
    marques = {H: marque([[720, 840], *MIN_COMPTE], MIN_ENEDIS), P: marque(3, 12)}
    await compte(banc, heures={**HC, "ranges": plages, "manual": marques})
    await contrat(banc)
    vue = donnees(await banc.saisir({P: 6})) if route == "saisie" else await page(banc, liste=route == "liste")
    assert vue[P] == 6
    assert vue[H] == {**HC, "ranges": plages}
    assert vue.get("contract_sources") == {
        P: source("enedis", 9, differe=True),
        H: source("manual", ENEDIS, depuis=DATE, differe=True),
    }


@pytest.mark.parametrize(
    "puissance,heures,reference,attendu",
    [
        (None, None, 9, source("enedis", 9, differe=True)),
        (None, None, None, None),
        (6, {"manual": {P: marque(6)}}, 9, source("manual", 9, depuis=DATE, differe=True)),
        (6, {"manual": {P: marque(6, 9)}}, 6, source("manual", 6, depuis=DATE)),
        (6, None, None, source("account")),
        (6, None, 6, source("enedis", 6)),
    ],
    ids=["pdl-vide", "inconnue-partout", "reference-initiale-inconnue", "enedis-rejoint-la-saisie", "enedis-inconnu", "egalite"],
)
async def test_champs_absents_et_reference_de_puissance(banc, puissance, heures, reference, attendu):
    await compte(banc, puissance, heures)
    await contrat(banc, reference)
    vue = await page(banc)
    assert vue[H] is None
    # Plages connues d'Enedis seul : les exports les suivent, la carte doit le dire
    assert vue.get("contract_sources") == {P: attendu, H: source("enedis", ENEDIS, differe=True)}


async def test_reforme_apres_saisie_conserve_les_valeurs_et_signale_le_changement(banc):
    await contrat(banc)
    plages = ["20:00-08:00"]
    donnees(await banc.saisir({P: 12, H: plages}))
    await contrat(banc, 15, ["01:00-07:00"])
    vue = await page(banc)
    assert (vue[P], vue[H]["ranges"]) == (12, plages)
    assert await export(banc) == (12, {(1200, 480)})
    jour = date.today().isoformat()
    assert vue.get("contract_sources") == {
        P: source("manual", 15, depuis=jour, differe=True, reforme=True),
        H: source("manual", ["01:00-07:00"], depuis=jour, differe=True, reforme=True),
    }


@pytest.mark.parametrize("origine", ["account", "enedis"])
async def test_plage_du_compte_avec_marque_perimee(banc, origine):
    await compte(banc, heures={**HC, "manual": {H: marque([[1200, 480]], MIN_ENEDIS)}})
    reference = ENEDIS if origine == "enedis" else None
    await contrat(banc, plages=reference)
    vue = await page(banc)
    assert vue[H] == HC
    assert vue.get("contract_sources", {}).get(H) == source(origine, reference, differe=bool(reference))
