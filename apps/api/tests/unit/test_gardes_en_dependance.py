"""Les gardes doivent s'exécuter avant les handlers et leur validation."""

import pytest

from src.config import settings
from tests.unit._openapi_profils import (
    METHODES, chemin_reel, contexte, entetes, handlers_remplaces, routes_documentees,
)

pytestmark = pytest.mark.skipif(settings.CLIENT_MODE, reason="Routes du mode serveur nécessaires")


@pytest.mark.parametrize('profil', ['user', 'visitor', 'moderator', 'admin_email', 'admin_column', 'role_admin'])
async def test_controles_de_colonne_sont_des_dependances(contexte, profil):
    client, tokens, _ = contexte
    routes = [(m, route.path) for route in routes_documentees()
              if route.path.startswith('/admin/roles') or route.path == '/admin/cache/ecowatt/refresh'
              for m in route.methods if m.lower() in METHODES]
    assert len(routes) == 9
    with handlers_remplaces():
        for methode, chemin in routes:
            r = await client.request(methode, chemin_reel(chemin), headers=entetes(tokens, profil))
            if profil == 'admin_column':
                assert r.status_code in (418, 422), (methode, chemin, r.text)
            else:
                assert r.status_code == 403, (methode, chemin, r.text)
                assert r.json()['detail'] == 'Admin access required'


@pytest.mark.parametrize(('profil', 'methode', 'chemin', 'detail'), [
    ('moderator', 'DELETE', '/admin/cache/clear-all', 'Admin access required'),
    ('user', 'GET', '/admin/users', 'Access denied: users permission required'),
    ('role_admin', 'POST', '/admin/users', 'Access denied: users.edit permission required'),
    ('moderator', 'POST', '/tempo/refresh', 'Access denied: tempo.refresh permission required'),
    ('demo', 'POST', '/pdl', 'Le compte de démonstration est en lecture seule'),
])
async def test_temoin_gardes_existantes(contexte, profil, methode, chemin, detail):
    """Témoin : les quatre familles de gardes existantes refusent toujours les mêmes profils."""
    client, tokens, _ = contexte
    with handlers_remplaces():
        r = await client.request(methode, chemin, headers=entetes(tokens, profil))
    assert r.status_code == 403
    assert r.json()['detail'] == detail
