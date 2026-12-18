"""Contrat de relecture des échantillons historiques VictoriaMetrics, MED-259."""

import json
import re
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl

import httpx
import pytest

from src.services.exporters.victoriametrics import VictoriaMetricsExporter

PDL1 = "11111111111111"
PDL2 = "22222222222222"
JOUR = 86400
AN = 365 * JOUR
VALEUR = "electricity_consumption_value_kwh"
ENERGIE = "electricity_consumption_energy_kwh"
PUISSANCE = "electricity_consumption_power_w"
TEMPO = "tempo_color_color_value"
CHAMPS = {VALEUR: 0.9, VALEUR[:-3] + "wh": 900, ENERGIE: 0.45, ENERGIE[:-3] + "wh": 450, PUISSANCE: 900}

LISTAGE = "/api/v1/label/__name__/values"
REQUETE = "/api/v1/query"
EXPORT = "/api/v1/export"


def parametres(request):
    """Réunir URL et formulaire en conservant les occurrences de match[]."""
    paires = request.url.params.multi_items()
    if request.method == "POST":
        paires.extend(parse_qsl(request.content.decode()))
    return httpx.QueryParams(paires)


def secondes(texte):
    try:
        return float(texte)
    except ValueError:
        return datetime.fromisoformat(texte.replace("Z", "+00:00")).timestamp()


def duree(texte):
    unites = {"s": 1, "m": 60, "h": 3600, "d": JOUR, "w": 7 * JOUR, "y": AN}
    if not re.fullmatch(r"(?:\d+[smhdwy])+", texte):
        raise ValueError(texte)
    return sum(int(n) * unites[u] for n, u in re.findall(r"(\d+)([smhdwy])", texte))


def selectionner(series, selecteur):
    """Résoudre un sélecteur sur les labels, nom de métrique compris."""
    motif = re.fullmatch(r"([a-zA-Z_:][\w:]*)?\s*(?:\{([^{}]*)\})?", selecteur.strip())
    if not motif or not any(motif.groups()):
        raise ValueError(selecteur)
    nom, filtres = motif.groups()
    selection = [s for s in series if not nom or s["labels"]["__name__"] == nom]
    for clause in filtres.split(",") if filtres else []:
        filtre = re.fullmatch(r'\s*(\w+)\s*(=~|=)\s*"([^"]*)"\s*', clause)
        if not filtre:
            raise ValueError(clause)
        cle, operateur, valeur = filtre.groups()
        regex = re.compile(valeur if operateur == "=~" else re.escape(valeur))
        selection = [s for s in selection if regex.fullmatch(s["labels"].get(cle, ""))]
    return selection


def succes(data):
    return httpx.Response(200, json={"status": "success", "data": data})


class FauxVM:
    def __init__(self):
        self.now = int(time.time())
        self.series = []
        self.noms_interroges = []

    def ajouter(self, nom, samples, pdl=PDL1, granularite="detailed"):
        labels = {"__name__": nom, "db": "med259"}
        if pdl is not None:
            labels.update(usage_point_id=pdl, granularity=granularite)
        self.series.append({"labels": labels, "samples": sorted(samples)})

    def interroger(self, params):
        instant = secondes(params.get("time", str(self.now)))
        expression = params["query"].strip()
        fonction = None
        fenetre = 300
        rollup = re.fullmatch(r"(t?last_over_time)\s*\(\s*(.+?)\s*\[\s*([\w]+)\s*\]\s*\)", expression)
        if rollup:
            fonction, expression, intervalle = rollup.groups()
            fenetre = duree(intervalle)
        selection = selectionner(self.series, expression)
        resultat = []
        for serie in selection:
            labels = serie["labels"]
            self.noms_interroges.append(labels["__name__"])
            points = [p for p in serie["samples"] if instant - fenetre < p[0] <= instant]
            if points:
                ts, valeur = points[-1]
                metric = {k: v for k, v in labels.items() if not fonction or k != "__name__"}
                resultat.append({"metric": metric, "value": [instant, str(ts if fonction == "tlast_over_time" else valeur)]})
        # Les vecteurs de deux requêtes indépendantes peuvent arriver dans des ordres différents.
        if fonction == "tlast_over_time":
            resultat.reverse()
        return succes({"resultType": "vector", "result": resultat})

    def handler(self, request):
        params = parametres(request)
        chemin = request.url.path
        try:
            if chemin == REQUETE:
                return self.interroger(params)
            if chemin not in (LISTAGE, EXPORT):
                return httpx.Response(404)
            filtres = params.get_list("match[]")
            selection = self.series
            if filtres:
                selection = []
                for filtre in filtres:
                    for serie in selectionner(self.series, filtre):
                        if serie not in selection:
                            selection.append(serie)
            veille = datetime.fromtimestamp(self.now, UTC).replace(hour=0, minute=0, second=0) - timedelta(days=1)
            debut = secondes(params.get("start", str(veille.timestamp() if chemin == LISTAGE else 0)))
            fin = secondes(params.get("end", str(self.now)))
            noms = set()
            lignes = []
            for serie in selection:
                labels = serie["labels"]
                points = [(ts, v) for ts, v in serie["samples"] if debut <= ts <= fin]
                if chemin == EXPORT:
                    self.noms_interroges.append(labels["__name__"])
                    if points:
                        lignes.append(json.dumps({"metric": labels, "values": [v for _, v in points],
                                                 "timestamps": [int(ts * 1000) for ts, _ in points]}))
                elif points:
                    noms.add(labels["__name__"])
            if chemin == EXPORT:
                return httpx.Response(200, text="\n".join(lignes))
            return succes(sorted(noms))
        except (ValueError, KeyError, re.error):
            return httpx.Response(422, json={"status": "error", "errorType": "bad_data", "error": "unsupported in fake"})


@pytest.fixture
def serveur(monkeypatch):
    """Utiliser le même jeu de séries pour tous les clients de l'exporteur."""
    vm = FauxVM()
    client = httpx.AsyncClient

    def factory(*args, **kwargs):
        return client(*args, transport=httpx.MockTransport(vm.handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return vm


async def relire(pdls):
    exporteur = VictoriaMetricsExporter({"url": "http://vm:8428", "database": "med259"})
    resultat = await exporteur.read_metrics(pdls)
    assert resultat["success"] is True, resultat["message"]
    assert resultat["errors"] == []
    return resultat["metrics"]


def horodatage(ts):
    return datetime.fromtimestamp(ts).isoformat()


def ajouter_courbe(serveur):
    jour = datetime.fromtimestamp(serveur.now, UTC) - timedelta(days=10)
    ts = int(jour.replace(hour=13, minute=30, second=0).timestamp())
    for nom, valeur in CHAMPS.items():
        serveur.ajouter(nom, [(ts - 1800, valeur / 2), (ts, valeur)])
    return ts


async def test_relit_dernier_point_de_courbe(serveur):
    ts = ajouter_courbe(serveur)
    mesures = await relire([PDL1])
    points = {(m["name"], m["pdl"], m["value"], m["timestamp"]) for m in mesures}
    attendus = {(nom, PDL1, CHAMPS[nom], horodatage(ts)) for nom in (ENERGIE, PUISSANCE, VALEUR)}
    assert attendus <= points


async def test_relit_quotidienne_a_minuit(serveur):
    jour = datetime.fromtimestamp(serveur.now, UTC) - timedelta(days=3)
    ts = int(jour.replace(hour=0, minute=0, second=0).timestamp())
    serveur.ajouter(VALEUR, [(ts, 12)], granularite="daily")
    mesures = await relire([PDL1])
    assert [(m["name"], m["pdl"], m["value"], m["timestamp"]) for m in mesures] == [(VALEUR, PDL1, 12, horodatage(ts))]


async def test_rend_horodatage_du_point_recent(serveur):
    ts = serveur.now - 120
    serveur.ajouter(VALEUR, [(ts, 3)])
    mesures = await relire([PDL1])
    assert [m["timestamp"] for m in mesures] == [horodatage(ts)]


async def test_apparie_valeur_et_horodatage_par_labels(serveur):
    premier, second = serveur.now - 8 * JOUR, serveur.now - 20 * JOUR
    serveur.ajouter(VALEUR, [(premier, 8)], pdl=PDL1)
    serveur.ajouter(VALEUR, [(second, 20)], pdl=PDL2)
    mesures = await relire([PDL1, PDL2])
    points = sorted((m["pdl"], m["value"], m["timestamp"]) for m in mesures)
    assert points == [(PDL1, 8, horodatage(premier)), (PDL2, 20, horodatage(second))]


def ajouter_pdls_et_tempo(serveur):
    ts = serveur.now - 5 * JOUR
    serveur.ajouter(VALEUR, [(ts, 4)], pdl=PDL1)
    serveur.ajouter(VALEUR, [(ts, 6)], pdl=PDL2)
    serveur.ajouter(TEMPO, [(ts, 1)], pdl=None)


async def test_filtre_pdl_et_relit_tempo(serveur):
    ajouter_pdls_et_tempo(serveur)
    mesures = await relire([PDL1])
    assert {(m["name"], m["pdl"], m["value"]) for m in mesures} == {(VALEUR, PDL1, 4), (TEMPO, None, 1)}


async def test_sans_pdl_relit_uniquement_tempo(serveur):
    ajouter_pdls_et_tempo(serveur)
    mesures = await relire([])
    assert [(m["name"], m["pdl"]) for m in mesures] == [(TEMPO, None)]
    assert all("usage_point_id" not in m["tags"] for m in mesures)


async def test_prefere_kwh_sans_interroger_wh(serveur):
    ajouter_courbe(serveur)
    mesures = await relire([PDL1])
    noms = {m["name"] for m in mesures}
    assert {VALEUR, ENERGIE} <= noms
    exclus = {nom for nom in CHAMPS if nom.endswith("_wh")}
    assert noms.isdisjoint(exclus)
    assert exclus.isdisjoint(serveur.noms_interroges)


async def test_relit_un_pdl_ancien_sur_retention_longue(serveur):
    # Revue MED-259 : une VM à -retentionPeriod long garde un PDL dont le dernier point a
    # six ans ; il reste relu. Seul un point au-delà de 30 ans sort de la fenêtre.
    serveur.ajouter(VALEUR, [(serveur.now - 9 * AN // 2, 45)], pdl=PDL1)
    serveur.ajouter(VALEUR, [(serveur.now - 6 * AN, 60)], pdl=PDL2)
    serveur.ajouter(VALEUR, [(serveur.now - 31 * AN, 99)], pdl="33333333333333")
    mesures = await relire([PDL1, PDL2, "33333333333333"])
    assert sorted((m["pdl"], m["value"]) for m in mesures) == [(PDL1, 45), (PDL2, 60)]


def export_concurrent(serveur, ajouts):
    """Ajouter un point plus récent juste après chacune des `ajouts` premières lectures de valeurs."""
    serie = serveur.series[0]
    handler = serveur.handler
    lectures = []

    def intercepter(request):
        reponse = handler(request)
        requete = parametres(request).get("query", "")
        if request.url.path == REQUETE and requete.startswith("last_over_time"):
            lectures.append(requete)
            if len(lectures) <= ajouts:
                dernier = serie["samples"][-1][0]
                serie["samples"].append((dernier + 1800, 100 + len(lectures)))
        return reponse

    serveur.handler = intercepter
    return lectures


async def test_export_concurrent_ne_melange_pas_valeur_et_horodatage(serveur):
    # Revue MED-259 : un point qui arrive entre la lecture des valeurs et celle des
    # horodatages ne doit pas associer l'ancienne valeur à la nouvelle date.
    ts = serveur.now - 3 * JOUR
    serveur.ajouter(VALEUR, [(ts, 1)])
    lectures = export_concurrent(serveur, ajouts=1)
    mesures = await relire([PDL1])
    assert len(lectures) == 2
    assert [(m["value"], m["timestamp"]) for m in mesures] == [(101, horodatage(ts + 1800))]


async def test_export_qui_ne_se_stabilise_pas_est_signale(serveur):
    ts = serveur.now - 3 * JOUR
    serveur.ajouter(VALEUR, [(ts, 1)])
    serveur.ajouter(TEMPO, [(ts, 2)], pdl=None)
    lectures = export_concurrent(serveur, ajouts=99)
    exporteur = VictoriaMetricsExporter({"url": "http://vm:8428", "database": "med259"})
    resultat = await exporteur.read_metrics([PDL1])
    assert len([q for q in lectures if VALEUR in q]) == 3
    assert [(m["name"], m["value"]) for m in resultat["metrics"]] == [(TEMPO, 2)]
    assert resultat["errors"] == [f"Lecture instable (export en cours) pour 1 série(s) de {VALEUR}"]


async def test_relit_valeur_de_la_derniere_minute(serveur):
    serveur.ajouter(VALEUR, [(serveur.now - 60, 2.5)])
    mesures = await relire([PDL1])
    assert [(m["name"], m["value"]) for m in mesures] == [(VALEUR, 2.5)]


async def test_autocontrole_emulateur(serveur):
    """Distinguer la découverte des noms, la date d'évaluation et celle du point."""
    ts = serveur.now - 10 * JOUR
    serveur.ajouter(VALEUR, [(ts - 60, 7), (ts, 9)])
    serveur.ajouter(TEMPO, [(serveur.now - 60, 1)], pdl=None)
    async with httpx.AsyncClient(base_url="http://vm:8428") as client:
        assert (await client.get(LISTAGE)).json()["data"] == [TEMPO]
        debut = datetime.fromtimestamp(ts, UTC).isoformat()
        historique = await client.post(LISTAGE, data={"start": debut, "end": ts, "match[]": VALEUR})
        assert historique.json()["data"] == [VALEUR]

        async def vecteur(query, **params):
            reponse = await client.post(REQUETE, data={"query": query, **params})
            reponse.raise_for_status()
            return reponse.json()["data"]["result"]

        assert await vecteur(VALEUR) == []
        assert await vecteur(VALEUR, time=ts + 300) == []
        assert await vecteur(VALEUR, time=ts + 299) == [
            {"metric": serveur.series[0]["labels"], "value": [ts + 299, "9"]}
        ]
        selecteur = f'{VALEUR}{{usage_point_id=~"{PDL1}|{PDL2}", db="med259"}}'
        labels = {"usage_point_id": PDL1, "db": "med259", "granularity": "detailed"}
        for fonction, valeur in [("last_over_time", "9"), ("tlast_over_time", str(ts))]:
            assert await vecteur(f"{fonction}({selecteur}[1y2d])") == [
                {"metric": labels, "value": [serveur.now, valeur]}
            ]
        erreur = await client.get(REQUETE, params={"query": f"sum({VALEUR})"})
        assert erreur.status_code == 422
        assert erreur.json() == {"status": "error", "errorType": "bad_data", "error": "unsupported in fake"}
