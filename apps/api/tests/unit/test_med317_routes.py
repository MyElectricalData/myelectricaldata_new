"""MED-317, diffusion, administration et montage des routes d'annonces."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config import settings
from src.models import Base
from src.models.database import get_db
from src.services.auth_cache import auth_cache
from src.services.cache import cache_service
from src.services.client_versions import MED_CLIENT_FAMILY
from .med307_support import Banc, autorisation
from .test_med240_auth_cache_partage import FauxValkey, octets
from .test_med249_client_versions_admin import client as version_vue

ADMIN = "/admin/announcements"
SITE = "/announcements"
CLIENT = "/announcements/client"
MESSAGE = {"title": "Maintenance", "body": "Demain matin", "severity": "info", "active": True}
LIEN = "https://example.test/aide"
DEBUT = "2026-11-01T10:00:00+00:00"
FIN = "2026-12-01T10:00:00+00:00"


class ValkeyAnnonces(FauxValkey):
    """Le double de MED-240 ne sait pas encore supprimer une clé."""

    async def delete(self, *cles):
        nombre = 0
        for cle in map(octets, cles):
            nombre += self.valeurs.pop(cle, None) is not None
            self.expirations.pop(cle, None)
        return nombre


def donnees(reponse):
    assert reponse.status_code in (200, 201), reponse.text
    resultat = reponse.json()
    assert resultat["success"] is True, resultat
    return resultat.get("data")


class Passerelle(Banc):
    async def admin(self, methode="GET", chemin=ADMIN, corps=None):
        return donnees(await self.client.request(methode, chemin, headers=self.entetes_admin, json=corps))

    async def annonces(self):
        modele = import_module("src.models.announcement").Announcement
        async with self.sessions() as db:
            return (await db.scalars(select(modele))).all()

    async def publier(self, **champs):
        """Insère directement en base pour tester les lectures indépendamment du POST."""
        modele = import_module("src.models.announcement").Announcement
        annonce = modele(**{**MESSAGE, **champs})
        async with self.sessions() as db:
            db.add(annonce)
            await db.commit()
        return {cle: getattr(annonce, cle) for cle in ("id", "title", "body", "severity", "link", "revision")}

    async def lecteur(self, nom, version=None, age=timedelta(days=1), *, autre=False, actif=True):
        compte = await self.compte("sans_role", nom=nom)
        maintenant = self.maintenant
        async with self.sessions() as db:
            if not actif:
                compte.is_active = False
                db.add(compte)
            if version is not None:
                db.add(version_vue(compte, MED_CLIENT_FAMILY, version, maintenant - age))
            if autre:
                db.add(version_vue(compte, "HomeAssistant", "1.0", maintenant))
            await db.commit()
        return autorisation(compte)


@pytest.fixture
async def banc(monkeypatch):
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "gestion@example.test")
    monkeypatch.setattr(cache_service, "redis_client", None)
    app = FastAPI()
    routes = import_module("src.routers.announcements")
    app.include_router(routes.router)
    instant = datetime.now(UTC)

    class DateFixe(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    # Même instant pour le semis et les comparaisons aux bornes, y compris les 30 jours pile.
    for module in (routes, import_module("src.services.announcements")):
        if getattr(module, "datetime", None) is datetime:
            monkeypatch.setattr(module, "datetime", DateFixe)

    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(moteur, expire_on_commit=False)
    requetes = []

    async def session_de_requete():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = session_de_requete
    auth_cache.clear()
    try:
        async with moteur.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        @event.listens_for(moteur.sync_engine, "before_cursor_execute")
        def relever_sql(conn, cursor, statement, parameters, context, executemany):
            requetes.append(statement)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.headers["User-Agent"] = "Mozilla/5.0"
            passerelle = Passerelle(sessions, client, requetes)
            passerelle.maintenant = instant
            passerelle.entetes_admin = autorisation(await passerelle.compte("sans_role", nom="gestion"))
            yield passerelle
    finally:
        auth_cache.clear()
        await moteur.dispose()


def verifier_liste(data, attendus, **autres):
    assert data == {"announcements": data["announcements"], **autres}
    assert sorted(data["announcements"], key=lambda a: a["id"]) == sorted(attendus, key=lambda a: a["id"])


@pytest.mark.parametrize("agent,cible", [
    (None, False), ("Mozilla/5.0", False), ("HomeAssistant/1.0", False),
    ("MyElectricalData-Client/unknown", False), ("MyElectricalData-Client/1.0", True),
    ("MyElectricalData-Client/2.9.0", True), ("MyElectricalData-Client/2.50.0rc1", False),
    ("MyElectricalData-Client/2.51", False),
])
async def test_client_anonyme(banc, agent, cible):
    commun = await banc.publier()
    ancien = await banc.publier(title="Fin de support", before_version="2.50", severity="end_of_support",
                                link=LIEN, revision=3)
    requete = banc.client.build_request("GET", CLIENT)
    if agent is None:
        del requete.headers["User-Agent"]
    else:
        requete.headers["User-Agent"] = agent
    data = donnees(await banc.client.send(requete))
    verifier_liste(data, [commun, ancien] if cible else [commun])


async def test_site_exige_un_jeton(banc):
    await banc.publier()
    assert (await banc.client.get(SITE)).status_code in (401, 403)


@pytest.mark.parametrize("version,age,recente,cible", [
    (None, 0, None, False),
    ("2.9.0", 29, "2.9.0", True),
    ("2.9.0", 30, None, False),
    ("2.9.0", 31, None, False),
    ("2.50.0", 1, "2.50.0", False),
    ("2.71", 1, "2.71", False),
    ("unknown", 1, "unknown", False),
    ("1.0", 1, "1.0", True),
])
async def test_site_version_du_compte_et_de_la_bonne_famille(banc, version, age, recente, cible):
    commun = await banc.publier()
    ancien = await banc.publier(before_version="2.50", severity="warning", link=LIEN)
    await banc.lecteur("autrui", "2.10", timedelta(0))
    lecteur = await banc.lecteur("lecteur", version, timedelta(days=age), autre=True)
    data = donnees(await banc.client.get(SITE, headers=lecteur))
    verifier_liste(data, [commun, ancien] if cible else [commun], client_version=recente)


async def test_liste_partagee_filtrage_propre_a_chaque_lecteur(banc, monkeypatch):
    """Un premier lecteur ciblé ne doit pas rendre son message visible à tous."""
    monkeypatch.setattr(cache_service, "redis_client", ValkeyAnnonces())
    commun = await banc.publier()
    ancien = await banc.publier(before_version="2.50", title="Mise à jour")
    client = {"User-Agent": "MyElectricalData-Client/2.9"}
    verifier_liste(donnees(await banc.client.get(CLIENT, headers=client)), [commun, ancien])
    verifier_liste(donnees(await banc.client.get(CLIENT)), [commun])
    for version, attendus in (("2.50", [commun]), ("2.9", [commun, ancien])):
        lecteur = await banc.lecteur(version, version)
        verifier_liste(donnees(await banc.client.get(SITE, headers=lecteur)), attendus, client_version=version)


@pytest.mark.parametrize("chemin", [SITE, CLIENT])
async def test_fenetre_debut_inclus_fin_exclue(banc, chemin):
    instant = banc.maintenant
    jour = timedelta(days=1)
    permanent = await banc.publier()
    debut = await banc.publier(starts_at=instant)
    fin = await banc.publier(ends_at=instant + jour)
    encadre = await banc.publier(starts_at=instant - jour, ends_at=instant + jour)
    await banc.publier(active=False)
    await banc.publier(starts_at=instant + jour)
    await banc.publier(ends_at=instant)
    await banc.publier(ends_at=instant - jour)
    headers = banc.entetes_admin if chemin == SITE else {}
    data = donnees(await banc.client.get(chemin, headers=headers))
    verifier_liste(data, [permanent, debut, fin, encadre], **({"client_version": None} if chemin == SITE else {}))


@pytest.mark.parametrize("profil", ["anonyme", "moderator", "visitor", "is_admin"])
@pytest.mark.parametrize("methode,suffixe", [
    ("GET", ""), ("GET", "/audience"), ("POST", ""), ("PUT", "/{id}"), ("DELETE", "/{id}"),
])
async def test_administration_reservee_aux_emails_autorises(banc, profil, methode, suffixe):
    existante = await banc.publier()
    headers = {} if profil == "anonyme" else autorisation(await banc.compte(profil))
    corps = dict(MESSAGE, title="Modifié") if methode in ("POST", "PUT") else None
    resultat = await banc.client.request(methode, ADMIN + suffixe.format(**existante), headers=headers, json=corps)
    assert resultat.status_code in ((401, 403) if profil == "anonyme" else (403,)), resultat.text
    intacte, = await banc.annonces()
    assert intacte.id == existante["id"] and intacte.title == existante["title"]


async def test_creation_liste_complete_remplacement_et_suppression(banc):
    corps = dict(MESSAGE, title="T" * 120, body="B" * 1000, severity="end_of_support", link=LIEN,
                 before_version="2.70.1", starts_at=DEBUT, ends_at=FIN, active=False)
    await banc.admin("POST", corps=corps)
    ligne, = await banc.annonces()
    assert ligne.revision == 1
    data = await banc.admin()
    annonce, = data["announcements"]
    assert set(annonce) == set(corps) | {"id", "created_at", "updated_at", "revision"}
    assert annonce["id"] == ligne.id and annonce["revision"] == 1
    for cle, valeur in corps.items():
        if cle in ("starts_at", "ends_at"):
            assert datetime.fromisoformat(annonce[cle]) == datetime.fromisoformat(valeur)
        else:
            assert annonce[cle] == valeur
    for cle in ("created_at", "updated_at"):
        assert datetime.fromisoformat(annonce[cle])

    chemin = f"{ADMIN}/{ligne.id}"
    await banc.admin("PUT", chemin, MESSAGE)
    modifiee, = await banc.annonces()
    assert modifiee.id == ligne.id and modifiee.revision == 2
    assert {cle: getattr(modifiee, cle) for cle in MESSAGE} == MESSAGE
    assert modifiee.link is modifiee.before_version is modifiee.starts_at is modifiee.ends_at is None
    await banc.admin("DELETE", chemin)
    assert await banc.annonces() == []
    assert await banc.admin() == {"announcements": []}
    assert (await banc.client.delete(chemin, headers=banc.entetes_admin)).status_code == 404


async def test_liste_admin_sans_filtre_de_diffusion(banc):
    jour = timedelta(days=1)
    messages = [
        await banc.publier(),
        await banc.publier(active=False),
        await banc.publier(ends_at=banc.maintenant - jour),
        await banc.publier(starts_at=banc.maintenant + jour),
        await banc.publier(before_version="2.50"),
    ]
    data = await banc.admin()
    assert sorted(a["id"] for a in data["announcements"]) == sorted(a["id"] for a in messages)


@pytest.mark.parametrize("changement,revision", [
    ({"title": "Report"}, 2), ({"body": "Ce soir"}, 2), ({"severity": "warning"}, 2), ({"link": LIEN}, 2),
    ({"active": False}, 1), ({"before_version": "2.70"}, 1), ({"starts_at": DEBUT}, 1), ({"ends_at": FIN}, 1),
    ({}, 1),
])
async def test_revision_selon_le_champ_modifie(banc, changement, revision):
    annonce = await banc.publier()
    await banc.admin("PUT", f"{ADMIN}/{annonce['id']}", {**MESSAGE, **changement})
    ligne, = await banc.annonces()
    assert ligne.revision == revision
    for cle, valeur in changement.items():
        assert getattr(ligne, cle) == (datetime.fromisoformat(valeur) if cle.endswith("_at") else valeur)


@pytest.mark.parametrize("methode", ["POST", "PUT"])
@pytest.mark.parametrize("invalide", [
    {"severity": "urgent"}, {"link": "http://example.test"}, {"link": "javascript:alert(1)"},
    {"before_version": "dev"}, {"before_version": "2..70"}, {"before_version": "2.70rc1"},
    {"title": ""}, {"body": ""}, {"title": "T" * 121}, {"body": "B" * 1001},
    {"starts_at": DEBUT, "ends_at": DEBUT}, {"starts_at": FIN, "ends_at": DEBUT},
])
async def test_validation(banc, methode, invalide):
    annonce = await banc.publier()
    chemin = ADMIN if methode == "POST" else f"{ADMIN}/{annonce['id']}"
    reponse = await banc.client.request(methode, chemin, headers=banc.entetes_admin, json={**MESSAGE, **invalide})
    assert reponse.status_code == 422, reponse.text
    intacte, = await banc.annonces()
    assert intacte.id == annonce["id"] and intacte.revision == 1


async def test_audience_comptes_actifs_et_versions_recentes(banc):
    await banc.lecteur("ancien", "2.9", timedelta(days=29), autre=True)
    await banc.lecteur("ambigu", "1.0")
    await banc.lecteur("actuel", "2.50.0", autre=True)
    await banc.lecteur("inconnu", "dev")
    await banc.lecteur("expire", "2.9", timedelta(days=30))
    await banc.lecteur("autre", autre=True)
    await banc.lecteur("inactif", "2.9", actif=False)
    audience = ADMIN + "/audience"
    assert await banc.admin(chemin=audience) == {"accounts": 7}  # Compte de gestion compris
    assert await banc.admin(chemin=audience + "?before_version=2.50") == {"accounts": 2}
    assert await banc.admin(chemin=audience + "?before_version=0.9") == {"accounts": 1}


@pytest.mark.parametrize("partage", [False, True])
async def test_cache_et_invalidation_des_deux_lectures(banc, monkeypatch, partage):
    valkey = ValkeyAnnonces() if partage else None
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    lecteur = await banc.lecteur("lecteur", "2.9")

    async def verifier(public, site):
        verifier_liste(donnees(await banc.client.get(CLIENT)), public)
        verifier_liste(donnees(await banc.client.get(SITE, headers=lecteur)), site, client_version="2.9")

    await verifier([], [])
    await banc.admin("POST", corps=MESSAGE)
    ligne, = await banc.annonces()
    message = dict(id=ligne.id, title=MESSAGE["title"], body=MESSAGE["body"], severity="info", link=None, revision=1)
    await verifier([message], [message])
    if partage:
        # Lecture anonyme pour ne pas confondre cache des annonces et cache d'authentification.
        banc.requetes.clear()
        lectures = valkey.lectures
        verifier_liste(donnees(await banc.client.get(CLIENT)), [message])
        assert valkey.lectures > lectures
        assert not any("announcements" in sql.lower() for sql in banc.requetes)

    chemin = f"{ADMIN}/{ligne.id}"
    await banc.admin("PUT", chemin, dict(MESSAGE, title="Report"))
    modifie = dict(message, title="Report", revision=2)
    await verifier([modifie], [modifie])
    await banc.admin("PUT", chemin, dict(MESSAGE, title="Report", before_version="2.50"))
    await verifier([], [modifie])
    await banc.admin("PUT", chemin, dict(MESSAGE, title="Report"))
    await verifier([modifie], [modifie])
    await banc.admin("DELETE", chemin)
    await verifier([], [])


@pytest.mark.parametrize("serveur", [True, False])
def test_montage_dans_main(serveur):
    env = dict(os.environ, SERVER_MODE=str(serveur).lower(), DATABASE_URL="sqlite+aiosqlite:///:memory:",
               SECRET_KEY="7c21484ac5a6495abb6474bfceb0a4ad")
    code = """
import json
import fastapi.routing
from src.main import app
routes = app.routes
if hasattr(fastapi.routing, "iter_route_contexts"):
    routes = fastapi.routing.iter_route_contexts(routes)
print(json.dumps([r.path_format for r in routes if hasattr(r, "path_format")]))
"""
    resultat = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[2],
                              env=env, capture_output=True, text=True, timeout=60)
    assert resultat.returncode == 0, resultat.stderr[-4000:]
    chemins = set(json.loads(resultat.stdout.splitlines()[-1]))
    attendus = {SITE, CLIENT, ADMIN} if serveur else {SITE}
    assert chemins & {SITE, CLIENT, ADMIN} == attendus


async def test_identifiant_jamais_reutilise(banc):
    """Le navigateur retient un message fermé par identifiant : SQLite ne doit pas le redonner au suivant."""
    ancien = await banc.publier()
    await banc.admin("DELETE", f"{ADMIN}/{ancien['id']}")
    assert (await banc.publier())["id"] > ancien["id"]


async def test_revision_apres_une_ecriture_concurrente(banc, monkeypatch):
    """Deux contenus différents ne portent jamais la même révision, même lus au même instant."""
    annonce = await banc.publier()
    routes = import_module("src.routers.announcements")
    lire = routes._get_or_404

    async def lire_puis_un_autre_ecrit(db, identifiant):
        ligne = await lire(db, identifiant)
        async with banc.sessions() as autre:
            concurrente = await lire(autre, identifiant)
            concurrente.title, concurrente.revision = "Entre-temps", 2
            await autre.commit()
        return ligne

    monkeypatch.setattr(routes, "_get_or_404", lire_puis_un_autre_ecrit)
    reponse = await banc.admin("PUT", f"{ADMIN}/{annonce['id']}", {**MESSAGE, "title": "Report"})
    assert reponse["revision"] == 3
