"""MED-268 : un jour partiellement en cache, redemandé à Enedis, n'est servi qu'une fois par `/detail/batch`.

Un jour du cache sous 90 % de ses points est relu ET redemandé : avant MED-268, ses points en cache
étaient ajoutés derrière les points frais, donc la réponse portait deux relevés au même horodatage
(valeur fraîche puis valeur périmée). Le jour du passage à l'heure d'hiver, où l'horodatage 02:xx est
légitimement vécu deux fois, le front ne peut plus distinguer « 02:00 d'été en double » de
« 02:00 d'été puis d'hiver » : la passerelle, qui connaît encore la source, doit trancher.

Règle : pour un jour redemandé, les points frais remplacent ceux du cache au même horodatage ; le cache
ne comble que les horodatages absents de la réponse fraîche.

Commande : `rtk proxy uv run python -m pytest tests/unit/test_med268_lot_cache_partiel.py`
"""

from collections import Counter
from datetime import date, timedelta
from typing import Any

import pytest

from src.adapters.enedis_format import build_measure
from src.routers import enedis as router
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_enedis_fin_exclue import PRM, j, points_of, raw_call, today_paris

cache = harnais.cache
enedis = harnais.enedis
BATCHS = pytest.mark.parametrize(
    ("nature", "frais"), [("consumption", "300"), ("production", "200")], ids=["conso", "prod"]
)


def demi_heures(jour: str, heures: range, valeur: str) -> list[dict[str, Any]]:
    return [{"v": valeur, "d": f"{jour} {h:02d}:{m:02d}:00", "p": "PT30M"} for h in heures for m in (0, 30)]


def semer_partiel(cache, nature: str, jour: str, readings: list[dict[str, Any]]) -> None:
    cache.store[f"{nature}:detail:daily:{PRM}:{jour}"] = {
        "readings": readings, "expected_count": 48, "interval_length": "PT30M", "count": len(readings),
    }


def du_jour(data: dict[str, Any], jour: str) -> list[dict[str, Any]]:
    return [p for p in points_of(data) if p["d"].startswith(jour)]


@BATCHS
async def test_jour_partiel_en_cache_servi_une_fois_avec_les_valeurs_fraiches(enedis, cache, nature, frais):
    """Jour ordinaire : 30 points périmés en cache + 48 frais = 48 points, tous frais.

    J-2 : seul âge où les deux routes redemandent un jour partiel (la production garde tel quel un jour
    partiel plus ancien, `curve_day_complete`)."""
    semer_partiel(cache, nature, j(2), demi_heures(j(2), range(15), "100"))

    response = await raw_call(getattr(router, f"get_{nature}_detail_batch"), j(7), j(1), True)

    assert response.success, response.error
    points = du_jour(response.data, j(2))
    assert len(points) == 48, "le jour partiel ne doit pas être servi deux fois"
    assert {p["v"] for p in points} == {frais}, "la valeur périmée du cache ne doit pas suivre la fraîche"
    assert max(Counter(p["d"] for p in points).values()) == 1


def dernier_passage_heure_hiver() -> str:
    """Dernier dimanche d'octobre passé (J-2 au plus), dans la fenêtre d'historique de deux ans."""
    annee = today_paris().year
    while True:
        jour = date(annee, 10, 31)
        jour -= timedelta(days=(jour.weekday() + 1) % 7)
        if jour <= today_paris() - timedelta(days=2):
            return jour.isoformat()
        annee -= 1


def jour_heure_hiver(jour: str, valeur: str, avec_hiver: bool) -> list[dict[str, Any]]:
    """Courbe du passage à l'heure d'hiver : 02:00 et 02:30 deux fois (été puis hiver) si `avec_hiver`."""
    points = demi_heures(jour, range(3), valeur)
    if avec_hiver:
        points += demi_heures(jour, range(2, 3), valeur)
    return points + demi_heures(jour, range(3, 24), valeur)


@pytest.mark.parametrize(
    ("frais_complet", "attendu"), [(True, 50), (False, 48)], ids=["frais_50_points", "frais_sans_heure_hiver"]
)
async def test_passage_heure_hiver_jour_partiel_sans_double_comptage(enedis, cache, monkeypatch, frais_complet, attendu):
    """Cache partiel (02:00 d'été seule) + réponse fraîche : jamais la 02:00 d'été comptée deux fois.

    Consommation seule : elle redemande un jour partiel à tout âge, la production seulement à J-1 et J-2."""
    nature, frais = "consumption", "300"
    jour = dernier_passage_heure_hiver()
    semer_partiel(cache, nature, jour, demi_heures(jour, range(15), "100"))

    async def courbe(pdl: str, start: str, end: str, token: str) -> dict[str, Any]:
        enedis.calls.append((nature, start, end))
        points = jour_heure_hiver(jour, frais, frais_complet) if start <= jour < end else []
        return build_measure(pdl, start, end, points, grandeur_metier="CONS", grandeur_physique="PA", unite="W")

    monkeypatch.setattr(enedis, f"get_{nature}_detail", courbe)
    fin = (date.fromisoformat(jour) + timedelta(days=1)).isoformat()

    response = await raw_call(getattr(router, f"get_{nature}_detail_batch"), jour, fin, True)

    assert response.success, response.error
    points = du_jour(response.data, jour)
    assert len(points) == attendu
    assert Counter(p["d"] for p in points)[f"{jour} 02:00:00"] == 1 + (attendu - 48) // 2
    assert {p["v"] for p in points} == {frais}
