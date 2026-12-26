"""Validation des adresses, des téléchargements et du PUT fournisseur."""

import ast
import socket
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config import settings
from src.middleware.auth import get_current_user
from src.models import EnergyProvider, User
from src.models.database import get_db
from src.routers import energy_offers
from src.services.price_update_service import PriceUpdateService

IP = "93.184.215.14"
IPV6 = "2606:2800:21f:cb07:6820:80da:af6b:8b2c"
URL = "https://grilles.test/tarif"
SCRAPERS = Path(__file__).resolve().parents[2] / "src/services/price_scrapers"


def module():
    from src.services.price_scrapers import safe_download

    return safe_download


def resoudre_par(monkeypatch, adresses):
    async def resolve(host, port):
        return adresses

    monkeypatch.setattr(module(), "resolve", resolve)


@pytest.mark.parametrize(
    "adresse",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],
)
async def test_adresse_refusee(monkeypatch, adresse):
    resoudre_par(monkeypatch, [adresse])
    with pytest.raises(module().AdresseRefuseeError) as refus:
        await module().check_url(URL)
    assert adresse not in str(refus.value)


async def test_reponse_mixte(monkeypatch):
    resoudre_par(monkeypatch, [IP, "10.0.0.5"])
    with pytest.raises(module().AdresseRefuseeError):
        await module().check_url(URL)


@pytest.mark.parametrize("adresse", [IP, IPV6])
async def test_adresse_publique(monkeypatch, adresse):
    resoudre_par(monkeypatch, [adresse])
    assert await module().check_url(URL) == adresse


@pytest.mark.parametrize(
    "url",
    [
        "ftp://grilles.test/pdf",
        "file:///etc/passwd",
        "gopher://grilles.test/pdf",
        "http:///tarif",
        "",
        "http://u:p@hote/",
        123,
    ],
)
async def test_refus_avant_resolution(monkeypatch, url):
    async def interdit(host, port):
        pytest.fail(f"Résolution inattendue de {host}")

    monkeypatch.setattr(module(), "resolve", interdit)
    with pytest.raises(module().AdresseRefuseeError):
        await module().check_url(url)


@pytest.mark.parametrize("url", ["http://127.1/", "http://2130706433/", "http://[::1]/", "http://localhost/"])
async def test_resolution_locale_reelle(url):
    with pytest.raises(module().AdresseRefuseeError):
        await module().check_url(url)


@pytest.mark.parametrize("erreur", [OSError, socket.gaierror])
async def test_nom_introuvable(monkeypatch, erreur):
    async def introuvable(host, port):
        raise erreur("Hôte inconnu")

    monkeypatch.setattr(module(), "resolve", introuvable)
    with pytest.raises(module().AdresseRefuseeError):
        await module().check_url(URL)


def transport(monkeypatch, servir):
    monkeypatch.setattr(module(), "new_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(servir)))


@pytest.mark.parametrize("destination", ["http://interne.test/secret", "file:///etc/passwd"])
async def test_saut_refuse_sans_connexion(monkeypatch, destination):
    demandes = []

    async def resoudre(host, port):
        return [IP] if host == "grilles.test" else ["10.0.0.5"]

    def servir(requete):
        demandes.append(requete)
        assert len(demandes) == 1, "Connexion au saut refusé"
        return httpx.Response(302, headers={"Location": destination})

    monkeypatch.setattr(module(), "resolve", resoudre)
    transport(monkeypatch, servir)
    with pytest.raises(module().AdresseRefuseeError):
        await module().download(URL)
    assert len(demandes) == 1


async def test_sauts_publics(monkeypatch):
    seconde_ip = "1.1.1.1"
    demandes = []

    async def resoudre(host, port):
        return [{"grilles.test": IP, "archives.test": seconde_ip}[host]]

    def servir(requete):
        demandes.append((requete.url.host, requete.headers["Host"], requete.url.path))
        if requete.url.path == "/tarif":
            return httpx.Response(301, headers={"Location": "archives"})
        if requete.url.path == "/archives":
            return httpx.Response(307, headers={"Location": "https://archives.test/grille"})
        return httpx.Response(200, content=b"PDF")

    monkeypatch.setattr(module(), "resolve", resoudre)
    transport(monkeypatch, servir)
    assert await module().download(URL) == b"PDF"
    assert demandes == [
        (IP, "grilles.test", "/tarif"),
        (IP, "grilles.test", "/archives"),
        (seconde_ip, "archives.test", "/grille"),
    ]


@pytest.mark.parametrize("sauts", [5, 6, None], ids=["cinq", "six", "boucle"])
async def test_limite_redirections(monkeypatch, sauts):
    demandes = []
    resoudre_par(monkeypatch, [IP])

    def servir(requete):
        demandes.append(requete.url.path)
        assert len(demandes) <= 6, demandes
        if sauts is not None and len(demandes) == sauts + 1:
            return httpx.Response(200, content=b"PDF")
        cible = URL if sauts is None else f"/saut-{len(demandes)}"
        return httpx.Response(302, headers={"Location": cible})

    transport(monkeypatch, servir)
    if sauts == 5:
        assert await module().download(URL) == b"PDF"
        assert len(demandes) == 6
    else:
        with pytest.raises((module().DocumentIndisponibleError, module().AdresseRefuseeError)):
            await module().download(URL)
        assert demandes


@pytest.mark.parametrize("statut", [204, 404, 503])
async def test_statut_final(monkeypatch, statut):
    resoudre_par(monkeypatch, [IP])
    transport(monkeypatch, lambda requete: httpx.Response(statut))
    with pytest.raises(module().DocumentIndisponibleError, match=str(statut)):
        await module().download(URL)


async def test_limite_de_contenu(monkeypatch):
    async def morceaux():
        yield b"1234"
        yield b"5"

    resoudre_par(monkeypatch, [IP])
    monkeypatch.setattr(module(), "MAX_BYTES", 4)
    transport(monkeypatch, lambda requete: httpx.Response(200, content=morceaux()))
    with pytest.raises(module().DocumentIndisponibleError):
        await module().download(URL)


async def test_connexion_a_adresse_controlee(monkeypatch):
    resolutions = []
    demandes = []

    async def resoudre(host, port):
        resolutions.append(host)
        return [IP] if len(resolutions) == 1 else ["127.0.0.1"]

    def servir(requete):
        demandes.append(requete)
        return httpx.Response(200, content=b"PDF")

    monkeypatch.setattr(module(), "resolve", resoudre)
    transport(monkeypatch, servir)
    assert await module().download(URL) == b"PDF"
    (requete,) = demandes
    assert requete.url.host == IP
    assert requete.headers["Host"] == "grilles.test"
    assert requete.extensions["sni_hostname"] == "grilles.test"


def test_imports_des_scrapers():
    interdits = ("httpx", "requests", "aiohttp", "urllib.request")
    fautes = []
    for fichier in sorted(SCRAPERS.glob("*_scraper.py")):
        for noeud in ast.walk(ast.parse(fichier.read_text(encoding="utf-8"))):
            if isinstance(noeud, ast.Import):
                noms = [alias.name for alias in noeud.names]
            elif isinstance(noeud, ast.ImportFrom) and not noeud.level:
                noms = [noeud.module, *(f"{noeud.module}.{a.name}" for a in noeud.names)]
            else:
                continue
            if any(nom == base or nom.startswith(base + ".") for nom in noms for base in interdits):
                fautes.append(f"{fichier.name}:{noeud.lineno}")
    assert not fautes, fautes


@pytest.fixture
async def fournisseur(monkeypatch):
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(moteur, expire_on_commit=False)
    try:
        async with moteur.begin() as conn:
            await conn.run_sync(EnergyProvider.__table__.create)
        async with sessions.begin() as db:
            ligne = EnergyProvider(
                name="Initial", website="https://initial.test", scraper_urls=["https://initial.test/pdf"]
            )
            db.add(ligne)
        app = FastAPI()
        app.include_router(energy_offers.router)

        async def connexion():
            async with sessions() as db:
                yield db

        app.dependency_overrides[get_db] = connexion
        admin = User(email="admin@example.test", is_admin=True)
        monkeypatch.setattr(settings, "ADMIN_EMAILS", admin.email)
        app.dependency_overrides[get_current_user] = lambda: admin
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, f"/energy/providers/{ligne.id}", sessions
    finally:
        await moteur.dispose()


async def photo(sessions):
    async with sessions() as db:
        return dict((await db.execute(select(EnergyProvider.__table__))).mappings().one())


@pytest.mark.parametrize("urls", [[f"https://{IP}/", "http://127.0.0.1/"], "https://example.test/", [42]])
async def test_put_refus_atomique(fournisseur, urls):
    client, chemin, sessions = fournisseur
    avant = await photo(sessions)
    reponse = await client.put(
        chemin, json={"name": "Modifié", "website": "https://nouveau.test", "scraper_urls": urls}
    )
    apres = await photo(sessions)
    corps = reponse.json()
    assert corps["success"] is False, corps
    assert corps["error"]["code"] == "INVALID_URL"
    assert apres == avant


@pytest.mark.parametrize("urls", [[f"https://{IP}/"], [], None])
async def test_put_accepte(fournisseur, urls):
    client, chemin, sessions = fournisseur
    reponse = await client.put(chemin, json={"scraper_urls": urls})
    assert reponse.status_code == 200, reponse.text
    assert reponse.json()["success"] is True, reponse.text
    assert (await photo(sessions))["scraper_urls"] == urls


async def test_put_adresses_par_defaut_non_figees(fournisseur, monkeypatch):
    """L'écran préremplit les adresses par défaut : les réenregistrer ne doit pas les figer en base."""
    client, chemin, sessions = fournisseur
    resoudre_par(monkeypatch, [IP])
    defaut = PriceUpdateService.get_default_scraper_urls("Alterna")
    reponse = await client.put(chemin, json={"name": "Alterna", "scraper_urls": defaut})
    assert reponse.json()["success"] is True, reponse.text
    assert (await photo(sessions))["scraper_urls"] is None


async def test_un_client_neuf_par_saut(monkeypatch):
    """httpx garde ses connexions par IP : deux sites de la même IP partageraient une connexion TLS."""
    clients = []

    def servir(requete):
        if requete.headers["Host"] == "grilles.test":
            return httpx.Response(302, headers={"Location": "https://archives.test/grille"})
        return httpx.Response(200, content=b"PDF")

    def nouveau():
        clients.append(httpx.AsyncClient(transport=httpx.MockTransport(servir)))
        return clients[-1]

    resoudre_par(monkeypatch, [IP])
    monkeypatch.setattr(module(), "new_client", nouveau)
    assert await module().download(URL) == b"PDF"
    assert len(clients) == 2


@pytest.mark.parametrize("encodage", ["gzip", "br"])
async def test_reponse_compressee_refusee(monkeypatch, encodage):
    """Décompressée avant d'être mesurée, elle déborderait la taille admise."""
    demandes = []

    def servir(requete):
        demandes.append(requete.headers["Accept-Encoding"])
        return httpx.Response(200, headers={"Content-Encoding": encodage}, stream=httpx.ByteStream(b"PDF"))

    resoudre_par(monkeypatch, [IP])
    transport(monkeypatch, servir)
    with pytest.raises(module().DocumentIndisponibleError, match="compressée"):
        await module().download(URL)
    assert demandes == ["identity"]


@pytest.mark.parametrize("urls", ["defaut", None])
async def test_put_ecrit_un_null_sql(fournisseur, monkeypatch, urls):
    """« null » en JSON se relit None en Python, mais échappe à « scraper_urls IS NULL »."""
    client, chemin, sessions = fournisseur
    resoudre_par(monkeypatch, [IP])
    valeur = PriceUpdateService.get_default_scraper_urls("Alterna") if urls else None
    reponse = await client.put(chemin, json={"name": "Alterna", "scraper_urls": valeur})
    assert reponse.json()["success"] is True, reponse.text
    async with sessions() as db:
        assert (await db.execute(text("SELECT scraper_urls IS NULL FROM energy_providers"))).scalar_one()
