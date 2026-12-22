"""MED-235 : priorité aux couleurs Tempo publiées par RTE."""

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from src.models.database import get_db
from src.routers import tempo
from src.services import tempo_forecast
from src.services.cache import cache_service
from tests.unit.med164_support import FauxValkey


@pytest.fixture
def service(monkeypatch):
    instance = tempo_forecast.tempo_forecast_service

    async def vide(*args, **kwargs):
        return []

    for nom in ("fetch_consumption_forecast", "fetch_weekly_forecast", "fetch_generation_forecast"):
        monkeypatch.setattr(instance, nom, vide)
    return instance


def consommation(valeur):
    return [{"type": "D-1", "values": [
        {"start_date": f"2026-12-14T{heure:02d}:00:00+01:00", "value": valeur}
        for heure in range(24)
    ]}]


def verifier_couleur(prevision, couleur):
    for nom in ("BLUE", "WHITE", "RED"):
        assert getattr(prevision, f"probability_{nom.lower()}") == (100.0 if nom == couleur else 0.0)
    assert prevision.most_likely == couleur
    assert prevision.confidence == "high"
    assert prevision.forecast_type == "RTE_PUBLISHED"


async def test_jour_publie_blanc_prime_sur_la_consommation_bleue(service, monkeypatch):
    """Une publication blanche prévaut sur une consommation prévoyant du bleu."""
    async def conso(*args):
        return consommation(40000)
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    previsions = await service.get_forecasts(2, 0, 0, 0, reference_date=date(2026, 12, 13),
                                             published_colors={"2026-12-14": "WHITE"})
    verifier_couleur(previsions[0], "WHITE")


@pytest.mark.parametrize("couleur,utilises,stock,attendu", [
    ("RED", 21, "red_remaining", 0),
    ("WHITE", 0, "white_remaining", 42),
])
async def test_stock_suit_la_couleur_publiee(service, couleur, utilises, stock, attendu):
    """Le stock du lendemain tient compte de la vraie couleur publiée."""
    previsions = await service.get_forecasts(
        2, 0, utilises if couleur == "WHITE" else 0, utilises if couleur == "RED" else 0,
        reference_date=date(2026, 12, 13), published_colors={"2026-12-14": couleur},
    )
    assert previsions[1].factors[stock] == attendu
    if couleur == "RED":
        assert previsions[1].probability_red == 0.0


async def test_dimanche_calculé_selon_la_date_de_reference(service, monkeypatch):
    """Le calendrier utilise la date cible dérivée de la date de référence."""
    class DateFixe(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 13)

    monkeypatch.setattr(tempo_forecast, "date", DateFixe)
    previsions = await service.get_forecasts(2, 0, 0, 0, reference_date=date(2025, 12, 13))
    assert previsions[0].date == "2025-12-14"
    assert previsions[0].probability_blue == 100.0


async def test_consommation_normalisee_nulle_est_conservee(service, monkeypatch):
    """Une consommation normalisée nulle reste une donnée RTE disponible."""
    async def conso(*args):
        return consommation(tempo_forecast.NORMALIZATION_OFFSET)
    monkeypatch.setattr(service, "fetch_consumption_forecast", conso)
    previsions = await service.get_forecasts(1, 0, 0, 0, reference_date=date(2026, 12, 13))
    assert previsions[0].normalized_consumption == 0.0
    assert previsions[0].factors["has_rte_data"] is True


def jour(date_jour, couleur):
    return SimpleNamespace(id=date_jour.isoformat(), date=date_jour, color=SimpleNamespace(value=couleur))


def test_separation_des_jours_de_saison_et_des_publications():
    """Seuls les jours de la saison passée ou présente comptent dans le stock."""
    from src.services.tempo_forecast import split_season_days

    jours = [jour(date(2025, 8, 31), "RED"), jour(date(2025, 9, 1), "BLUE"),
             jour(date(2025, 12, 13), "WHITE"), jour(date(2025, 12, 14), "RED")]
    comptes, publies = split_season_days(jours, date(2025, 12, 13))
    assert comptes == {"BLUE": 1, "WHITE": 1, "RED": 0}
    assert publies == {"2025-12-14": "RED"}


@pytest.fixture
def environnement(monkeypatch, service):
    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", True)
    aujourd_hui = date.today()
    debut = date(aujourd_hui.year if aujourd_hui.month >= 9 else aujourd_hui.year - 1, 9, 1)
    jours = [jour(debut, "BLUE"), jour(aujourd_hui, "WHITE"),
             jour(aujourd_hui + timedelta(days=1), "WHITE")]

    async def lire_jours(db, debut_requete=None, fin_requete=None):
        def en_date(valeur):
            return valeur.date() if isinstance(valeur, datetime) else valeur
        return [j for j in jours if (debut_requete is None or j.date >= en_date(debut_requete))
                and (fin_requete is None or j.date <= en_date(fin_requete))]

    monkeypatch.setattr(tempo.rte_service, "get_tempo_days", lire_jours)
    app = FastAPI()
    app.include_router(tempo.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: object()
    return SimpleNamespace(app=app, valkey=valkey, jours=jours)


@pytest.fixture
async def client(environnement):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=environnement.app), base_url="http://test") as client:
        yield client


def verifier_blanc_publie(reponse):
    assert reponse.status_code == 200
    corps = reponse.json()
    assert corps["success"] is True
    prevision = corps["data"]["forecasts"][0]
    assert prevision["date"] == (date.today() + timedelta(days=1)).isoformat()
    assert (prevision["probability_blue"], prevision["probability_white"], prevision["probability_red"]) == (0.0, 100.0, 0.0)
    assert prevision["most_likely"] == "WHITE"
    assert prevision["confidence"] == "high"
    assert prevision["forecast_type"] == "RTE_PUBLISHED"
    return corps["data"]


async def test_route_utilise_demain_publie_sans_le_compter_dans_la_saison(client, environnement):
    """La route expose demain publié sans l'ajouter aux jours déjà utilisés."""
    donnees = verifier_blanc_publie(await client.get("/api/tempo/forecast", params={"days": 3}))
    assert donnees["season_stats"]["white_used"] == sum(
        j.color.value == "WHITE" and j.date <= date.today() for j in environnement.jours
    )


async def test_publication_corrige_une_prevision_bleue_en_cache(client, environnement):
    """Une publication blanche corrige une prévision bleue déjà en cache."""
    initiale = await client.get("/api/tempo/forecast", params={"days": 3, "force_refresh": "true"})
    assert initiale.status_code == 200 and initiale.json()["success"] is True
    donnees = initiale.json()["data"]
    donnees["forecasts"][0].update(probability_blue=95.0, probability_white=3.25,
                                    probability_red=1.75, most_likely="BLUE", forecast_type="D-1")
    cle = tempo_forecast.forecast_cache_key(date.today(), 3)
    await environnement.valkey.setex(cle, 14400, json.dumps(donnees))
    verifier_blanc_publie(await client.get("/api/tempo/forecast", params={"days": 3}))


async def test_prevision_d_une_version_precedente_du_modele_n_est_pas_servie(client, environnement, monkeypatch):
    """MED-271 : une prévision mise en cache par l'ancien MODEL_VERSION n'est plus lue après la montée."""
    actuelle = tempo_forecast.MODEL_VERSION
    monkeypatch.setattr(tempo_forecast, "MODEL_VERSION", "ancienne")
    perimee = await client.get("/api/tempo/forecast", params={"days": 3, "force_refresh": "true"})
    donnees = perimee.json()["data"]
    # Marqueur propre à la réponse périmée : le recalcul peut sortir rouge lui aussi (ex. le 27/12,
    # tunnel qui force le 29), seule la provenance compte (revue Codex rv-ylyjkm5b)
    donnees["cached_at"] = "reponse-de-l-ancienne-version"
    ancienne_cle = tempo_forecast.forecast_cache_key(date.today(), 3)
    await environnement.valkey.setex(ancienne_cle, 14400, json.dumps(donnees))
    # Témoin : à version égale, la prévision trafiquée est servie depuis le cache
    temoin = (await client.get("/api/tempo/forecast", params={"days": 3})).json()["data"]
    assert temoin["cached_at"] == "reponse-de-l-ancienne-version"

    monkeypatch.setattr(tempo_forecast, "MODEL_VERSION", actuelle)
    assert tempo_forecast.forecast_cache_key(date.today(), 3) != ancienne_cle
    servie = (await client.get("/api/tempo/forecast", params={"days": 3})).json()["data"]
    assert servie["cached_at"] != "reponse-de-l-ancienne-version"
    assert await environnement.valkey.get(tempo_forecast.forecast_cache_key(date.today(), 3))


def reponse_passerelle(demain, apres_demain_rouge, publie):
    """Réponse /tempo/forecast d'une passerelle : J+1 puis J+2 (probabilité rouge donnée)."""
    j1 = {"date": demain.isoformat(), "probability_blue": 95.0, "probability_white": 3.25,
          "probability_red": 1.75, "most_likely": "BLUE", "confidence": "medium", "forecast_type": "D-1"}
    if publie:
        j1.update(probability_blue=0.0, probability_white=100.0, probability_red=0.0,
                  most_likely="WHITE", confidence="high", forecast_type="RTE_PUBLISHED")
    j2 = {"date": (demain + timedelta(days=1)).isoformat(), "probability_blue": 100.0 - apres_demain_rouge,
          "probability_white": 0.0, "probability_red": apres_demain_rouge, "most_likely": "BLUE",
          "confidence": "low", "forecast_type": "D-2"}
    return {"forecasts": [j1, j2], "season_stats": {}}


@pytest.fixture
def passerelle(monkeypatch, environnement):
    """Mode client : la prévision vient d'une passerelle simulée, appels comptés."""
    from src.adapters import myelectricaldata

    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    etat = SimpleNamespace(appels=0, reponse=None)

    class Adaptateur:
        async def get_tempo_forecast(self, days, force_refresh=False):
            etat.appels += 1
            return {"success": True, "data": etat.reponse}

    monkeypatch.setattr(myelectricaldata, "get_med_adapter", lambda: Adaptateur())
    return etat


async def test_client_relit_la_passerelle_apres_une_publication(client, environnement, passerelle):
    """Codex rv-eeh8hh59 : une réponse de passerelle mise en cache avant la publication de J+1
    est relue, sinon J+2 garde un stock d'avant publication."""
    demain = date.today() + timedelta(days=1)
    # Réponse mise en cache par une version précédente, avant la publication de J+1
    cle = tempo_forecast.forecast_cache_key(date.today(), 2)
    await environnement.valkey.setex(cle, 14400, json.dumps(reponse_passerelle(demain, 30.0, publie=False)))
    passerelle.reponse = reponse_passerelle(demain, 0.0, publie=True)

    corps = (await client.get("/api/tempo/forecast", params={"days": 2})).json()
    assert passerelle.appels == 1
    assert corps["data"]["forecasts"][0]["forecast_type"] == "RTE_PUBLISHED"
    assert corps["data"]["forecasts"][1]["probability_red"] == 0.0
    assert "_published_at_fetch" not in corps["data"]

    # Ensuite le cache sert, sans relire la passerelle
    await client.get("/api/tempo/forecast", params={"days": 2})
    assert passerelle.appels == 1


async def test_client_ne_boucle_pas_sur_une_passerelle_qui_ignore_la_publication(client, environnement, passerelle):
    """Une passerelle d'avant MED-235 ne marque pas J+1 publié : une seule relecture, puis le cache."""
    demain = date.today() + timedelta(days=1)
    passerelle.reponse = reponse_passerelle(demain, 30.0, publie=False)
    for _ in range(3):
        corps = (await client.get("/api/tempo/forecast", params={"days": 2})).json()
        assert corps["data"]["forecasts"][0]["most_likely"] == "WHITE"
    assert passerelle.appels == 1


async def test_client_garde_le_cache_si_la_passerelle_tombe(client, environnement, passerelle):
    """Relecture ratée après une publication : l'ancienne réponse recouverte plutôt qu'une erreur."""
    demain = date.today() + timedelta(days=1)
    cle = tempo_forecast.forecast_cache_key(date.today(), 2)
    await environnement.valkey.setex(cle, 14400, json.dumps(reponse_passerelle(demain, 30.0, publie=False)))
    passerelle.reponse = None  # passerelle en échec (success sans data)

    corps = (await client.get("/api/tempo/forecast", params={"days": 2})).json()
    assert corps["success"] is True
    assert corps["data"]["forecasts"][0]["forecast_type"] == "RTE_PUBLISHED"
    assert passerelle.appels == 1
