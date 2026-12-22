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
    # Exactement 100,0 % : les dixièmes sont répartis au plus fort reste (revue Codex rv-ylyjkm5b,
    # 33,4 + 33,3 + 33,2 = 99,9 % à 80 GW avant)
    assert round(somme, 1) == 100.0, f"Somme de {somme:.1f} %, détail par jour (%) : {probabilites}"


@pytest.mark.parametrize(
    "consommation", [None, 50000, 58000, 65000, 80000], ids=["sans_conso", "50GW", "58GW", "65GW", "80GW"]
)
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


# --- Monotonie de P(rouge) en consommation (MED-271, étape 6) -----------------------------------
#
# Test de CARACTÉRISATION : il fige un comportement mesuré le 22/12 (rien n'est corrigé ici, aucune
# constante ne change). Le 23/12, vu du 21/12, P(rouge) croît strictement avec la consommation D-2 :
# 0,0 / 0,0 / 0,0 / 0,1 / 1,1 / 13,4 / 63,5 / 93,2 / 98,3 % de 50 à 82 GW par pas de 4 GW.
# Le « 14 % sans conso contre 0,9 % à 65 GW » compare l'a priori par les stocks (sans consommation)
# au modèle calibré (avec consommation) : ce n'est pas une rupture de monotonie, donc pas testé ici.

GRILLE_CONSOMMATION_MW = list(range(50_000, 82_001, 4_000))
TOLERANCE_MONOTONIE = 0.05  # points de pourcentage : bruit d'arrondi de P(rouge), arrondie à 0,1 près


def simuler_production_jours(service, monkeypatch, jours, solaire, eolien):
    """Fournit une production horaire constante (24 h civiles) pour chaque jour demandé."""
    async def production(*args, **kwargs):
        def serie(type_production, valeur):
            return {
                "production_type": type_production,
                "values": [
                    {"start_date": f"{jour}T{heure:02d}:00:00+01:00", "value": valeur}
                    for jour in jours
                    for heure in range(24)
                ],
            }

        return [serie("SOLAR", solaire), serie("WIND_ONSHORE", eolien)]

    monkeypatch.setattr(service, "fetch_generation_forecast", production)


def verifier_non_decroissante(courbe):
    """``courbe`` : liste (consommation en MW, P(rouge) en %) triée par consommation croissante."""
    for (mw_bas, rouge_bas), (mw_haut, rouge_haut) in zip(courbe, courbe[1:]):
        assert rouge_haut >= rouge_bas - TOLERANCE_MONOTONIE, (
            f"P(rouge) recule de {rouge_bas:.2f} % à {mw_bas} MW vers {rouge_haut:.2f} % à {mw_haut} MW, "
            f"courbe complète : {courbe}"
        )


@pytest.mark.parametrize("production", [None, (3000, 8000)], ids=["sans_production", "avec_production"])
async def test_p_rouge_du_23_croit_avec_la_consommation(service, monkeypatch, production):
    """Jour OPEN : le 23/12 vu du 21/12 (un rouge requis, quatre candidats), conso D-2 croissante."""
    courbe = []
    for consommation in GRILLE_CONSOMMATION_MW:
        simuler_consommation_jours(service, monkeypatch, ["2026-12-23"], consommation)
        if production is not None:
            simuler_production_jours(service, monkeypatch, ["2026-12-23"], *production)
        previsions = await prevoir(service, date(2026, 12, 21), 4, 6, {"2026-12-22": "RED"})
        prevision = previsions["2026-12-23"]
        assert prevision.factors["red_tunnel_state"] == "open"
        assert prevision.factors["consumption_mw"] == consommation
        courbe.append((consommation, prevision.probability_red))
    verifier_non_decroissante(courbe)
    # Garde-fou de sensibilité : la grille traverse bien la zone où le modèle réagit
    assert courbe[0][1] < 1.0 < 50.0 < courbe[-1][1], courbe


@pytest.mark.parametrize("production", [None, (3000, 8000)], ids=["sans_production", "avec_production"])
async def test_p_rouge_du_28_croit_avec_sa_consommation_apres_invariant(service, monkeypatch, production):
    """Invariant actif (réf. 27/12, un rouge réparti sur 28, 29, 30) : seule la conso du 28 varie.

    La somme reste égale à 100 %, mais la part du 28 ne peut pas reculer quand son propre
    ciel se charge (les 29 et 30 restent à 58 GW).
    """
    jours = ["2026-12-28", "2026-12-29", "2026-12-30"]
    courbe = []
    for consommation in GRILLE_CONSOMMATION_MW:
        async def consommation_par_jour(*args, _mw=consommation, **kwargs):
            heures = [
                {"start_date": f"{jour}T{heure:02d}:00:00+01:00", "value": _mw if jour == "2026-12-28" else 58_000}
                for jour in jours
                for heure in range(6, 18)
            ]
            return [{"type": "D-2", "values": heures}]

        monkeypatch.setattr(service, "fetch_consumption_forecast", consommation_par_jour)
        if production is not None:
            simuler_production_jours(service, monkeypatch, jours, *production)
        previsions = await prevoir(service, date(2026, 12, 27), 5, 3)
        verifier_somme_pour_un_rouge(previsions, jours)
        courbe.append((consommation, previsions["2026-12-28"].probability_red))
    verifier_non_decroissante(courbe)


def test_cle_de_cache_change_avec_model_version(monkeypatch):
    """Une montée de MODEL_VERSION invalide le cache tempo:forecast sans purge de Valkey."""
    jour = date(2026, 12, 23)
    actuelle = tempo_forecast.forecast_cache_key(jour, 6)
    assert tempo_forecast.MODEL_VERSION in actuelle

    monkeypatch.setattr(tempo_forecast, "MODEL_VERSION", "2026.12.21.1")
    precedente = tempo_forecast.forecast_cache_key(jour, 6)
    assert precedente != actuelle
    # Date et horizon restent distincts à version égale
    assert precedente != tempo_forecast.forecast_cache_key(jour, 3)
    assert precedente != tempo_forecast.forecast_cache_key(date(2026, 12, 24), 6)


async def test_reequilibrage_garde_le_blanc_d_avant_arrondi(service, monkeypatch):
    """Revue Codex rv-ylyjkm5b : à 85 GW, la part blanche avant normalisation est minuscule mais
    non nulle ; arrondie à 0,0 avant le rééquilibrage, elle disparaissait (0 % de blanc servi)."""
    candidats = ["2026-12-28", "2026-12-29", "2026-12-30"]
    simuler_consommation_jours(service, monkeypatch, candidats, 85000)
    previsions = await prevoir(service, date(2026, 12, 27), 5, 3)
    verifier_somme_pour_un_rouge(previsions, candidats)
    for jour in candidats:
        prevision = previsions[jour]
        assert prevision.factors.get("red_month_normalized") is True
        assert prevision.probability_white > 0.0, (jour, prevision.probability_blue, prevision.probability_white)
        total = prevision.probability_blue + prevision.probability_white + prevision.probability_red
        assert round(total, 1) == 100.0


def test_arrondi_au_dixieme_garde_la_somme():
    """Plus forts restes : 100/3 trois fois donne 100,0 et non 99,9."""
    jours = [date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30)]
    arrondis = tempo_forecast.round_tenths_keeping_sum({jour: 100.0 / 3 for jour in jours})
    assert round(sum(arrondis.values()), 1) == 100.0
    assert sorted(arrondis.values()) == [33.3, 33.3, 33.4]
    bruts = {jours[0]: 50.04, jours[1]: 25.03, jours[2]: 24.93}
    inegaux = tempo_forecast.round_tenths_keeping_sum(bruts)
    assert round(sum(inegaux.values()), 1) == 100.0
    assert all(abs(inegaux[jour] - bruts[jour]) < 0.1 for jour in jours), inegaux


@pytest.mark.parametrize("jours", [1, 2, 3, 6])
async def test_probabilite_d_un_jour_ne_depend_pas_du_nombre_de_jours_demandes(service, jours):
    """Revue Codex rv-ylyjkm5b : réf. 27/12, cinq rouges tirés, sans conso. Le 28 sortait à 18,5 %
    pour days=1 et à 33,4 % pour days=3 (seule la seconde voyait le dernier candidat du mois)."""
    comptes = {"BLUE": 100, "WHITE": 10, "RED": 5}
    reference = await tempo_forecast.build_forecast_payload(comptes, {}, date(2026, 12, 27), 6)
    reponse = await tempo_forecast.build_forecast_payload(comptes, {}, date(2026, 12, 27), jours)
    assert len(reponse["forecasts"]) == jours
    assert reponse["forecasts"] == reference["forecasts"][:jours]
