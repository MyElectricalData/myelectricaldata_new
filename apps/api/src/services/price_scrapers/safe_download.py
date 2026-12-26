"""Seul point de téléchargement des grilles tarifaires (MED-283)

Les adresses viennent de l'écran d'administration. Sans contrôle, le serveur irait chercher n'importe quelle adresse
de son réseau interne. Ici, chaque saut est résolu une fois, refusé si une seule de ses IP n'est pas publique, puis la
connexion se fait à l'IP contrôlée : un nom qui change d'IP entre le contrôle et la connexion n'y change rien.
"""
import asyncio
import ipaddress
import socket
from urllib.parse import SplitResult, urljoin, urlsplit

import httpx

MAX_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 5
TOTAL_TIMEOUT = 60  # Secondes, tous sauts compris : le délai de httpx ne borne que chaque lecture
REDIRECTS = frozenset({301, 302, 303, 307, 308})
USER_AGENT = "Mozilla/5.0 (compatible; MyElectricalData)"

IPV6_PUBLIC = ipaddress.IPv6Network("2000::/3")
# Adresses IPv6 qui en transportent une IPv4, donc peut-être une adresse interne : Teredo et 6to4
IPV6_TUNNELS = (ipaddress.IPv6Network("2001::/32"), ipaddress.IPv6Network("2002::/16"))


class AdresseRefuseeError(Exception):
    """Adresse que le serveur ne doit pas contacter ; le message ne cite jamais l'IP trouvée."""


class DocumentIndisponibleError(Exception):
    """Le site ne rend pas le document : statut, délai, taille ou connexion."""


def new_client() -> httpx.AsyncClient:
    """Client d'un seul saut : httpx garde ses connexions par IP, deux sites d'une même IP les partageraient."""
    return httpx.AsyncClient(timeout=30.0, follow_redirects=False, trust_env=False)


async def resolve(host: str, port: int) -> list[str]:
    """Toutes les IP d'un hôte"""
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(address[0]) for *_, address in found]


def _is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and (ip not in IPV6_PUBLIC or any(ip in net for net in IPV6_TUNNELS)):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _split(url: object) -> tuple[SplitResult, str, int]:
    """URL découpée, hôte et port ; refus sans aucune résolution si elle n'est pas une adresse web simple"""
    if not isinstance(url, str):
        raise AdresseRefuseeError("Adresse illisible")
    try:
        parts = urlsplit(url.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        raise AdresseRefuseeError("Adresse illisible") from None
    if parts.scheme not in ("http", "https") or not host:
        raise AdresseRefuseeError("L'adresse doit commencer par http:// ou https:// et nommer un site")
    if parts.username is not None or parts.password is not None:
        raise AdresseRefuseeError("L'adresse ne doit pas contenir d'identifiants")
    return parts, host, port or (443 if parts.scheme == "https" else 80)


async def check_url(url: object) -> str:
    """
    IP publique à laquelle se connecter pour lire cette adresse

    Raises:
        AdresseRefuseeError: If the URL is not a plain web address, or if any of its IPs is not public
    """
    _, host, port = _split(url)
    try:
        addresses = await resolve(host, port)
    except (OSError, UnicodeError):
        raise AdresseRefuseeError(f"Site introuvable : {host}") from None
    if not addresses or not all(map(_is_public, addresses)):
        raise AdresseRefuseeError(f"Adresse interne ou réservée refusée : {host}")
    # IPv4 d'abord : la connexion vise une seule IP, sans repli si le serveur n'a pas de route IPv6
    return next((address for address in addresses if ":" not in address), addresses[0])


async def _get(url: str) -> tuple[int, str | None, bytes]:
    """Statut, redirection éventuelle et contenu (statut 200 seulement) d'un seul saut"""
    address = await check_url(url)
    _, host, _ = _split(url)
    logical = httpx.URL(url.strip())
    async with new_client() as client, client.stream(
        "GET",
        logical.copy_with(host=address),
        # Sans compression : une réponse compressée déborderait MAX_BYTES avant d'être mesurée
        headers={"Host": logical.netloc.decode("ascii"), "User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
        extensions={"sni_hostname": logical.raw_host.decode("ascii") or host},
    ) as response:
        if response.status_code != 200:
            return response.status_code, response.headers.get("Location"), b""
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise DocumentIndisponibleError("réponse compressée")
        content = bytearray()
        async for chunk in response.aiter_bytes():
            if len(content) + len(chunk) > MAX_BYTES:
                raise DocumentIndisponibleError("document trop volumineux")
            content += chunk
        return 200, None, bytes(content)


async def download(url: str) -> bytes:
    """
    Contenu d'un document public, redirections suivies et contrôlées une à une

    Raises:
        AdresseRefuseeError: If the URL, or a redirection, must not be contacted
        DocumentIndisponibleError: If the site does not return the document
    """
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT):
            for _ in range(MAX_REDIRECTS + 1):
                status, location, content = await _get(url)
                if status == 200:
                    return content
                if status not in REDIRECTS or not location:
                    raise DocumentIndisponibleError(f"HTTP {status}")
                url = urljoin(url, location)
    except TimeoutError:
        raise DocumentIndisponibleError("délai dépassé") from None
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise DocumentIndisponibleError("site injoignable") from error
    raise DocumentIndisponibleError("trop de redirections")
