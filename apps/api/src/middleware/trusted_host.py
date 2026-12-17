"""Contrôle de l'en-tête Host, sauf pour la sonde de santé /ping"""

import re
from collections.abc import Sequence

from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

HEALTH_PATHS = frozenset({"/ping"})

# Nom de domaine pleinement qualifié écrit avec son point final (« www.example.fr. »), port facultatif.
# Chaque label doit être non vide : « . » ou « ..example.fr. » restent tels quels, donc refusés.
_FQDN_WITH_TRAILING_DOT = re.compile(r"(?P<host>[^.:\[\]]+(?:\.[^.:\[\]]+)*)\.(?P<port>:\d+)?")


def strip_trailing_dot(host_header: str) -> str:
    """Return the Host header without the trailing dot of an absolute domain name (MED-252, #283).

    `www.example.fr.` and `www.example.fr` are the same name in DNS: browsers keep the dot
    in the Host header, so the allowed host list would refuse it. IPv6 literals and malformed
    values are returned unchanged and left to TrustedHostMiddleware.
    """
    match = _FQDN_WITH_TRAILING_DOT.fullmatch(host_header)
    if match is None:
        return host_header
    return match["host"] + (match["port"] or "")


def _normalize_host(scope: Scope) -> Scope:
    headers = scope.get("headers") or []
    changed = False
    new_headers = []
    for name, value in headers:
        if name == b"host":
            normalized = strip_trailing_dot(value.decode("latin-1")).encode("latin-1")
            changed = changed or normalized != value
            value = normalized
        new_headers.append((name, value))
    if not changed:
        return scope
    return {**scope, "headers": new_headers}


class TrustedHostExceptHealthMiddleware(TrustedHostMiddleware):
    """Host header check, except for /ping: Docker and Kubernetes probes reach it by localhost or the pod IP.

    An absolute domain name (trailing dot) is checked, and seen by the application, without its dot.
    Allowed host patterns get the same treatment, so `med.lan.` or `*.lan.` in ALLOWED_HOSTS still match.
    """

    def __init__(self, app: ASGIApp, allowed_hosts: Sequence[str] | None = None, www_redirect: bool = True) -> None:
        super().__init__(app, allowed_hosts=allowed_hosts, www_redirect=www_redirect)
        self.allowed_hosts = [strip_trailing_dot(pattern) for pattern in self.allowed_hosts]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] in HEALTH_PATHS:
            await self.app(scope, receive, send)
            return
        if scope["type"] in ("http", "websocket"):
            scope = _normalize_host(scope)
        await super().__call__(scope, receive, send)
