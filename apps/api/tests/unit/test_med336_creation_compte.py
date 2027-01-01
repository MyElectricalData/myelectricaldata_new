"""MED-336, création d’un compte depuis l’administration."""

import asyncio
import re

import bcrypt
import pytest
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models import Role, User
from src.models.database import get_db

from .med287_aide import MDP
from .med336_support import (  # noqa: F401
    ADMIN,
    ADRESSE,
    AUTORISATION,
    CIBLE,
    INCONNU,
    NOUVEAU,
    application,
    banc,
    environnement,
    journalisation,
    moteur,
    postgres_url,
    refus,
    succès,
    url_base,
)


async def test_création_sans_divulguer_les_secrets(gestion):
    réponse = await gestion.créer()
    données = succès(réponse)
    compte = await gestion.compte(ADRESSE)
    assert données.get("user_id") == compte.id
    assert données.get("email_sent") is True
    assert compte.is_active and compte.email_verified
    assert compte.is_admin is False
    jeton = await gestion.vérifier_lien(compte)
    assert re.fullmatch(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}", compte.hashed_password)
    for essai in ("", "password", compte.email, compte.client_id, compte.client_secret, jeton):
        assert not bcrypt.checkpw(essai.encode()[:72], compte.hashed_password.encode())
    for secret in (compte.client_id, compte.client_secret, compte.hashed_password, jeton):
        assert secret and secret not in réponse.text
    interdits = r'client_?(id|secret)|hash|token|reset[-_]?(url|link)|/reset-password|"password"'
    assert not re.search(interdits, réponse.text, re.I)
    await gestion.vérifier_journal(compte)


async def test_première_connexion(gestion):
    succès(await gestion.créer())
    refus(await gestion.connexion(MDP, ADRESSE), "INVALID_CREDENTIALS")
    jeton = gestion.mail.lien(ADRESSE)
    succès(await gestion.choisir(jeton))
    succès(await gestion.connexion(NOUVEAU, ADRESSE))
    profil = succès(await gestion.banc.http.get("/accounts/me"))
    assert profil.get("email") == ADRESSE
    refus(await gestion.choisir(jeton), "INVALID_TOKEN")


async def test_même_message_à_la_création_et_au_renvoi(gestion):
    succès(await gestion.créer())
    compte = await gestion.compte(ADRESSE)
    premier = gestion.mail.lien(ADRESSE)
    succès(await gestion.bouton(compte.id))
    second = gestion.mail.lien(ADRESSE, 2)
    assert premier != second
    initial, renvoi = gestion.mail.messages
    for format_mail in ("html", "text"):
        assert initial[format_mail][0].replace(premier, second) == renvoi[format_mail][0]


async def test_adresse_déjà_prise(gestion):
    avant = await gestion.état()
    refus(await gestion.créer(CIBLE), "USER_EXISTS")
    assert await gestion.état() == avant
    assert not gestion.mail.messages
    await gestion.vérifier_journal()


@pytest.fixture
def écritures_simultanées(gestion, application, monkeypatch):  # noqa: F811
    barrière = asyncio.Barrier(2)
    passages = []

    class SessionConcurrente(AsyncSession):
        async def attendre(self) -> None:
            if self not in passages:
                passages.append(self)
                await asyncio.wait_for(barrière.wait(), timeout=10)

        async def flush(self, objects=None) -> None:
            await self.attendre()
            await super().flush(objects)

        async def commit(self) -> None:
            await self.attendre()
            await super().commit()

    async def session():
        async with SessionConcurrente(gestion.banc.engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setitem(application.dependency_overrides, get_db, session)
    return passages


async def test_créations_simultanées(gestion, écritures_simultanées):
    réponses = await asyncio.gather(gestion.créer(), gestion.créer())
    assert len(écritures_simultanées) == 2
    assert [r.status_code for r in réponses] == [200, 200]
    assert sum(r.json().get("success") is True for r in réponses) == 1
    compte = await gestion.compte(ADRESSE)
    for réponse in réponses:
        if réponse.json().get("success"):
            données = succès(réponse)
            assert données.get("user_id") == compte.id
            assert données.get("email_sent") is True
        else:
            refus(réponse, "USER_EXISTS")
    await gestion.vérifier_lien(compte)
    await gestion.vérifier_journal(compte)


@pytest.mark.parametrize("nom", ["admin", "visitor"])
async def test_rôle_attribué(gestion, nom):
    rôle = Role(name=nom, display_name=nom)
    async with gestion.banc.sessions() as db:
        db.add(rôle)
        await db.commit()
    succès(await gestion.créer(role_id=rôle.id))
    compte = await gestion.compte(ADRESSE)
    assert compte.role_id == rôle.id
    assert compte.is_admin is (nom == "admin")


# PostgreSQL refuse l'octet nul dans une requête, SQLite l'accepte (MED-287)
@pytest.mark.parametrize("rôle", [INCONNU, "admin\0"], ids=["absent", "octet_nul"])
async def test_rôle_inconnu(gestion, rôle):
    avant = await gestion.état()
    refus(await gestion.créer(role_id=rôle), "ROLE_NOT_FOUND")
    assert await gestion.état() == avant
    assert not gestion.mail.messages


async def test_rôle_supprimé_pendant_la_création(gestion, application, monkeypatch):  # noqa: F811
    if gestion.banc.engine.dialect.name == "sqlite":
        pytest.skip("SQLite ne contrôle pas les clés étrangères")
    rôle = Role(name="éphémère", display_name="éphémère")
    async with gestion.banc.sessions() as db:
        db.add(rôle)
        await db.commit()
    avant = await gestion.état()

    class SessionDoublée(AsyncSession):
        async def commit(self) -> None:
            if any(isinstance(objet, User) for objet in self.new):
                async with gestion.banc.sessions() as autre:
                    await autre.execute(delete(Role).where(Role.id == rôle.id))
                    await autre.commit()
            await super().commit()

    async def session():
        async with SessionDoublée(gestion.banc.engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setitem(application.dependency_overrides, get_db, session)
    refus(await gestion.créer(role_id=rôle.id), "ROLE_NOT_FOUND")
    assert await gestion.état() == avant
    assert not gestion.mail.messages


@pytest.mark.parametrize(
    "corps",
    [{"email": "pas-une-adresse"}, {"email": ""}, {}, {"email": 336}],
    ids=["syntaxe", "vide", "absente", "nombre"],
)
async def test_adresse_invalide(gestion, corps):
    avant = await gestion.état()
    réponse = await gestion.banc.http.post("/admin/users", json=corps, headers=AUTORISATION)
    assert réponse.status_code == 422, réponse.text
    assert await gestion.état() == avant
    assert not gestion.mail.messages


@pytest.mark.parametrize("admin", [None, False, True], ids=["anonyme", "ordinaire", "admin_non_listé"])
async def test_droits_sur_les_deux_routes(gestion, admin, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", CIBLE)
    if admin:
        async with gestion.banc.sessions() as db:
            await db.execute(update(User).where(User.email == ADMIN).values(is_admin=True))
            await db.commit()
    avant = await gestion.état()
    entêtes = AUTORISATION if admin is not None else {}
    bouton = f"/admin/users/{gestion.cible.id}/reset-password"
    for chemin, corps in (("/admin/users", {"email": ADRESSE}), (bouton, None)):
        réponse = await gestion.banc.http.post(chemin, json=corps, headers=entêtes)
        assert réponse.status_code == (401 if admin is None else 403), réponse.text
        assert await gestion.état() == avant
        assert not gestion.mail.messages


@pytest.mark.parametrize("statut", [401, 500, "transport"])
async def test_création_malgré_échec_du_mail(gestion, monkeypatch, statut):
    gestion.mail.configurer(monkeypatch, statut)
    données = succès(await gestion.créer())
    compte = await gestion.compte(ADRESSE)
    assert données.get("user_id") == compte.id
    assert données.get("email_sent") is False
    assert compte.is_active and compte.email_verified
    if statut != 401:
        assert len(gestion.mail.messages) == 1
    await gestion.vérifier_journal(compte, envoyé=False)
