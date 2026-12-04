"""Décision d'accès partagée par les gardes et par la documentation filtrée (MED-163).

Chaque garde (`require_admin`, `require_admin_flag`, `require_permission`, `require_action`,
`require_not_demo`) déclare son exigence dans un registre, puis tranche par `can_access`. Le filtre
OpenAPI relit ces exigences dans l'arbre de dépendances des routes et appelle la MÊME fonction : la
doc ne peut donc pas montrer une route que la garde refuserait (403), ni l'inverse.

Les règles sont reproduites telles quelles, bizarreries comprises (ex. `require_permission("users.edit")`
compare à `perm.resource`, qu'aucune permission semée ne porte) : les corriger est hors périmètre.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from fastapi.dependencies.models import Dependant

from ..config import settings

# Demo account email constant (réexporté par middleware.auth)
DEMO_EMAIL = "demo@myelectricaldata.fr"

RequirementKind = Literal["admin", "admin_flag", "permission", "action", "not_demo"]


@dataclass(frozen=True)
class Requirement:
    """Exigence d'une garde : `admin` (ADMIN_EMAILS), `admin_flag` (colonne user.is_admin),
    `permission` (ressource d'une permission du rôle), `action` (permission `admin.<res>.<action>`),
    `not_demo` (pas le compte de démonstration)."""

    kind: RequirementKind
    resource: str | None = None
    action: str | None = None


@dataclass(frozen=True)
class Principal:
    """Ce que les gardes savent de l'appelant, détaché de l'ORM (pas de lazy load en async)."""

    email: str | None = None
    is_admin_flag: bool = False
    has_role: bool = False
    perm_resources: frozenset[str] = frozenset()
    perm_names: frozenset[str] = frozenset()

    @classmethod
    def from_user(cls, user: Any, permissions: Iterable[Any] | None = None) -> Principal:
        """`permissions` : celles du rôle DÉJÀ chargées, `None` = pas de rôle (ou non chargé)."""
        perms = list(permissions) if permissions is not None else []
        return cls(
            email=user.email,
            is_admin_flag=bool(user.is_admin),
            has_role=permissions is not None,
            perm_resources=frozenset(p.resource for p in perms),
            perm_names=frozenset(p.name for p in perms),
        )


ANONYMOUS = Principal()


def _is_admin_email(principal: Principal) -> bool:
    return bool(principal.email) and settings.is_admin(principal.email or "")


def can_access(principal: Principal, requirement: Requirement) -> bool:
    """Vrai si la garde qui porte `requirement` laisse passer `principal`."""
    kind = requirement.kind
    if kind == "admin":
        return _is_admin_email(principal)
    if kind == "admin_flag":
        return principal.is_admin_flag
    if kind == "not_demo":
        return principal.email != DEMO_EMAIL
    # permission / action : ADMIN_EMAILS a tout, sinon il faut un rôle qui porte la permission
    if _is_admin_email(principal):
        return True
    if not principal.has_role:
        return False
    if kind == "permission":
        return requirement.resource in principal.perm_resources
    return f"admin.{requirement.resource}.{requirement.action}" in principal.perm_names


# Registre des gardes : id(callable) -> (callable gardé en vie, exigence)
_GUARDS: dict[int, tuple[Callable[..., Any], Requirement]] = {}

F = TypeVar("F", bound=Callable[..., Any])


def guard(requirement: Requirement) -> Callable[[F], F]:
    """Déclare `func` comme garde portant `requirement` (lu par le filtre OpenAPI)."""

    def register(func: F) -> F:
        _GUARDS[id(func)] = (func, requirement)
        return func

    return register


def requirement_of(call: Any) -> Requirement | None:
    entry = _GUARDS.get(id(call))
    return entry[1] if entry is not None and entry[0] is call else None


def requirements_of(dependant: Dependant) -> list[Requirement]:
    """Exigences de toutes les gardes de l'arbre de dépendances (routeur et sous-dépendances compris)."""
    found: list[Requirement] = []
    stack = list(dependant.dependencies)
    while stack:
        dep = stack.pop()
        req = requirement_of(dep.call)
        if req is not None:
            found.append(req)
        stack.extend(dep.dependencies)
    return found
