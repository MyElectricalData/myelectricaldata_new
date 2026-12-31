"""Unités, calendrier et stabilité des mesures de démonstration (MED-323)."""

import json
import os
import random
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.adapters.demo_adapter import DemoAdapter

PRINCIPALE, SOLAIRE, SECONDAIRE = "04004253849200", "04004253849201", "04004253849202"
PUISSANCES = {PRINCIPALE: 6, SOLAIRE: 9, SECONDAIRE: 3}
CONSO_JOUR, CONSO_COURBE = "get_consumption_daily", "get_consumption_detail"
PROD_JOUR, PROD_COURBE = "get_production_daily", "get_production_detail"
METHODES = (CONSO_JOUR, CONSO_COURBE, PROD_JOUR, PROD_COURBE, "get_max_power")
PROFILS = [(pdl, CONSO_JOUR, CONSO_COURBE) for pdl in PUISSANCES] + [(SOLAIRE, PROD_JOUR, PROD_COURBE)]
HIVER, ETE, MARS, OCTOBRE = "2026-01-15", "2026-07-15", "2026-03-29", "2026-10-25"
ANNEE = ("2026-01-01", "2027-01-01")
JOURS = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(365)]


def decalage(jour, jours):
    return (date.fromisoformat(jour) + timedelta(days=jours)).isoformat()


def ancien_cache(pdl):
    releves = {"data": [{"date": decalage(ETE, i), "value": "20.000"} for i in range(-1, 2)]}
    return lambda key, *args, **kwargs: releves if key == f"demo:consumption:daily:{pdl}" else None


def creer_demo():
    adapter = DemoAdapter()
    adapter.cache_service = AsyncMock()
    adapter.cache_service.get.return_value = None
    return adapter


@pytest.fixture
def demo():
    etat = random.getstate()
    yield creer_demo()
    random.setstate(etat)


async def grandeur(demo, methode, pdl, debut, fin):
    data = await getattr(demo, methode)(pdl, debut, fin, "secret")
    return data["grandeur"][0]


def entiers(points):
    assert points
    for point in points:
        assert isinstance(point["v"], str) and point["v"].isdigit(), point
    return [int(point["v"]) for point in points]


@pytest.mark.parametrize(
    "methode,pdl,minimum,maximum",
    [(CONSO_JOUR, PRINCIPALE, 6_000_000, 8_000_000), (PROD_JOUR, SOLAIRE, 2_500_000, 5_000_000)],
)
async def test_energie_quotidienne_en_wh(demo, methode, pdl, minimum, maximum):
    mesure = await grandeur(demo, methode, pdl, *ANNEE)
    assert mesure["unite"] == "Wh"
    assert sorted(p["d"][:10] for p in mesure["points"]) == JOURS
    assert minimum <= sum(entiers(mesure["points"])) <= maximum


@pytest.mark.parametrize("methode", [CONSO_COURBE, PROD_COURBE])
async def test_courbe_en_w_par_demi_heure(demo, methode):
    mesure = await grandeur(demo, methode, SOLAIRE, ETE, decalage(ETE, 1))
    assert mesure["unite"] == "W"
    entiers(mesure["points"])
    assert all(point["p"] == "PT30M" for point in mesure["points"])


@pytest.mark.parametrize("jour", [HIVER, ETE, MARS, OCTOBRE])
@pytest.mark.parametrize("pdl,quotidien,courbe", PROFILS)
async def test_coherence_entre_courbe_et_quotidien(demo, pdl, quotidien, courbe, jour):
    fin = decalage(jour, 1)
    energie = await grandeur(demo, quotidien, pdl, jour, fin)
    puissance = await grandeur(demo, courbe, pdl, jour, fin)
    assert [p["d"][:10] for p in energie["points"]] == [jour]
    watts = entiers(puissance["points"])
    assert sum(watts) * 0.5 == pytest.approx(entiers(energie["points"])[0], abs=0.25 * len(watts))


def horodatages(jour):
    """En heure de Paris, l'heure de 2 h disparaît en mars et se répète en octobre."""
    heures = list(range(24))
    if jour == MARS:
        heures.remove(2)
    elif jour == OCTOBRE:
        heures.insert(2, 2)
    return [f"{jour} {h:02d}:{m:02d}:00" for h in heures for m in (0, 30)]


@pytest.mark.parametrize("methode", [CONSO_COURBE, PROD_COURBE])
@pytest.mark.parametrize("jour,duree", [(HIVER, 1), (ETE, 1), (MARS, 1), (OCTOBRE, 1), (MARS, 3), (OCTOBRE, 3)])
async def test_debuts_des_creneaux_en_heure_de_paris(demo, methode, jour, duree):
    debut = decalage(jour, -(duree // 2))
    mesure = await grandeur(demo, methode, SOLAIRE, debut, decalage(debut, duree))
    attendus = [d for i in range(duree) for d in horodatages(decalage(debut, i))]
    assert [p["d"] for p in mesure["points"]] == attendus


async def valeurs_par_methode():
    demo = creer_demo()
    demo.cache_service.get.side_effect = ancien_cache(SOLAIRE)
    valeurs = {}
    for methode in METHODES:
        mesure = await grandeur(demo, methode, SOLAIRE, decalage(ETE, -1), decalage(ETE, 2))
        valeurs[methode] = [p["v"] for p in mesure["points"]]
    return valeurs


@pytest.fixture(scope="module")
def tirages():
    """Réserver stdout au JSON, y compris si des journaux apparaissent dès les imports."""
    script = """
import asyncio, contextlib, json, sys
with contextlib.redirect_stdout(sys.stderr):
    from tests.unit.test_med323_demo_unites import valeurs_par_methode
    valeurs = asyncio.run(valeurs_par_methode())
print(json.dumps(valeurs))
"""
    commande = [sys.executable, "-c", script]
    api = Path(__file__).resolve().parents[2]
    resultats = []
    for graine in ("1", "2"):
        env = dict(os.environ, PYTHONHASHSEED=graine)
        resultats.append(json.loads(subprocess.check_output(commande, cwd=api, env=env, text=True)))
    return resultats


@pytest.mark.parametrize("methode", METHODES)
def test_stabilite_entre_processus(tirages, methode):
    premier, second = tirages
    assert premier[methode]
    assert premier[methode] == second[methode]


@pytest.mark.parametrize("methode", METHODES)
async def test_independance_de_la_plage(demo, methode):
    jour = await grandeur(demo, methode, SOLAIRE, ETE, decalage(ETE, 1))
    plage = await grandeur(demo, methode, SOLAIRE, decalage(ETE, -1), decalage(ETE, 2))
    assert jour["points"]
    assert [p["v"] for p in jour["points"]] == [p["v"] for p in plage["points"] if p["d"][:10] == ETE]


@pytest.mark.parametrize("methode", METHODES)
async def test_generateur_global_inchange(demo, methode):
    demo.cache_service.get.side_effect = ancien_cache(SOLAIRE)
    avant = random.getstate()
    await grandeur(demo, methode, SOLAIRE, ETE, decalage(ETE, 1))
    assert random.getstate() == avant


async def test_consommations_distinctes_par_pdl(demo):
    principale = await grandeur(demo, CONSO_JOUR, PRINCIPALE, *ANNEE)
    secondaire = await grandeur(demo, CONSO_JOUR, SECONDAIRE, *ANNEE)
    assert [p["v"] for p in principale["points"]] != [p["v"] for p in secondaire["points"]]


@pytest.mark.parametrize("pdl,kva", PUISSANCES.items())
async def test_puissance_maximale_sans_cache(demo, pdl, kva):
    mesure = await grandeur(demo, "get_max_power", pdl, *ANNEE)
    points = mesure["points"]
    assert sorted(p["d"][:10] for p in points) == JOURS
    assert mesure["unite"] == "VA"
    maxima = entiers(points)
    courbe = await grandeur(demo, CONSO_COURBE, pdl, *ANNEE)
    puissances = defaultdict(list)
    for point, watts in zip(courbe["points"], entiers(courbe["points"])):
        puissances[point["d"][:10]].append(watts)
    for point, va in zip(points, maxima):
        jour = point["d"][:10]
        assert puissances[jour], jour
        assert max(puissances[jour]) <= va <= kva * 1000, jour


@pytest.mark.parametrize("pdl", PUISSANCES)
async def test_puissance_maximale_ignore_ancien_cache_kwh(demo, pdl):
    plage = (pdl, decalage(ETE, -1), decalage(ETE, 2), "secret")
    sans_cache = await demo.get_max_power(*plage)
    demo.cache_service.get.side_effect = ancien_cache(pdl)
    assert await demo.get_max_power(*plage) == sans_cache


@pytest.mark.parametrize("methode,unite", [(PROD_JOUR, "Wh"), (PROD_COURBE, "W")])
async def test_pdl_sans_production(demo, methode, unite):
    mesure = await grandeur(demo, methode, PRINCIPALE, ETE, decalage(ETE, 1))
    assert mesure["points"] == []
    assert mesure["unite"] == unite


@pytest.mark.parametrize("methode", [CONSO_JOUR, PROD_JOUR, "get_max_power"])
async def test_quotidien_sans_pas_par_point(demo, methode):
    """Enedis ne donne le pas qu'au niveau de la mesure ; un pas illisible sur un point l'emporterait sur lui."""
    data = await getattr(demo, methode)(SOLAIRE, ETE, decalage(ETE, 3), "secret")
    assert data["pas"] == "P1D"
    assert [set(point) for point in data["grandeur"][0]["points"]] == [{"v", "d"}] * 3


@pytest.mark.parametrize("pdl", PUISSANCES)
async def test_puissance_maximale_datee_dans_un_creneau_de_pointe(demo, pdl):
    maxima = await grandeur(demo, "get_max_power", pdl, *ANNEE)
    courbe = await grandeur(demo, CONSO_COURBE, pdl, *ANNEE)
    watts = {point["d"]: int(point["v"]) for point in courbe["points"]}
    pointes = defaultdict(int)
    for horodatage, valeur in watts.items():
        pointes[horodatage[:10]] = max(pointes[horodatage[:10]], valeur)
    instants = [datetime.strptime(point["d"], "%Y-%m-%d %H:%M:%S") for point in maxima["points"]]
    assert [instant.date().isoformat() for instant in instants] == JOURS
    for instant in instants:
        creneau = instant.replace(minute=instant.minute // 30 * 30, second=0)
        assert watts[str(creneau)] == pointes[str(instant.date())], instant
    assert len({instant.time() for instant in instants}) > 100


@pytest.mark.parametrize("pdl,kva", PUISSANCES.items())
async def test_contrat_sans_cache_au_meme_plafond_que_la_puissance_maximale(demo, pdl, kva):
    contrat = await demo.get_contract(pdl, "secret")
    assert contrat["situation_contrat"][0]["subscribed_power"] == {"value": str(kva), "unit": "kVA"}


async def test_contrat_en_cache_prioritaire(demo):
    demo.cache_service.get.return_value = {"subscribed_power": 12}
    contrat = await demo.get_contract(SOLAIRE, "secret")
    assert contrat["situation_contrat"][0]["subscribed_power"]["value"] == "12"
