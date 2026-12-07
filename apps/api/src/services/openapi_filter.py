"""Spec OpenAPI filtrée selon l'appelant (MED-163).

La doc ne montre que les opérations dont TOUTES les gardes laissent passer l'appelant, décidées par
`can_access`, la fonction qu'appellent les gardes elles-mêmes. Aucun classement par tag ou préfixe.
"""

import copy
from typing import Any

import fastapi.routing
from fastapi import FastAPI, HTTPException, Request
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..middleware.access import ANONYMOUS, Principal, can_access, requirements_of
from ..middleware.auth import bearer_scheme, get_current_user, oauth2_scheme
from ..models import Role, User

HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
SCHEMAS_PREFIX = "#/components/schemas/"


async def resolve_principal(request: Request, db: AsyncSession) -> Principal:
    """Appelant de la requête, résolu comme le ferait `get_current_user` (cookie > Bearer > OAuth2,
    utilisateur local en mode client), sinon anonyme. Jamais d'erreur : la doc reste lisible."""
    try:
        user = await get_current_user(request, await oauth2_scheme(request), await bearer_scheme(request), db)
    except HTTPException:
        return ANONYMOUS
    result = await db.execute(
        select(User).where(User.id == user.id).options(selectinload(User.role).selectinload(Role.permissions))
    )
    loaded = result.scalar_one_or_none()
    if loaded is None:
        return Principal.from_user(user)
    return Principal.from_user(loaded, loaded.role.permissions if loaded.role else None)


def documented_routes(app: FastAPI) -> list[Any]:
    """Routes documentées, parcourues comme le fait `get_openapi` de la version de FastAPI installée.

    Depuis FastAPI 0.165, `app.routes` garde chaque routeur inclus en un `_IncludedRouter` : seul
    `iter_route_contexts` en déplie les routes, en `RouteContext` dont le `dependant` combine les
    dépendances du routeur et celles de la route (c'est lui qu'il faut juger). Avant (0.118, verrou
    du dépôt), les routes sont déjà aplaties dans `app.routes`. Chaque élément rendu expose
    `path_format`, `methods`, `dependant` et `include_in_schema`.
    """
    iter_route_contexts = getattr(fastapi.routing, "iter_route_contexts", None)
    if iter_route_contexts is None:
        candidates: list[Any] = [route for route in app.routes if isinstance(route, APIRoute)]
    else:
        candidates = [ctx for ctx in iter_route_contexts(app.routes) if isinstance(ctx.original_route, APIRoute)]
    return [route for route in candidates if route.include_in_schema]


def _visible_operations(app: FastAPI, principal: Principal) -> dict[tuple[str, str], bool]:
    visible: dict[tuple[str, str], bool] = {}
    for route in documented_routes(app):
        allowed = all(can_access(principal, req) for req in requirements_of(route.dependant))
        for method in route.methods:
            # Première route enregistrée = celle que le routage sert
            visible.setdefault((route.path_format, method.lower()), allowed)
    return visible


def _refs(node: Any) -> set[str]:
    found: set[str] = set()
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if key == "$ref" and isinstance(value, str):
                    found.add(value)
                else:
                    stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)
    return found


def _prune_schemas(spec: dict[str, Any]) -> None:
    """Ne garder que les schémas atteignables (fermeture des `$ref`) depuis le reste de la spec."""
    components = spec.get("components")
    if not isinstance(components, dict) or "schemas" not in components:
        return
    schemas: dict[str, Any] = components["schemas"]
    roots = {key: value for key, value in spec.items() if key != "components"}
    roots["components"] = {key: value for key, value in components.items() if key != "schemas"}
    pending = [ref for ref in _refs(roots) if ref.startswith(SCHEMAS_PREFIX)]
    kept: set[str] = set()
    while pending:
        name = pending.pop()[len(SCHEMAS_PREFIX):].replace("~1", "/").replace("~0", "~")
        if name in kept or name not in schemas:
            continue
        kept.add(name)
        pending.extend(ref for ref in _refs(schemas[name]) if ref.startswith(SCHEMAS_PREFIX))
    components["schemas"] = {name: schema for name, schema in schemas.items() if name in kept}
    if not components["schemas"]:
        del components["schemas"]
    if not components:
        del spec["components"]


def filtered_openapi(app: FastAPI, principal: Principal) -> dict[str, Any]:
    """Copie de `app.openapi()` réduite aux opérations accessibles à `principal`.

    Jamais de mutation de `app.openapi_schema` (cache partagé par tous les appelants).
    """
    spec: dict[str, Any] = copy.deepcopy(app.openapi())
    visible = _visible_operations(app, principal)
    paths: dict[str, Any] = spec.get("paths", {})
    for path in list(paths):
        item = paths[path]
        for method in [m for m in item if m in HTTP_METHODS]:
            # Opération sans route connue : cachée (échec fermé)
            if not visible.get((path, method), False):
                del item[method]
        if not any(m in HTTP_METHODS for m in item):
            del paths[path]
    _prune_schemas(spec)
    return spec
