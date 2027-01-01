"""MED-336, vraie application et interception des formulaires Mailgun."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import email_validator
import httpx
import pytest
from sqlalchemy import select

from src.config import settings
from src.models import EmailVerificationToken, PasswordResetToken, User
from src.routers import accounts, admin
from src.services import email

from .med287_aide import EMAIL, RESET, Banc, application, banc, url_base as moteur  # noqa: F401
from .postgres_reel import postgres_url  # noqa: F401
from .test_med288_journaux_sans_secret import (  # noqa: F401
    Journaux,
    journalisation,
    ligne_utile,
    sans_fuite,
    simuler_http,
)

ADMIN = "azurite@tamarisque.test"
CIBLE = "saxifrage@myosotis.test"
ADRESSE = "bruyere@floraison.test"
AUTORISATION = {"Authorization": "Bearer secret-administrateur"}
NOUVEAU = "Boussole-9pA!37"
INCONNU = "04880ac9-e95d-439b-955b-2baca29aa488"


@pytest.fixture
def url_base(moteur, tmp_path):  # noqa: F811
    # Deux transactions concurrentes doivent pouvoir emprunter deux connexions SQLite distinctes.
    return f"sqlite+aiosqlite:///{tmp_path}/comptes.db" if moteur.startswith("sqlite") else moteur


def succès(réponse: httpx.Response) -> dict:
    assert réponse.status_code == 200, réponse.text
    corps = réponse.json()
    assert corps.get("success") is True, corps
    return corps.get("data") or {}


def refus(réponse: httpx.Response, code: str) -> None:
    assert réponse.status_code == 200, réponse.text
    corps = réponse.json()
    assert corps.get("success") is False, corps
    assert (corps.get("error") or {}).get("code") == code, corps


@dataclass
class Mailgun:
    statut: int | str = 200
    messages: list[dict[str, list[str]]] = field(default_factory=list)

    def répondre(self, requête: httpx.Request) -> httpx.Response:
        self.messages.append(parse_qs(requête.content.decode()))
        if self.statut == "transport":
            raise httpx.ReadTimeout("Délai dépassé", request=requête)
        return httpx.Response(int(self.statut), json={"message": "Queued"})

    def configurer(self, monkeypatch, statut: int | str) -> None:
        self.statut = statut
        domaine = "" if statut == 401 else "expediteur.test"
        clé = "" if statut == 401 else "clé-fictive"
        base = "https://mailgun.test/v3"
        monkeypatch.setattr(settings, "MAILGUN_DOMAIN", domaine)
        monkeypatch.setattr(settings, "MAILGUN_API_KEY", clé)
        monkeypatch.setattr(settings, "MAILGUN_API_BASE_URL", base)
        monkeypatch.setattr(email.email_service, "domain", domaine)
        monkeypatch.setattr(email.email_service, "api_key", clé)
        monkeypatch.setattr(email.email_service, "base_url", f"{base}/{domaine}")

    def lien(self, adresse: str, numéro: int = 1) -> str:
        assert len(self.messages) == numéro, "Nombre de tentatives d’envoi inattendu"
        message = self.messages[-1]
        assert message.get("to") == [adresse]
        assert message.get("subject") == ["Choisissez votre mot de passe - MyElectricalData"]
        préfixe = f"{settings.FRONTEND_URL}/reset-password?token="
        motif = re.escape(préfixe) + r"([\w~-]+)"
        résultat = re.search(motif, "".join(message.get("text", [])))
        assert résultat, "Lien de choix du mot de passe absent du texte"
        for format_mail in ("html", "text"):
            contenu = "".join(message.get(format_mail, []))
            assert résultat.group() in contenu
            for mention in ("Un administrateur", "1 heure", "Mot de passe oublié"):
                assert mention in contenu
            assert "Vous avez demandé" not in contenu
        return résultat[1]


@dataclass
class Administration:
    banc: Banc
    cible: User
    mail: Mailgun
    journal: Journaux

    async def créer(self, adresse: str = ADRESSE, **options) -> httpx.Response:
        return await self.banc.http.post("/admin/users", json={"email": adresse, **options}, headers=AUTORISATION)

    async def bouton(self, identifiant: str | None = None) -> httpx.Response:
        chemin = f"/admin/users/{identifiant or self.cible.id}/reset-password"
        return await self.banc.http.post(chemin, headers=AUTORISATION)

    async def connexion(self, passe: str, adresse: str = CIBLE) -> httpx.Response:
        return await self.banc.poster("login", email=adresse, password=passe)

    async def choisir(self, jeton: str) -> httpx.Response:
        return await self.banc.poster("reset-password", token=jeton, new_password=NOUVEAU)

    async def compte(self, adresse: str = CIBLE) -> User:
        async with self.banc.sessions() as db:
            comptes = (await db.scalars(select(User).where(User.email == adresse))).all()
            assert len(comptes) == 1
            return comptes[0]

    async def état(self) -> list:
        async with self.banc.sessions() as db:
            return [
                (await db.execute(select(modèle.__table__).order_by(modèle.id))).all()
                for modèle in (User, PasswordResetToken, EmailVerificationToken)
            ]

    async def vérifier_lien(self, compte: User, numéro: int = 1) -> str:
        reçu = self.mail.lien(compte.email, numéro)
        async with self.banc.sessions() as db:
            requête = select(PasswordResetToken).where(PasswordResetToken.user_id == compte.id)
            jetons = (await db.scalars(requête)).all()
            assert len(jetons) == 1
            assert jetons[0].token == reçu
            durée = jetons[0].expires_at - datetime.now(UTC)
            assert timedelta(minutes=59) <= durée <= timedelta(minutes=61)
        return reçu

    async def vérifier_journal(self, compte: User | None = None, *, envoyé: bool = True) -> None:
        texte = self.journal.tout().lower()
        témoins = {partie: partie for adresse in (ADMIN, CIBLE, ADRESSE) for partie in adresse.split("@")}
        async with self.banc.sessions() as db:
            jetons = {RESET, *await db.scalars(select(PasswordResetToken.token))}
        for message in self.mail.messages:
            for corps in message.get("text", []) + message.get("html", []):
                jetons.update(re.findall(r"token=([\w~-]+)", corps))
        témoins.update({f"jeton {i}": jeton.lower() for i, jeton in enumerate(jetons)})
        sans_fuite(texte, site="portail336", **témoins)
        assert "reset-password?token=" not in texte
        if compte:
            envoi = r"\bsent\b|envoyé|transmis|email_sent[=: ]+true|(?:mail|envoi|lien).*succ"
            échec = r"fail|error|warn|échec|échoué|email_sent[=: ]+false|non configur"
            motif = envoi if envoyé else échec
            lignes = [ligne for ligne in texte.splitlines() if re.search(motif, ligne)]
            ligne_utile("\n".join(lignes), compte.id)


@pytest.fixture(name="gestion")
async def environnement(banc, journalisation, monkeypatch) -> Administration:  # noqa: F811
    monkeypatch.setattr(email_validator, "TEST_ENVIRONMENT", True)
    monkeypatch.setattr(settings, "ADMIN_EMAILS", ADMIN)
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", True)
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://portail336.test")
    monkeypatch.setattr(settings, "COOKIE_SECURE", False)
    monkeypatch.setattr(settings, "COOKIE_DOMAIN", "")
    monkeypatch.setattr(accounts, "email_service", email.email_service)
    mail = Mailgun()
    simuler_http(monkeypatch, email, mail.répondre)
    mail.configurer(monkeypatch, 200)
    async with banc.sessions() as db:
        cible = (await db.scalars(select(User).where(User.email == EMAIL))).one()
        cible.email = CIBLE
        db.add(
            User(
                email=ADMIN,
                client_id="gestionnaire",
                client_secret="secret-administrateur",
                hashed_password=cible.hashed_password,
                is_active=True,
                email_verified=True,
            )
        )
        await db.commit()
    admin.logger.debug("Collecte MED-336")
    ligne_utile(journalisation.tout(), "DEBUG", "Collecte MED-336")
    return Administration(banc, cible, mail, journalisation)
