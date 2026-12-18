"""Contrat de relecture VictoriaMetrics et InfluxDB, MED-234."""

import base64
import re
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from src.models.client_mode import ExportType
from src.routers.export import read_export_metrics
from src.services.exporters.victoriametrics import VictoriaMetricsExporter


@pytest.fixture
def serveur(monkeypatch):
    """Installer un serveur paramétrable et conserver les requêtes reçues."""
    client = httpx.AsyncClient
    etat = {"handler": lambda request: httpx.Response(404)}
    requetes = []

    def handler(request):
        requetes.append(request)
        return etat["handler"](request)

    def factory(*args, **kwargs):
        return client(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return etat, requetes


def parametres(request):
    """Lire les paramètres dans l'URL ou dans un formulaire POST."""
    result = dict(request.url.params)
    if request.method == "POST":
        result.update({k: v[-1] for k, v in parse_qs(request.content.decode()).items()})
    return result


SERIES = [
    ("electricity_consumption", {"usage_point_id": pdl, "granularity": "daily"},
     ["value_kwh", "value_wh"], [["2026-12-11T00:00:00Z", 0.8, 800], ["2026-12-12T00:00:00Z", value, value * 1000]])
    for pdl, value in [("11111111111111", 1.5), ("22222222222222", 2.5)]
] + [
    ("tempo_color", {"date": "2026-12-12"}, ["color_value"], [["2026-12-12T00:00:00Z", 1]]),
    # Comme l'export : mesure « ecowatt », champ « level » (revue rv-yq76hld6)
    ("ecowatt", {"day": "today", "date": "2026-12-12"}, ["level"], [["2026-12-12T00:00:00Z", 1]]),
]


def emulateur_influx(version, erreur=None, statut=200):
    """Simuler le listage et les résultats InfluxQL, instruction par instruction."""
    headers = {"X-Influxdb-Version": version}

    def handler(request):
        if request.url.path.endswith('/api/v1/label/__name__/values'):
            if version.startswith('v2'):
                return httpx.Response(200, text='<!doctype html><html></html>', headers=headers)
            return httpx.Response(404, text='not found', headers=headers)
        if request.url.path != '/query':
            return httpx.Response(404, headers=headers)
        if statut != 200:
            return httpx.Response(statut, json={"error": erreur}, headers=headers)
        params = parametres(request)
        instructions = [q.strip() for q in params.get('q', '').split(';') if q.strip()]
        results = []
        for i, instruction in enumerate(instructions):
            if erreur:
                results.append({"statement_id": i, "error": erreur})
                continue
            if re.match(r'^SHOW\s+MEASUREMENTS\b', instruction, re.I):
                # Découverte des mesures (équivalent du listage VictoriaMetrics), voie permise à l'implémentation
                noms = sorted({nom for nom, *_ in SERIES})
                results.append({"statement_id": i, "series": [{"name": "measurements", "columns": ["name"], "values": [[n] for n in noms]}]})
                continue
            match = re.search(r'\bFROM\s+(.+?)(?=\s+WHERE\b|\s+GROUP\b|\s+ORDER\b|\s+LIMIT\b|\s+SLIMIT\b|$)', instruction, re.I)
            clause = match.group(1).strip() if match else ''
            regex = re.match(r'^/(.*)/$', clause)
            noms = [x.strip().strip('"') for x in clause.split(',')]
            series = []
            for nom, tags, champs, points in SERIES:
                if not (re.search(regex.group(1), nom) if regex else nom in noms):
                    continue
                if re.search(r'usage_point_id', instruction, re.I) and (not tags.get('usage_point_id') or tags['usage_point_id'] not in instruction):
                    continue
                point = list(points[-1])
                if 'epoch' in params:
                    secondes = datetime.fromisoformat(point[0].replace('Z', '+00:00')).timestamp()
                    facteur = {'ns': 1e9, 'u': 1e6, 'µ': 1e6, 'ms': 1e3, 's': 1, 'm': 1/60, 'h': 1/3600}[params['epoch']]
                    point[0] = int(secondes * facteur)
                series.append({"name": nom, "tags": tags, "columns": ["time", *champs], "values": [point]})
            results.append({"statement_id": i, "series": series})
        return httpx.Response(200, json={"results": results}, headers=headers)
    return handler


def exporteur(**config):
    return VictoriaMetricsExporter({"url": "http://influxdb:8086", "database": "energie", **config})


def verifier_enveloppe(resultat):
    assert isinstance(resultat['message'], str) and resultat['message']
    assert isinstance(resultat['errors'], list) and all(isinstance(e, str) for e in resultat['errors'])
    assert resultat['url'] and resultat['database']


def vm_vide(request):
    return httpx.Response(200, json={"status": "success", "data": []})


async def test_victoriametrics_vide_reussit(serveur):
    """Une instance vide est un succès sans erreur."""
    serveur[0]['handler'] = vm_vide
    resultat = await exporteur().read_metrics([])
    assert resultat['success'] is True
    assert resultat['metrics'] == []
    assert resultat['errors'] == []
    verifier_enveloppe(resultat)


async def test_victoriametrics_vide_identifie_la_cible(serveur):
    serveur[0]['handler'] = vm_vide
    assert (await exporteur().read_metrics([])).get('target') == 'victoriametrics'


async def test_victoriametrics_filtre_pdl_et_epargne_wh(serveur):
    noms = ['electricity_consumption_value_kwh', 'electricity_consumption_value_wh', 'tempo_color_color_value']
    def handler(request):
        if request.url.path.endswith('/values'):
            return httpx.Response(200, json={'status': 'success', 'data': noms})
        # Contrat MED-259 : last_over_time(sel[fenêtre]) et tlast_over_time(sel[fenêtre])
        nom = re.match(r'^t?last_over_time\((\w+)', request.url.params['query']).group(1)
        return httpx.Response(200, json={'status': 'success', 'data': {'resultType': 'vector', 'result': [{'metric': {'__name__': nom, 'usage_point_id': '11111111111111', 'granularity': 'daily'}, 'value': [1765497600, '1.5']}]}})
    serveur[0]['handler'] = handler
    resultat = await exporteur().read_metrics(['11111111111111'])
    assert resultat['success'] is True
    assert len(resultat['metrics']) == 2
    requetes = [r.url.params['query'] for r in serveur[1] if r.url.path.endswith('/query')]
    assert not any('_value_wh' in q for q in requetes)
    for fonction in ('last_over_time', 'tlast_over_time'):
        assert f'{fonction}(electricity_consumption_value_kwh{{usage_point_id=~"11111111111111"}}[10950d])' in requetes
        assert f'{fonction}(tempo_color_color_value[10950d])' in requetes


@pytest.mark.parametrize(('version', 'database', 'password'), [('1.8.10', 'energie', 'p'), ('v2.10.3', 'mon-bucket', 'jeton')], ids=['influxdb_1_8', 'influxdb_2_x'])
async def test_influxdb_relit_series_et_globales(serveur, version, database, password):
    serveur[0]['handler'] = emulateur_influx(version)
    resultat = await exporteur(database=database, username='u', password=password).read_metrics(['11111111111111'])
    assert resultat['success'] is True
    assert resultat.get('target') == 'influxdb'
    verifier_enveloppe(resultat)
    metrics = resultat['metrics']
    conso = [m for m in metrics if m['name'] == 'electricity_consumption_value_kwh']
    assert len(conso) == 1
    assert conso[0]['pdl'] == '11111111111111' and conso[0]['value'] == 1.5
    assert datetime.fromisoformat(conso[0]['timestamp'].replace('Z', '+00:00')).date().isoformat() == '2026-12-12'
    assert conso[0]['category'] == 'Consommation'
    assert conso[0]['tags'] == {'usage_point_id': '11111111111111', 'granularity': 'daily'}
    assert not any(m['name'].endswith('_value_wh') or m['pdl'] == '22222222222222' for m in metrics)
    assert {'tempo_color_color_value', 'ecowatt_level'} <= {m['name'] for m in metrics}
    assert {m['category'] for m in metrics if m['name'] == 'ecowatt_level'} == {'EcoWatt'}
    assert len({(m['name'], tuple(sorted(m['tags'].items()))) for m in metrics}) == len(metrics)
    requetes = [r for r in serveur[1] if r.url.path == '/query']
    assert requetes
    auth = 'Basic ' + base64.b64encode(f'u:{password}'.encode()).decode()
    assert all(parametres(r).get('db') == database and r.headers.get('authorization') == auth for r in requetes)


async def test_influxdb_bucket_inconnu_signale_erreur(serveur):
    serveur[0]['handler'] = emulateur_influx('v2.10.3', erreur='database not found: nope')
    resultat = await exporteur(database='nope').read_metrics(['11111111111111'])
    assert resultat['success'] is False
    assert resultat['metrics'] == []
    assert any('database not found' in e for e in resultat['errors'])
    assert 'nope' in resultat['message']
    verifier_enveloppe(resultat)


async def test_influxdb_401_explique_le_jeton(serveur):
    serveur[0]['handler'] = emulateur_influx('1.8.10', erreur='unauthorized access', statut=401)
    resultat = await exporteur().read_metrics([])
    assert resultat['success'] is False
    assert 'jeton' in resultat['message'].lower() and '401' in resultat['message']
    verifier_enveloppe(resultat)


async def test_victoriametrics_401_explique_les_identifiants(serveur):
    serveur[0]['handler'] = lambda request: httpx.Response(401)
    resultat = await exporteur().read_metrics([])
    assert resultat['success'] is False
    assert 'identifiants' in resultat['message'].lower()
    verifier_enveloppe(resultat)


async def test_cible_injoignable_ne_leve_pas(serveur):
    def handler(request):
        raise httpx.ConnectError('connexion impossible', request=request)
    serveur[0]['handler'] = handler
    resultat = await exporteur().read_metrics([])
    assert resultat['success'] is False
    assert resultat['metrics'] == [] and resultat['errors']
    verifier_enveloppe(resultat)


@pytest.mark.parametrize(('statut', 'contenu'), [(200, '<!doctype html>'), (404, 'not found')], ids=['html', '404'])
async def test_listage_illisible_sans_entete_echoue(serveur, statut, contenu):
    serveur[0]['handler'] = lambda r: httpx.Response(statut, text=contenu) if r.url.path.endswith('/values') else httpx.Response(404)
    resultat = await exporteur().read_metrics([])
    assert resultat['success'] is False
    assert resultat['errors']
    verifier_enveloppe(resultat)


async def test_vminsert_indique_vmselect(serveur):
    serveur[0]['handler'] = lambda r: httpx.Response(400, text='unsupported path')
    resultat = await exporteur(url='http://vminsert:8480/insert/0/influx').read_metrics([])
    assert resultat['success'] is False
    assert 'vmselect' in resultat['message'].lower()
    verifier_enveloppe(resultat)


def influx_base_sans_mesure(erreur_select=None):
    """Comportement réel (1.8.10, 2.10.3) : SHOW MEASUREMENTS d'une base inconnue est vide, sans erreur."""
    headers = {"X-Influxdb-Version": "1.8.10"}

    def handler(request):
        if request.url.path != '/query':
            return httpx.Response(404, text='not found', headers=headers)
        q = parametres(request).get('q', '')
        if re.match(r'^\s*SHOW\s+MEASUREMENTS', q, re.I) or not erreur_select:
            return httpx.Response(200, json={"results": [{"statement_id": 0}]}, headers=headers)
        return httpx.Response(200, json={"results": [{"statement_id": 0, "error": erreur_select}]}, headers=headers)
    return handler


async def test_influxdb_base_inconnue_show_vide_signale_erreur(serveur):
    serveur[0]['handler'] = influx_base_sans_mesure('database not found: nope')
    resultat = await exporteur(database='nope').read_metrics(['11111111111111'])
    assert resultat['success'] is False
    assert 'nope' in resultat['message']
    verifier_enveloppe(resultat)


async def test_influxdb_base_vide_reussit_a_zero(serveur):
    serveur[0]['handler'] = influx_base_sans_mesure()
    resultat = await exporteur().read_metrics(['11111111111111'])
    assert resultat['success'] is True
    assert resultat['metrics'] == [] and resultat['errors'] == []
    assert resultat['target'] == 'influxdb'


class FakeSession:
    async def execute(self, stmt):
        config = SimpleNamespace(name='Influx', export_type=ExportType.VICTORIAMETRICS, config={'url': 'http://influxdb:8086', 'database': 'bucket'}, usage_point_ids=['11111111111111'])
        return SimpleNamespace(scalar_one_or_none=lambda: config, all=lambda: [('11111111111111',)])


async def test_route_transmet_echec_de_relecture(serveur):
    serveur[0]['handler'] = lambda r: httpx.Response(200, text='<!doctype html>') if r.url.path.endswith('/values') else httpx.Response(404)
    resultat = await read_export_metrics('config-id', FakeSession())
    assert resultat['success'] is True
    assert resultat['data']['success'] is False
    assert resultat['data']['message']


async def test_route_capture_erreur_initialisation(monkeypatch):
    def echouer(self, config):
        raise RuntimeError('initialisation impossible')
    monkeypatch.setattr(VictoriaMetricsExporter, '__init__', echouer)
    resultat = await read_export_metrics('config-id', FakeSession())
    assert resultat['success'] is True
    assert resultat['data']['success'] is False
    assert resultat['data']['message']


# ----- Revue croisée Codex rv-yq76hld6 -----

@pytest.mark.parametrize('pdls', [[], ['../*']], ids=['liste_vide', 'pdl_ecarte'])
async def test_influxdb_filtre_pdl_vide_ne_rend_aucun_pdl(serveur, pdls):
    """Liste vide ou PDL écartés : jamais les séries de tous les PDL de la base."""
    serveur[0]['handler'] = emulateur_influx('1.8.10')
    resultat = await exporteur(username='u', password='p').read_metrics(pdls)
    assert resultat['success'] is True
    assert not any(m['pdl'] for m in resultat['metrics'])
    assert not any(m['name'].startswith('electricity_') for m in resultat['metrics'])
    assert 'tempo_color_color_value' in {m['name'] for m in resultat['metrics']}
    assert not any('electricity_consumption' in parametres(r).get('q', '') and 'SELECT' in parametres(r).get('q', '')
                   for r in serveur[1] if r.url.path == '/query')


async def test_victoriametrics_filtre_pdl_vide_ne_rend_aucun_pdl(serveur):
    def handler(request):
        if request.url.path.endswith('/api/v1/label/__name__/values'):
            return httpx.Response(200, json={"status": "success", "data": ["electricity_consumption_value_kwh", "tempo_color_color_value"]})
        return httpx.Response(200, json={"status": "success", "data": {"result": [
            {"metric": {"__name__": request.url.params['query']}, "value": [1765497600, "1"]}]}})
    serveur[0]['handler'] = handler
    resultat = await exporteur(url='http://vm:8428').read_metrics([])
    assert resultat['success'] is True
    requetes = [r.url.params.get('query') for r in serveur[1] if r.url.path == '/api/v1/query']
    # Contrat MED-259 : valeurs encadrées par deux lectures d'horodatages
    assert requetes == [
        'tlast_over_time(tempo_color_color_value[10950d])',
        'last_over_time(tempo_color_color_value[10950d])',
        'tlast_over_time(tempo_color_color_value[10950d])',
    ]


@pytest.mark.parametrize('contenu', [{}, {"results": []}, {"results": [None]}], ids=['objet_vide', 'results_vide', 'results_null'])
async def test_influxdb_reponse_sans_resultat_echoue(serveur, contenu):
    """Réponse 200 JSON sans résultat : pas une base vide (échec silencieux)."""
    headers = {"X-Influxdb-Version": "1.8.10"}

    def handler(request):
        if request.url.path == '/query':
            return httpx.Response(200, json=contenu, headers=headers)
        return httpx.Response(404, headers=headers)
    serveur[0]['handler'] = handler
    resultat = await exporteur().read_metrics(['11111111111111'])
    assert resultat['success'] is False
    assert 'sans résultat' in resultat['message']
    verifier_enveloppe(resultat)
