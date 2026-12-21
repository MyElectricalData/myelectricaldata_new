"""MED-271 : invariant de somme des P(rouge) quand le tunnel de décembre est fixé (min = max = 6).

Voir MED-270 pour les règles du tunnel mensuel et les jours candidats.
"""

from datetime import date

import pytest

from src.services import tempo_forecast


@pytest.fixture
def service(monkeypatch):
    instance = tempo_forecast.tempo_forecast_service

    async def vide(*args, **kwargs):
        return []

    for nom in ("fetch_consumption_forecast", "fetch_weekly_forecast", "fetch_generation_forecast"):
        monkeypatch.setattr(instance, nom, vide)
    return instance


def simuler_consommation_jours(service, monkeypatch, jours, valeur, source="D-2"):
    """Fournit dans un seul bloc douze heures de consommation par journée Tempo."""
    async def consommation(*args, **kwargs):
        heures = [
            {"start_date": f"{jour}T{heure:02d}:00:00+01:00", "value": valeur}
            for jour in jours
            for heure in range(6, 18)
        ]
        return [{"type": source, "values": heures}]

    monkeypatch.setattr(service, "fetch_consumption_forecast", consommation)


async def prevoir(service, reference, rouges, jours, publies=None):
    previsions = await service.get_forecasts(
        jours, blue_used=0, white_used=0, red_used=rouges, reference_date=reference, published_colors=publies,
    )
    return {p.date: p for p in previsions}


def verifier_force(prevision):
    assert prevision.factors["red_tunnel_state"] == "forced"
    assert (prevision.probability_blue, prevision.probability_white, prevision.probability_red) == (0.0, 0.0, 100.0)
    assert prevision.most_likely == "RED"
    assert prevision.confidence == "high"


def verifier_somme_pour_un_rouge(previsions, candidats):
    probabilites = {jour: previsions[jour].probability_red for jour in candidats}
    somme = sum(probabilites.values())
    assert somme == pytest.approx(100.0, abs=1.0), f"Somme de {somme:.1f} %, détail par jour (%) : {probabilites}"


@pytest.mark.parametrize("consommation", [None, 50000, 58000, 65000], ids=["sans_conso", "50GW", "58GW", "65GW"])
async def test_somme_des_rouges_egale_les_rouges_requis(service, monkeypatch, consommation):
    """Les trois derniers candidats de décembre se partagent exactement un rouge."""
    candidats = ["2026-12-28", "2026-12-29", "2026-12-30"]
    if consommation is not None:
        simuler_consommation_jours(service, monkeypatch, candidats, consommation)
    previsions = await prevoir(service, date(2026, 12, 27), 5, 3)
    for jour in candidats:
        assert previsions[jour].factors["red_tunnel_state"] in {"open", "forced"}
    assert previsions["2026-12-28"].factors["red_required_month"] == 1
    verifier_somme_pour_un_rouge(previsions, candidats)


@pytest.mark.parametrize("consommation", [None, 50000, 65000], ids=["sans_conso", "50GW", "65GW"])
async def test_somme_apres_un_bleu_publie(service, monkeypatch, consommation):
    """Le bleu publié le 28 laisse un rouge à répartir sur les 29 et 30."""
    candidats = ["2026-12-29", "2026-12-30"]
    if consommation is not None:
        simuler_consommation_jours(service, monkeypatch, candidats, consommation)
    previsions = await prevoir(service, date(2026, 12, 27), 5, 3, {"2026-12-28": "BLUE"})
    facteurs = previsions["2026-12-29"].factors
    assert facteurs["red_candidates_month"] == 2
    assert facteurs["red_required_month"] == 1
    verifier_somme_pour_un_rouge(previsions, candidats)


async def test_dernier_candidat_force_apres_un_blanc_publie(service):
    """Le blanc publié le 29 impose le sixième rouge le 30."""
    previsions = await prevoir(service, date(2026, 12, 28), 5, 2, {"2026-12-29": "WHITE"})
    verifier_force(previsions["2026-12-30"])


@pytest.mark.xfail(
    strict=False,
    reason="Hors invariant strict, les candidats hors horizon ne justifient pas les 0,1 % observés le 21/12 à 62 GW. "
           "La valeur exacte dépend de la branche A ou B de MED-271.",
)
async def test_rouge_du_23_non_nul_quand_la_suite_est_hors_horizon(service, monkeypatch):
    """Seul le 23 est visible parmi les quatre candidats au rouge restant.

    Conditions relevées en production le 21/12 : prévision D-2 du 23 à 62 420 MW en moyenne,
    P(rouge) = 0,1 %. Hors invariant strict, la masse à placer après J+6 ne justifie pas une
    probabilité quasi nulle le 23. La branche A ou B de MED-271 déterminera la valeur exacte,
    seule la borne basse est vérifiée ici.
    """
    simuler_consommation_jours(service, monkeypatch, ["2026-12-23"], 62420)
    previsions = await prevoir(service, date(2026, 12, 21), 4, 6, {"2026-12-22": "RED"})
    assert previsions["2026-12-23"].factors["consumption_mw"] == 62420
    assert previsions["2026-12-23"].probability_red >= 1.0
