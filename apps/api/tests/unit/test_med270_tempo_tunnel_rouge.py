"""MED-270 : tunnel mensuel des jours rouges Tempo à compter de novembre 2026."""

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


def simuler_consommation(service, monkeypatch, jour, valeur, source):
    """Fournit douze heures de consommation pour la journée Tempo demandée."""
    async def consommation(*args, **kwargs):
        heures = [
            {"start_date": f"{jour}T{heure:02d}:00:00+01:00", "value": valeur}
            for heure in range(6, 18)
        ]
        return [{"type": source, "values": heures}]

    monkeypatch.setattr(service, "fetch_consumption_forecast", consommation)


async def prevoir(service, reference, rouges, jours, publies=None):
    previsions = await service.get_forecasts(
        jours, blue_used=0, white_used=0, red_used=rouges, reference_date=reference, published_colors=publies,
    )
    return {p.date: p for p in previsions}


async def previsions_du_21_decembre(service):
    return await prevoir(service, date(2026, 12, 21), 4, 6, {"2026-12-22": "RED"})


def verifier_force(prevision):
    assert prevision.factors["red_tunnel_state"] == "forced"
    assert (prevision.probability_blue, prevision.probability_white, prevision.probability_red) == (0.0, 0.0, 100.0)
    assert prevision.most_likely == "RED"
    assert prevision.confidence == "high"


def verifier_sans_rouge(prevision, etat):
    assert prevision.factors["red_tunnel_state"] == etat
    assert prevision.probability_red == 0.0
    assert prevision.probability_blue + prevision.probability_white == pytest.approx(100.0)
    if etat == "excluded":
        assert prevision.factors["red_required_month"] == 0
        assert prevision.factors["red_allowed_month"] == 0


def probabilites_de_base(service, prevision):
    facteurs = prevision.factors
    seuil_blanc_rouge, seuil_rouge = service.calculate_thresholds(
        prevision.day_in_season, facteurs["white_remaining"], facteurs["red_remaining"],
    )
    return service.calculate_probabilities(
        prevision.normalized_consumption, seuil_blanc_rouge, seuil_rouge, prevision.day_in_season,
        facteurs["is_winter"], facteurs["is_weekend"], facteurs["blue_remaining"],
        facteurs["white_remaining"], facteurs["red_remaining"], target_date=date.fromisoformat(prevision.date),
        has_generation=facteurs["has_generation"],
    )


def test_bornes_mensuelles_et_date_du_tunnel():
    """Les bornes portent sur le cumul de la saison à la fin de chaque mois."""
    assert tempo_forecast.RED_TUNNEL == {11: (0, 3), 12: (6, 6), 1: (13, 19), 2: (20, 22), 3: (22, 22)}
    assert tempo_forecast.RED_TUNNEL_START == date(2026, 11, 1)


def test_candidats_de_decembre():
    """Décembre compte vingt candidats, dans l'ordre chronologique."""
    jours = [1, 2, 3, 4, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18, 21, 22, 23, 28, 29, 30]
    assert tempo_forecast.red_candidates(2026, 12) == [date(2026, 12, j) for j in jours]


@pytest.mark.parametrize("couleur", ["RED", "WHITE", "BLUE"])
def test_candidats_apres_la_reference_hors_publications(couleur):
    """Toute publication retire le jour des candidats restant après la référence."""
    candidats = tempo_forecast.red_candidates(2026, 12, after=date(2026, 12, 21), published={"2026-12-22": couleur})
    assert candidats == [date(2026, 12, j) for j in (23, 28, 29, 30)]


def test_candidats_de_mars_autour_de_paques():
    """Le lundi de Pâques interrompt la série de jours ouvrés."""
    assert tempo_forecast.red_candidates(2027, 3, after=date(2027, 3, 25)) == [date(2027, 3, j) for j in (26, 30, 31)]


async def test_publication_du_22_decembre_et_candidats_avant_noel(service):
    """Le rouge publié laisse un seul rouge à placer parmi quatre candidats."""
    previsions = await previsions_du_21_decembre(service)
    publie = previsions["2026-12-22"]
    assert publie.forecast_type == "RTE_PUBLISHED"
    assert publie.most_likely == "RED"
    assert publie.probability_red == 100.0

    mercredi = previsions["2026-12-23"]
    assert mercredi.factors["red_tunnel_state"] == "open"
    assert mercredi.factors["red_required_month"] == mercredi.factors["red_allowed_month"] == 1
    assert mercredi.factors["red_candidates_month"] == 4
    assert mercredi.factors["red_last_candidate"] is False
    assert 0 < mercredi.probability_red < 100
    assert mercredi.confidence != "high"
    for jour in (24, 25, 26, 27):
        verifier_sans_rouge(previsions[f"2026-12-{jour}"], "not_candidate")


async def test_sixieme_rouge_atteint_le_23_decembre(service):
    """Le plafond de décembre exclut les candidats suivants."""
    previsions = await prevoir(service, date(2026, 12, 23), 6, 6)
    for jour in (28, 29):
        verifier_sans_rouge(previsions[f"2026-12-{jour}"], "excluded")


async def test_dernier_candidat_de_decembre_force(service):
    """Le 30 apure le rouge restant avant la Saint-Sylvestre."""
    previsions = await prevoir(service, date(2026, 12, 29), 5, 2)
    dernier = previsions["2026-12-30"]
    verifier_force(dernier)
    assert dernier.factors["red_last_candidate"] is True
    verifier_sans_rouge(previsions["2026-12-31"], "not_candidate")


async def test_dernier_candidat_precede_de_jours_incertains(service):
    """Un candidat incertain reste disponible pour toute la prévision."""
    previsions = await prevoir(service, date(2026, 12, 27), 5, 3)
    for jour in (28, 29, 30):
        prevision = previsions[f"2026-12-{jour}"]
        assert prevision.factors["red_tunnel_state"] == "open"
        assert prevision.factors["red_required_month"] == 1
        assert prevision.factors["red_candidates_month"] == 3
        assert prevision.factors["red_last_candidate"] is (jour == 30)
        assert prevision.probability_red < 100


async def test_chaine_de_trois_rouges_forces(service):
    """Chaque rouge forcé consomme un candidat et réduit le besoin suivant."""
    previsions = await prevoir(service, date(2026, 12, 27), 3, 3)
    for jour, reste in [(28, 3), (29, 2), (30, 1)]:
        prevision = previsions[f"2026-12-{jour}"]
        verifier_force(prevision)
        assert prevision.factors["red_required_month"] == prevision.factors["red_allowed_month"] == reste
        assert prevision.factors["red_candidates_month"] == reste


@pytest.mark.parametrize("reference,jours", [(20, (23, 24, 25, 26)), (21, (27,))])
async def test_plafond_de_novembre(service, reference, jours):
    """Deux horizons de six jours couvrent toute la semaine du 23 au 27."""
    previsions = await prevoir(service, date(2026, 11, reference), 3, 6)
    for jour in jours:
        verifier_sans_rouge(previsions[f"2026-11-{jour}"], "excluded")


@pytest.mark.parametrize("reference,rouges,jours,etat", [
    (date(2027, 1, 26), 10, (27, 28, 29), "forced"),
    (date(2027, 1, 20), 19, (21, 22, 25, 26), "excluded"),
    (date(2027, 2, 24), 18, (25, 26), "forced"),
    (date(2027, 2, 24), 22, (25, 26), "excluded"),
])
async def test_bornes_de_janvier_et_fevrier(service, reference, rouges, jours, etat):
    """Les derniers candidats permettent d'atteindre le minimum ou subissent le plafond."""
    previsions = await prevoir(service, reference, rouges, jours[-1] - reference.day)
    for jour in jours:
        prevision = previsions[reference.replace(day=jour).isoformat()]
        if etat == "forced":
            verifier_force(prevision)
        else:
            verifier_sans_rouge(prevision, etat)


@pytest.mark.parametrize("rouges", [19, 20])
async def test_apurement_de_mars_autour_de_paques(service, rouges):
    """Trois places restent en mars, le lundi de Pâques est toujours exclu du tirage."""
    previsions = await prevoir(service, date(2027, 3, 25), rouges, 6)
    verifier_sans_rouge(previsions["2027-03-29"], "not_candidate")
    if rouges == 19:
        for jour in (26, 30, 31):
            verifier_force(previsions[f"2027-03-{jour}"])
    else:
        vendredi = previsions["2027-03-26"]
        assert vendredi.factors["red_tunnel_state"] == "open"
        assert vendredi.factors["red_required_month"] == 2
        assert vendredi.factors["red_candidates_month"] == 3


async def test_rouge_seulement_predit_ne_compte_pas(service, monkeypatch):
    """Une forte consommation le 23 mars laisse deux rouges certains à obtenir."""
    simuler_consommation(service, monkeypatch, "2027-03-23", 90000, "D-1")
    previsions = await prevoir(service, date(2027, 3, 22), 20, 2)
    mardi = previsions["2027-03-23"]
    assert mardi.forecast_type == "D-1"
    assert mardi.most_likely == "RED"
    assert mardi.factors["red_tunnel_state"] == "open"
    mercredi = previsions["2027-03-24"]
    assert mercredi.factors["red_required_month"] == 2
    assert mercredi.factors["red_tunnel_state"] == "open"


async def test_faible_consommation_sans_plancher_uniforme(service, monkeypatch):
    """Avec quatre candidats, une journée peu chargée reste sous 25 % : pas de plancher requis/candidats.

    La CRE (délibération 2026-189, p. 8) fait tomber l'apurement sur le DERNIER candidat, quelle
    que soit la consommation : une probabilité nulle à conso basse est permise.
    """
    simuler_consommation(service, monkeypatch, "2026-12-23", 40000, "D-2")
    mercredi = (await previsions_du_21_decembre(service))["2026-12-23"]
    assert mercredi.factors["consumption_mw"] == 40000
    assert mercredi.factors["red_tunnel_state"] == "open"
    assert 0 <= mercredi.probability_red < 25


def test_stock_du_seuil_rouge_au_taux_du_mois_ramene_a_la_saison():
    """Le stock autorisé du mois entre au taux du mois ramené à la saison, plafonné au stock de la saison.

    Décision B de la pilote MED-135 : un stock mensuel brut, comparé à l'horizon de la saison,
    ferait paraître rare un mois qui ne l'est pas.
    """
    assert tempo_forecast.red_threshold_stock(17, 1, 4, 66) == 16  # 1 x 66 / 4 = 16,5
    assert tempo_forecast.red_threshold_stock(20, 4, 16, 78) == 20  # mois aussi fourni que la saison
    assert tempo_forecast.red_threshold_stock(20, 1, 17, 99) == 6  # mois presque saturé
    assert tempo_forecast.red_threshold_stock(5, 0, 10, 40) == 0


def seuils_du_tunnel(service, prevision):
    facteurs = prevision.factors
    _, seuil_tunnel = service.calculate_thresholds(
        prevision.day_in_season, facteurs["white_remaining"], facteurs["red_threshold_stock"],
    )
    _, seuil_saison = service.calculate_thresholds(
        prevision.day_in_season, facteurs["white_remaining"], facteurs["red_remaining"],
    )
    return seuil_tunnel, seuil_saison


@pytest.mark.parametrize("consommation", [None, 40000, 72000])
async def test_stock_du_seuil_rouge_le_23_decembre(service, monkeypatch, consommation):
    """Au 23/12/2026 : 1 rouge autorisé sur 4 candidats, 66 candidats et 17 rouges dans la saison."""
    if consommation is not None:
        simuler_consommation(service, monkeypatch, "2026-12-23", consommation, "D-2")
    mercredi = (await previsions_du_21_decembre(service))["2026-12-23"]
    facteurs = mercredi.factors
    assert facteurs["red_tunnel_state"] == "open"
    assert (facteurs["red_remaining"], facteurs["red_allowed_month"], facteurs["red_candidates_month"]) == (17, 1, 4)
    saison = 4 + sum(len(tempo_forecast.red_candidates(2027, mois)) for mois in (1, 2, 3))
    assert saison == 66
    assert facteurs["red_threshold_stock"] == 16
    seuil_tunnel, seuil_saison = seuils_du_tunnel(service, mercredi)
    assert mercredi.threshold_red == pytest.approx(round(seuil_tunnel, 3))
    assert mercredi.threshold_red > seuil_saison


async def test_stock_du_seuil_rouge_neutre_quand_le_mois_n_est_pas_plus_rare(service):
    """Au 07/12/2026 : 4 autorisés sur 16 candidats, autant que la saison, seuil de la saison inchangé."""
    lundi = (await prevoir(service, date(2026, 12, 6), 2, 1))["2026-12-07"]
    facteurs = lundi.factors
    assert (facteurs["red_allowed_month"], facteurs["red_candidates_month"]) == (4, 16)
    assert facteurs["red_threshold_stock"] == facteurs["red_remaining"] == 20
    seuil_tunnel, seuil_saison = seuils_du_tunnel(service, lundi)
    assert lundi.threshold_red == pytest.approx(round(seuil_saison, 3))


async def test_stock_du_seuil_rouge_quand_le_mois_mord(service):
    """Novembre presque saturé (1 rouge autorisé sur 17 candidats) : le seuil rouge monte nettement."""
    jeudi = (await prevoir(service, date(2026, 11, 4), 2, 1))["2026-11-05"]
    facteurs = jeudi.factors
    assert facteurs["red_tunnel_state"] == "open"
    assert (facteurs["red_allowed_month"], facteurs["red_candidates_month"], facteurs["red_remaining"]) == (1, 17, 20)
    assert facteurs["red_threshold_stock"] == 6
    seuil_tunnel, seuil_saison = seuils_du_tunnel(service, jeudi)
    assert jeudi.threshold_red == pytest.approx(round(seuil_tunnel, 3))
    assert seuil_tunnel > seuil_saison


@pytest.mark.parametrize("reference", [date(2025, 12, 21), date(2027, 4, 1)])
async def test_modele_de_base_hors_tunnel(service, reference):
    """Avant la réforme et hors des mois du tunnel, le modèle conserve ses probabilités."""
    previsions = await prevoir(service, reference, 4, 6)
    assert len(previsions) == 6
    for prevision in previsions.values():
        assert prevision.factors["red_tunnel_state"] is None
        assert (prevision.probability_blue, prevision.probability_white, prevision.probability_red) == (
            probabilites_de_base(service, prevision)
        )


async def test_publication_blanche_prime_sur_l_apurement(service):
    """Le blanc publié fait sortir le 30 du tirage, même avec un rouge manquant."""
    previsions = await prevoir(service, date(2026, 12, 29), 5, 2, {"2026-12-30": "WHITE"})
    mercredi = previsions["2026-12-30"]
    assert mercredi.forecast_type == "RTE_PUBLISHED"
    assert mercredi.most_likely == "WHITE"
    assert (mercredi.probability_blue, mercredi.probability_white, mercredi.probability_red) == (0.0, 100.0, 0.0)
    assert previsions["2026-12-31"].factors["red_candidates_month"] == 0


def test_version_du_modele_avec_tunnel():
    """Les prévisions avec tunnel doivent porter une nouvelle version."""
    assert tempo_forecast.MODEL_VERSION != "2026.12.13"


# Revue croisée Codex rv-ha43l3oi (phase review)


async def test_rouge_publie_plus_loin_dans_le_mois(service):
    """N°2 : cinq rouges au 28/12 et le 30 publié rouge : le 29 est exclu (6 atteint), pas forcé."""
    previsions = await prevoir(service, date(2026, 12, 28), 5, 3, {"2026-12-30": "RED"})
    verifier_sans_rouge(previsions["2026-12-29"], "excluded")
    assert previsions["2026-12-30"].factors["red_tunnel_state"] == "published"


async def test_minimum_du_mois_precedent_dans_l_horizon(service):
    """N°3 : 19 rouges au 24/02, au moins un des 25 et 26 sera rouge (minimum 20) : mars en autorise 2."""
    previsions = await prevoir(service, date(2027, 2, 24), 19, 6)
    lundi = previsions["2027-03-01"]
    assert lundi.factors["red_tunnel_state"] == "open"
    assert (lundi.factors["red_required_month"], lundi.factors["red_allowed_month"]) == (1, 2)


async def test_decembre_exact_avant_janvier(service):
    """N°3 : décembre finit à 6 rouges exactement, janvier en exige donc 7 et en autorise 13."""
    previsions = await prevoir(service, date(2026, 12, 28), 5, 6)
    nouvel_an = previsions["2027-01-01"]
    assert nouvel_an.factors["red_tunnel_state"] == "not_candidate"
    assert (nouvel_an.factors["red_required_month"], nouvel_an.factors["red_allowed_month"]) == (7, 13)


async def test_rouge_predit_n_epuise_pas_le_tunnel(service, monkeypatch):
    """N°4 : 21 rouges au 25/03, le 26 prédit rouge : les 30 et 31 restent possibles."""
    simuler_consommation(service, monkeypatch, "2027-03-26", 90000, "D-1")
    previsions = await prevoir(service, date(2027, 3, 25), 21, 6)
    assert previsions["2027-03-26"].most_likely == "RED"
    for jour in ("2027-03-30", "2027-03-31"):
        prevision = previsions[jour]
        assert prevision.factors["red_tunnel_state"] == "open"
        assert prevision.factors["red_required_month"] == 1
        assert prevision.probability_red > 0
