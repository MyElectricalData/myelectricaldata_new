"""Visibilité de la documentation selon les gardes réellement exécutées."""

import copy
from unittest.mock import AsyncMock

import pytest

from src.config import settings
from src.main import app
from src.services import client_auth
from tests.unit._openapi_profils import (
    METHODES, PROFILS, chemin_reel, contexte, entetes, handlers_remplaces,
    operations, routes_documentees, spec_pour,
)

pytestmark = pytest.mark.skipif(settings.CLIENT_MODE, reason="Routes du mode serveur nécessaires")


@pytest.mark.parametrize("profil", ("anonymous", *PROFILS))
async def test_spec_correspond_aux_gardes(contexte, profil):
    """L'oracle exécute les dépendances, mais jamais les handlers."""
    client, tokens, _ = contexte
    attendu = set()
    avec_jeton = "user" if profil == "anonymous" else profil
    with handlers_remplaces():
        for route in routes_documentees():
            for methode in route.methods:
                if methode.lower() not in METHODES:
                    continue
                reponse = await client.request(methode, chemin_reel(route.path), headers=entetes(tokens, avec_jeton))
                assert reponse.status_code in (401, 403, 418, 422), (methode, route.path, reponse.status_code)
                if reponse.status_code not in (401, 403):
                    attendu.add((methode, route.path))
    assert operations(await spec_pour(contexte, profil)) == attendu


async def test_attentes_explicites_des_profils(contexte):
    vues = {p: operations(await spec_pour(contexte, p)) for p in ("anonymous", *PROFILS)}
    complet = operations(app.openapi())
    controles_colonne = {(m, r.path) for r in routes_documentees()
                         if r.path.startswith('/admin/roles') or r.path == '/admin/cache/ecowatt/refresh'
                         for m in r.methods if m.lower() in METHODES}
    assert len(controles_colonne) == 9
    assert len(vues['admin_email']) >= 100
    for p in ('anonymous', 'user', 'visitor', 'demo'):
        assert not any(path.startswith('/admin') for _, path in vues[p]), p
    assert vues['anonymous'] == vues['user']
    assert vues['demo'] < vues['user']
    assert ('POST', '/pdl') in vues['user'] - vues['demo']
    exemples = {('GET', '/admin/users'), ('GET', '/energy/contributions/pending'),
                ('GET', '/admin/offers'), ('GET', '/admin/logs'), ('GET', '/admin/stats')}
    assert exemples <= vues['moderator']
    assert ('DELETE', '/admin/cache/clear-all') not in vues['moderator']
    assert ('POST', '/tempo/refresh') not in vues['moderator']
    assert not controles_colonne & vues['moderator']
    assert vues['admin_email'] == complet - controles_colonne
    assert controles_colonne <= vues['admin_column']
    assert ('DELETE', '/admin/cache/clear-all') not in vues['admin_column']
    assert ('POST', '/tempo/refresh') not in vues['admin_column']


async def test_entetes_et_pages_de_documentation(contexte):
    client, tokens, _ = contexte
    r = await client.get('/openapi.json', headers=entetes(tokens, 'user'))
    assert r.status_code == 200
    for path in ('/docs', '/redoc'):
        page = await client.get(path)
        assert page.status_code == 200
        assert '/api/openapi.json' in page.text


async def test_cache_control_prive(contexte):
    client, tokens, _ = contexte
    r = await client.get('/openapi.json', headers=entetes(tokens, 'user'))
    assert r.status_code == 200
    assert {'private', 'no-store'} <= {v.strip().lower() for v in r.headers.get('cache-control', '').split(',')}


async def test_cookie_et_priorite_sur_bearer(contexte):
    client, tokens, _ = contexte
    attendu = operations(await spec_pour(contexte, 'moderator'))
    r = await client.get('/openapi.json', headers=entetes(tokens, 'user'), cookies={'access_token': tokens['moderator']})
    assert r.status_code == 200
    assert operations(r.json()) == attendu
    assert ('GET', '/admin/users') in attendu
    assert ('DELETE', '/admin/cache/clear-all') not in attendu


async def test_tag_admin_ne_determine_pas_la_visibilite(contexte):
    spec = await spec_pour(contexte, 'moderator')
    complet = app.openapi()
    visible = ('/admin/logs', 'get')
    cache = ('/admin/cache/clear-all', 'delete')
    for chemin, methode in (visible, cache):
        assert 'Admin' in complet['paths'][chemin][methode]['tags']
    assert visible[1] in spec['paths'].get(visible[0], {})
    assert cache[1] not in spec['paths'].get(cache[0], {})


async def test_cache_openapi_non_modifie(contexte):
    complet = copy.deepcopy(app.openapi())
    anonyme = await spec_pour(contexte, 'anonymous')
    admin = await spec_pour(contexte, 'admin_email')
    encore = await spec_pour(contexte, 'anonymous')
    assert anonyme == encore
    assert operations(anonyme) < operations(admin)
    assert app.openapi() == complet


def refs(objet):
    if isinstance(objet, dict):
        for cle, valeur in objet.items():
            if cle == '$ref':
                yield valeur
            else:
                yield from refs(valeur)
    elif isinstance(objet, list):
        for valeur in objet:
            yield from refs(valeur)


@pytest.mark.parametrize('profil', ['anonymous', 'moderator', 'admin_email'])
async def test_references_resolues_et_schemas_atteignables(contexte, profil):
    spec = await spec_pour(contexte, profil)
    for ref in refs(spec):
        assert ref.startswith('#/'), ref
        cible = spec
        for segment in ref[2:].split('/'):
            cible = cible[segment.replace('~1', '/').replace('~0', '~')]
    schemas = spec.get('components', {}).get('schemas', {})
    a_visiter = list(refs(spec['paths']))
    visites = set()
    while a_visiter:
        ref = a_visiter.pop()
        prefixe = '#/components/schemas/'
        if ref.startswith(prefixe):
            nom = ref[len(prefixe):].replace('~1', '/').replace('~0', '~')
            if nom not in visites:
                visites.add(nom)
                a_visiter.extend(refs(schemas[nom]))
    assert set(schemas) == visites


@pytest.mark.parametrize('profil', ['user', 'moderator', 'admin_column'])
async def test_mode_client_sans_jeton_utilise_le_profil_local(contexte, monkeypatch, profil):
    client, _, users = contexte
    attendu = operations(await spec_pour(contexte, profil))
    monkeypatch.setattr(settings, 'SERVER_MODE', False)
    monkeypatch.setattr(client_auth, 'get_or_create_local_user', AsyncMock(return_value=users[profil]))
    r = await client.get('/openapi.json')
    assert r.status_code == 200
    assert operations(r.json()) == attendu
    if profil == 'user':
        assert ('GET', '/admin/users') not in operations(r.json())
    elif profil == 'moderator':
        assert ('GET', '/admin/users') in operations(r.json())
        assert ('DELETE', '/admin/cache/clear-all') not in operations(r.json())
    else:
        assert ('GET', '/admin/roles') in operations(r.json())
        assert ('GET', '/admin/users') not in operations(r.json())


def test_toute_route_admin_porte_une_exigence_reconnue():
    """Filet : une route d'administration sans garde introspectable serait montrée à tous (MED-163)."""
    from src.middleware.access import requirements_of
    sans_exigence = [(sorted(r.methods), r.path) for r in routes_documentees()
                     if r.path.startswith('/admin') and not requirements_of(r.dependant)]
    assert not sans_exigence


async def test_metadonnees_de_la_spec_intactes(contexte):
    complet = app.openapi()
    for profil in ('anonymous', 'admin_email'):
        spec = await spec_pour(contexte, profil)
        for cle in ('openapi', 'info', 'servers'):
            assert spec.get(cle) == complet.get(cle), (profil, cle)
        assert spec['components']['securitySchemes'] == complet['components']['securitySchemes']


def test_chaque_operation_documentee_est_jugee_par_le_filtre():
    """Correctif FastAPI 0.165.1 (MED-163) : les routeurs inclus restent des `_IncludedRouter` dans
    `app.routes`. Toute opération de la spec complète doit être vue par le filtre (sinon elle tombe
    dans l'échec fermé et disparaît de la doc de tous), et les helpers de test doivent voir les mêmes
    routes, faute de quoi la cohérence spec / gardes se vérifie à vide."""
    from src.middleware.access import ANONYMOUS
    from src.services.openapi_filter import _visible_operations
    attendues = {(m.lower(), chemin) for chemin, item in app.openapi()["paths"].items()
                 for m in item if m.lower() in METHODES | {"head", "options"}}
    jugees = set((m, chemin) for chemin, m in _visible_operations(app, ANONYMOUS))
    assert attendues - jugees == set()
    vues_par_les_tests = {(m.lower(), r.path_format) for r in routes_documentees() for m in r.methods}
    assert vues_par_les_tests == attendues
    assert len(attendues) > 100
