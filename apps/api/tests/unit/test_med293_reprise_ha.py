"""Reprise du panneau Énergie au dernier point Base, y compris au milieu d'un jour."""

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any

import pytest

from src.services.exporters.home_assistant import HomeAssistantExporter

from .med293_support import DAYS, PARIS, PRM, Client, client_local as client_local, releves, tarif_horaire
from .med328_support import hors_jours
from .test_med285_zen_flex_types_de_jour_reprise import FakeRecorder

Resultat = dict[str, Any]
Import = Callable[[FakeRecorder, bool], Awaitable[Resultat]]


@pytest.fixture(params=["import_statistics", "import_statistics_with_progress"])
def importer(request: pytest.FixtureRequest, client: Client, monkeypatch: pytest.MonkeyPatch) -> Import:
    async def lancer(recorder: FakeRecorder, differentiel: bool) -> Resultat:
        ha = HomeAssistantExporter({"ha_url": "http://example.invalid", "ha_token": "jeton", "statistic_id_prefix": "med293"})
        monkeypatch.setattr(ha, "_ws_connect", recorder.connect)
        resultat = await getattr(ha, request.param)(client.db, [PRM], incremental=differentiel, sync_delay_ms=0)
        assert resultat["success"] and not resultat["errors"], resultat
        return resultat

    return lancer


class Recorder(FakeRecorder):
    """Compte aussi les points renvoyés à l’identique, invisibles dans la table finale."""

    def __init__(self) -> None:
        super().__init__()
        self.points_importes = 0

    def handle(self, msg: dict[str, Any]) -> Any:
        if msg["type"] == "recorder/import_statistics":
            self.points_importes += len(msg["stats"])
        return super().handle(msg)


@dataclass
class Bascule:
    recorder: Recorder
    offre: str
    coupure: int
    premier: Resultat
    reprise: Resultat


@pytest.fixture(
    params=[
        pytest.param(("TEMPO", 24), id="tempo-minuit"),
        pytest.param(("TEMPO", 12), id="tempo-midi"),
        pytest.param(("HC_HP", 24), id="hc-hp-minuit"),
        pytest.param(("HC_HP", 12), id="hc-hp-midi"),
        pytest.param(("saisie", 24), id="toujours-base"),
    ]
)
async def bascule(client: Client, importer: Import, request: pytest.FixtureRequest) -> Bascule:
    offre, coupure = request.param
    await client.synchroniser("BASE")
    await client.choisir("BASE")
    await releves(client.db, DAYS[0], range(coupure), quotidien=coupure == 24)
    recorder = Recorder()
    premier = await importer(recorder, False)
    await client.choisir(offre)
    if coupure < 24:
        await releves(client.db, DAYS[0], range(coupure, 24))
    for jour in DAYS[1:4]:
        await releves(client.db, jour)
    return Bascule(recorder, offre, coupure, premier, await importer(recorder, True))


def test_reprise_par_heure(bascule: Bascule) -> None:
    attendus: dict[str, dict[tuple[datetime, str], float]] = {"consumption": {}, "cost": {}}
    total = bascule.recorder.rows.get(f"med293:cost_{PRM}", {})
    cumul = 0.0
    assert len(total) == 96
    for jour in DAYS[:4]:
        for heure in range(24):
            instant = datetime.combine(jour, time(heure), PARIS)
            ancienne = jour == DAYS[0] and heure < bascule.coupure
            offre = "BASE" if ancienne or bascule.offre == "saisie" else bascule.offre
            tag, prix = tarif_horaire(jour, heure, offre, offre)
            kwh = 3 if heure == 6 else 2 if heure == 22 else 1
            attendus["consumption"][instant, tag] = kwh
            attendus["cost"][instant, tag] = kwh * prix
            cumul += kwh * prix
            assert instant in total
            assert total[instant] == pytest.approx({"state": kwh * prix, "sum": cumul})

    for categorie, attendu in attendus.items():
        prefixe = f"med293:{categorie}_{PRM}_"
        observe = {
            (instant, identifiant.removeprefix(prefixe)): ligne["state"]
            for identifiant, lignes in bascule.recorder.rows.items()
            if identifiant.startswith(prefixe)
            for instant, ligne in lignes.items()
        }
        assert observe.keys() == attendu.keys()
        assert observe == pytest.approx(attendu)


async def test_avertissement_et_second_differentiel(bascule: Bascule, importer: Import) -> None:
    precedent = deepcopy(bascule.recorder.rows)
    points = bascule.recorder.points_importes
    second = await importer(bascule.recorder, True)
    assert (second["consumption"], second["cost"]) == (0, 0)
    assert bascule.recorder.points_importes == points
    assert bascule.recorder.rows == precedent
    assert hors_jours(bascule.premier) == hors_jours(second) == []
    messages = hors_jours(bascule.reprise)
    if bascule.offre == "saisie":
        assert messages == []
    else:
        assert len(messages) == 1
        assert all(mot in messages[0].lower() for mot in (PRM, "énergie", "sélectionn"))
