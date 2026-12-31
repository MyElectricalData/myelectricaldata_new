"""MED-331 : identifier les comptes dans les journaux sans écrire leurs adresses.

Depuis apps/api : python -m pytest tests/unit/test_med331_journaux_sans_adresse.py -q
"""

import re
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import email_validator
import httpx
import pytest
from fastapi import Request
from sqlalchemy import select

from src.config import settings
from src.middleware.auth import get_impersonation_context
from src.models import EmailVerificationToken, OfferContribution, PasswordResetToken, Role, User
from src.models.seed import sync_admin_users
from src.routers import accounts, energy_offers, oauth
from src.services import email

from .test_med288_journaux_sans_secret import (  # noqa: F401
    MOT_DE_PASSE,
    accès,
    api,
    journalisation,
    ligne_utile,
    moteur,
    sans_fuite,
    simuler_http,
    utilisateur,
    échéance,
)

ADRESSE = "capucine@edelweiss.test"
INCONNUE = "romarin@aubepine.test"
INSCRIPTION = "jasmin@lavande.test"
CIBLE = "gentiane@orchidee.test"
NOUVEAU = "N8p5Vs-nouveau!"

MESSAGES = {
    "forgot-password": "If the email exists, a password reset link has been sent.",
    "signup": "Account created! Please check your email to verify your account.",
    "resend-verification": "Verification email sent!",
}


@pytest.fixture
def journal(journalisation):  # noqa: F811
    """Vérifie la collecte effective du DEBUG, même si les routes cessent d'en émettre."""
    accounts.logger.debug("Témoin de collecte MED-331")
    ligne_utile(journalisation.tout(), "DEBUG", "src.routers.accounts", "Témoin de collecte MED-331")
    return journalisation


@pytest.fixture
async def compte(api, utilisateur, monkeypatch):  # noqa: F811
    # Le client_id de MED-288 reprend la partie locale de son adresse initiale.
    utilisateur.email = ADRESSE
    await api.db.commit()
    # En mode client (défaut), l'utilisateur local remplacerait ce compte.
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "")
    monkeypatch.setattr(settings, "REQUIRE_CAPTCHA", False)
    monkeypatch.setattr(email_validator, "TEST_ENVIRONMENT", True)
    api.mail.send_password_reset_email.return_value = True
    api.mail.send_verification_email.return_value = True
    return utilisateur


def sans_adresse(texte):
    """Détecte aussi une partie locale ou un domaine écrit isolément."""
    adresses = (ADRESSE, INCONNUE, INSCRIPTION, CIBLE)
    témoins = {partie: partie for adresse in adresses for partie in adresse.split("@")}
    sans_fuite(texte.lower(), **témoins)


def vérifier_route(journal, préfixe, compte):
    texte = journal.tout()
    sans_adresse(texte)
    ligne_utile(texte, "src.routers.accounts", préfixe, compte.id)


async def test_oubli_compte_inconnu(api, compte, journal):  # noqa: F811
    async def demander(adresse):
        réponse = await api.client.post("/accounts/forgot-password", json={"email": adresse})
        corps = réponse.json()
        assert réponse.status_code == 200 and corps["success"]
        corps.pop("timestamp")
        return corps

    inconnu = await demander(INCONNUE)
    api.mail.send_password_reset_email.assert_not_awaited()
    # Isoler les lignes du premier appel pour que l'INFO du second ne puisse pas suffire.
    texte = journal.tout()
    assert inconnu == await demander(compte.email)
    api.mail.send_password_reset_email.assert_awaited_once()
    sans_adresse(texte)
    assert not re.search(r"(WARNING|ERROR|CRITICAL)\s+- src\.routers\.accounts - ", texte)
    ligne_utile(texte, "INFO", "src.routers.accounts", "[FORGOT_PASSWORD]")


async def demander_envoi(api, compte, route):  # noqa: F811
    """Contrôle la réponse publique, y compris si Mailgun refuse l'envoi."""
    inscription = route == "signup"
    données = {"email": INSCRIPTION, "password": MOT_DE_PASSE} if inscription else {"email": compte.email}
    réponse = await api.client.post(f"/accounts/{route}", json=données)
    assert réponse.status_code == (201 if inscription else 200)
    corps = réponse.json()
    assert corps["success"] and corps["error"] is None
    attendu = {"message": MESSAGES[route]}
    if inscription:
        compte = (await api.db.scalars(select(User).where(User.email == INSCRIPTION))).one()
        attendu.update(client_id=compte.client_id, client_secret=compte.client_secret)
    assert corps["data"] == attendu
    return compte, f"[{route.upper().replace('-', '_')}]"


@pytest.mark.parametrize("route", MESSAGES)
async def test_envoi_réussi(api, compte, journal, route):  # noqa: F811
    destinataire, préfixe = await demander_envoi(api, compte, route)
    envoi = api.mail.send_password_reset_email if route == "forgot-password" else api.mail.send_verification_email
    envoi.assert_awaited_once()
    assert envoi.await_args.args[0] == destinataire.email
    vérifier_route(journal, préfixe, destinataire)


@pytest.mark.parametrize("route", MESSAGES)
async def test_échec_mailgun(api, compte, journal, route, monkeypatch):  # noqa: F811
    destinataires = []

    def répondre(requête):
        destinataires.extend(parse_qs(requête.content.decode())["to"])
        return httpx.Response(500)

    simuler_http(monkeypatch, email, répondre)
    monkeypatch.setattr(settings, "MAILGUN_DOMAIN", "expediteur.test")
    monkeypatch.setattr(accounts, "email_service", email.EmailService())
    destinataire, préfixe = await demander_envoi(api, compte, route)
    assert destinataires == [destinataire.email]
    texte = journal.tout()
    ligne_utile(texte, "ERROR", "src.services.email", "[EMAIL]", "500")
    sans_adresse(texte)
    lignes = [ligne for ligne in texte.splitlines() if préfixe in ligne]
    assert not any(re.search(r"\b(?:re)?sent\b", ligne, re.I) for ligne in lignes), lignes
    alertes = [ligne for ligne in lignes if re.search(r"(WARNING|ERROR)\s+- src\.routers\.accounts - ", ligne)]
    ligne_utile("\n".join(alertes), destinataire.id)


@pytest.mark.parametrize(
    "cas,motif", [("redirection", "302"), ("délai", "ReadTimeout"), ("protocole", "RemoteProtocolError")]
)
async def test_motif_échec_mailgun(journal, monkeypatch, cas, motif):
    """httpx cite l'en-tête Location dans son erreur (même mal formé), et rend un texte vide pour certains délais."""
    jeton = "Q6x1Bd-lien"

    def répondre(requête):
        if cas == "délai":
            raise httpx.ReadTimeout("", request=requête)
        if cas == "protocole":
            ligne = f"Location : https://ailleurs.test/?to={ADRESSE}&suite={jeton}"
            raise httpx.RemoteProtocolError(f"illegal header line: bytearray(b'{ligne}')", request=requête)
        return httpx.Response(302, headers={"Location": f"https://ailleurs.test/?to={ADRESSE}&suite={jeton}"})

    simuler_http(monkeypatch, email, répondre)
    assert await email.EmailService().send_email(ADRESSE, "Sujet", "<p>Texte</p>") is False
    texte = journal.tout()
    sans_adresse(texte)
    sans_fuite(texte, jeton=jeton)
    ligne_utile(texte, "ERROR", "src.services.email", "[EMAIL]", motif)


@pytest.mark.parametrize("acceptée", [False, True], ids=["refusée", "acceptée"])
async def test_contenu_contribution(api, compte, journal, monkeypatch, acceptée):  # noqa: F811
    """Le corps reçu est un texte libre : ni adresse ni lien signé n'en sort, même si la demande est refusée."""
    jeton = "T3n8Kc-capture"
    # Le service copie sa configuration à l'import : changer `settings` ici n'empêcherait pas un vrai envoi.
    monkeypatch.setattr(energy_offers.slack_service, "send_contribution_notification", AsyncMock())
    corps = {
        "contribution_type": "NEW_OFFER",
        "provider_name": "Fournisseur fictif",
        "offer_name": "Offre fictive",
        "offer_type": "BASE",
        "power_kva": 6,
        "pricing_data": {"base_price": 0.2},
        "description": f"Me joindre : {INCONNUE}",
        "screenshot_url": f"https://capture.test/image.png?signature={jeton}",
    }
    if acceptée:
        corps["price_sheet_url"] = "https://fiche.test/prix.pdf"
    réponse = await energy_offers.create_contribution(corps, compte, api.db)
    assert réponse.success is acceptée
    texte = journal.tout()
    sans_adresse(texte)
    sans_fuite(texte, jeton=jeton)
    ligne_utile(texte, "INFO", "[CONTRIBUTION]", compte.id)
    if acceptée:
        ligne_utile(texte, "INFO", "[CONTRIBUTION]", compte.id, réponse.data["id"])


@pytest.mark.parametrize("route", ["approve", "reject"])
async def test_lot_identifiants_non_conformes(api, compte, journal, route):  # noqa: F811
    """Un élément du lot n'est recopié que si la base le connaît, les autres sont désignés par leur rang."""
    connue = OfferContribution(
        id="0b8c7b0e-53c1-4b3d-8f0e-3f1f4f0c3310",
        contributor_user_id=compte.id,
        contribution_type="NEW_OFFER",
        status="approved",
        offer_name="Offre fictive",
        offer_type="BASE",
        price_sheet_url="https://fiche.test/prix.pdf",
    )
    api.db.add(connue)
    await api.db.commit()
    corps = {"contribution_ids": [{"email": INCONNUE}, INCONNUE, connue.id], "reason": "motif"}
    réponse = await getattr(energy_offers, f"bulk_{route}_contributions")(corps, compte, api.db)
    assert réponse.success and réponse.data["skipped"] == 3
    texte = journal.tout()
    sans_adresse(texte)
    préfixe = f"[BULK {route.upper()}]"
    for repère in ("1/3", "2/3", connue.id):
        ligne_utile(texte, "WARNING", préfixe, repère)


@pytest.mark.parametrize("clé", ["usage_point_id", "autorisation_id"])
@pytest.mark.parametrize("connu", [False, True], ids=["anonyme", "connecté"])
async def test_callback_oauth_saisie_non_conforme(api, compte, journal, monkeypatch, clé, connu):  # noqa: F811
    monkeypatch.setattr(oauth, "get_current_user_optional", AsyncMock(return_value=compte if connu else None))
    réponse = await api.client.get("/oauth/callback", params={clé: ADRESSE})
    assert réponse.status_code == 307
    accès(réponse.request.url.raw_path.decode(), réponse.status_code)
    texte = journal.tout()
    sans_adresse(texte)
    ligne_utile(texte, "DEBUG", "[OAUTH CALLBACK]", "(malformed id)")
    ligne_utile(texte, "uvicorn.access", f"/oauth/callback?{clé}=***")
    if connu:
        ligne_utile(texte, "ERROR", "[OAUTH CALLBACK]", "(malformed id)")


@pytest.mark.parametrize("clé,valeur", [("usage_point_id", "01234567890123;12345678901234"), ("autorisation_id", "4321")])
async def test_callback_oauth_saisie_conforme(api, compte, journal, monkeypatch, clé, valeur):  # noqa: F811
    """Un identifiant bien formé reste écrit : il sert à diagnostiquer un consentement perdu."""
    monkeypatch.setattr(oauth, "get_current_user_optional", AsyncMock(return_value=None))
    réponse = await api.client.get("/oauth/callback", params={clé: valeur})
    assert réponse.status_code == 307
    ligne_utile(journal.tout(), "DEBUG", "[OAUTH CALLBACK]", valeur)


NOTIFICATIONS = {
    "nouvelle": lambda c, u: energy_offers.send_contribution_notification(c, u, None),
    "lot": lambda c, u: energy_offers.send_batch_contribution_notification([c], u, None),
    "rejet": lambda c, u: energy_offers.send_rejection_notification(c, u, "motif"),
    "lot-rejeté": lambda c, u: energy_offers.send_batch_rejection_notification([c], u, "motif"),
    "lot-approuvé": lambda c, u: energy_offers.send_batch_approval_notification([c], u),
    "question": lambda c, u: energy_offers.send_info_request_notification(c, u, "précision ?"),
}


@pytest.mark.parametrize("statut", [200, 500])
@pytest.mark.parametrize("cas", NOTIFICATIONS)
async def test_notification_contribution(journal, monkeypatch, cas, statut):
    """Un refus de Mailgun ne lève rien : une exception changerait `email_errors` dans la réponse des lots."""
    destinataires = []

    def répondre(requête):
        destinataires.extend(parse_qs(requête.content.decode())["to"])
        return httpx.Response(statut)

    simuler_http(monkeypatch, email, répondre)
    monkeypatch.setattr(energy_offers, "email_service", email.EmailService())
    monkeypatch.setattr(settings, "ADMIN_EMAILS", f"{ADRESSE}, {INCONNUE}")
    auteur = User(id="5d0c1c52-6a0e-4c39-9d5e-0b7f3f0a9a11", email=CIBLE)
    contribution = OfferContribution(
        id="contribution-331",
        contribution_type="NEW_OFFER",
        offer_name="Offre fictive",
        offer_type="BASE",
        price_sheet_url="https://fiche.test/prix.pdf",
        created_at=datetime.now(UTC),
    )
    await NOTIFICATIONS[cas](contribution, auteur)
    vers_admins = cas in ("nouvelle", "lot")
    assert destinataires == ([ADRESSE, INCONNUE] if vers_admins else [CIBLE])
    texte = journal.tout()
    sans_adresse(texte)
    lignes = [ligne for ligne in texte.splitlines() if "src.routers.energy_offers" in ligne]
    niveau = "INFO" if statut == 200 else "WARNING"
    for repère in ("1/2", "2/2") if vers_admins else (auteur.id,):
        ligne_utile("\n".join(lignes), niveau, "[CONTRIBUTION]", repère)
    if statut == 500:
        assert not any(re.search(r"\bsent\b|envoyée", ligne) for ligne in lignes), lignes


async def test_vérification_adresse(api, compte, journal):  # noqa: F811
    jeton = "M8v4Fw-verification"
    api.db.add(EmailVerificationToken(user_id=compte.id, token=jeton, expires_at=échéance()))
    await api.db.commit()
    réponse = await api.client.get("/accounts/verify-email", params={"token": jeton})
    assert réponse.status_code == 200 and réponse.json()["success"]
    vérifier_route(journal, "[EMAIL_VERIFICATION]", compte)


async def test_réinitialisation(api, compte, journal):  # noqa: F811
    jeton = "V4r2Mk-reinitialisation"
    api.db.add(PasswordResetToken(user_id=compte.id, token=jeton, expires_at=échéance()))
    await api.db.commit()
    réponse = await api.client.post("/accounts/reset-password", json={"token": jeton, "new_password": NOUVEAU})
    assert réponse.status_code == 200 and réponse.json()["success"]
    vérifier_route(journal, "[RESET_PASSWORD]", compte)


@pytest.fixture
async def connecté(api, compte):  # noqa: F811
    compte.email_verified = True
    await api.db.commit()
    api.client.cookies.set("access_token", accounts.create_access_token(data={"sub": compte.id}))
    return compte


async def test_changement_mot_de_passe(api, connecté, journal):  # noqa: F811
    async def changer(ancien):
        réponse = await api.client.post(
            "/accounts/update-password", json={"old_password": ancien, "new_password": NOUVEAU}
        )
        assert réponse.status_code == 200
        return réponse.json()

    refus = await changer("ancien-incorrect")
    assert not refus["success"] and refus["error"]["code"] == "INVALID_PASSWORD"
    assert (await changer(MOT_DE_PASSE))["success"]
    texte = journal.tout()
    sans_adresse(texte)
    for niveau in ("WARNING", "INFO"):
        ligne_utile(texte, niveau, "[UPDATE_PASSWORD]", connecté.id)


async def test_partage_administrateur(api, connecté, journal):  # noqa: F811
    réponse = await api.client.post("/accounts/toggle-admin-sharing")
    assert réponse.status_code == 200 and réponse.json()["data"]["admin_data_sharing"] is True
    vérifier_route(journal, "[ADMIN_SHARING]", connecté)


@pytest.mark.parametrize("cas", ["non-admin", "cible-absente", "sans-partage", "succès"])
async def test_impersonation(api, compte, journal, cas):  # noqa: F811
    compte.is_admin = cas != "non-admin"
    cible = User(
        id="92a7ad21-33f2-4c72-83c0-57ac275cf311",
        email=CIBLE,
        client_id="proprietaire",
        client_secret="secret-cible",
        hashed_password=compte.hashed_password,
        admin_data_sharing=cas != "sans-partage",
    )
    if cas != "cible-absente":
        api.db.add(cible)
    await api.db.commit()
    requête = Request({"type": "http", "headers": [(b"x-impersonate-user-id", cible.id.encode())]})
    résultat = await get_impersonation_context(requête, compte, api.db)
    assert résultat is (cible if cas == "succès" else None)
    texte = journal.tout()
    sans_adresse(texte)
    ligne_utile(texte, "[IMPERSONATION]", "INFO" if cas == "succès" else "WARNING", compte.id, cible.id)


@pytest.mark.parametrize("admin", [False, True])
async def test_impersonation_en_tête_non_conforme(api, compte, journal, admin):  # noqa: F811
    """L'en-tête est une saisie du client : seul un identifiant de la forme attendue est recopié."""
    compte.is_admin = admin
    await api.db.commit()
    requête = Request({"type": "http", "headers": [(b"x-impersonate-user-id", CIBLE.encode())]})
    assert await get_impersonation_context(requête, compte, api.db) is None
    texte = journal.tout()
    sans_adresse(texte)
    ligne_utile(texte, "WARNING", "[IMPERSONATION]", compte.id)


async def test_amorçage_administrateurs(api, compte, journal, monkeypatch):  # noqa: F811
    rôle = Role(name="admin", display_name="Administrateur")
    api.db.add(rôle)
    await api.db.commit()
    monkeypatch.setattr(settings, "ADMIN_EMAILS", f"{compte.email},{INCONNUE}")
    await sync_admin_users(api.db)
    await api.db.refresh(compte)
    assert compte.is_admin and compte.role_id == rôle.id
    texte = journal.tout()
    sans_adresse(texte)
    ligne_utile(texte, "[SEED]", "Admin role assigned", compte.id)


def test_représentation_utilisateur():
    compte = User(id="ac77244e-c185-4cde-883c-99318e606c72", email=ADRESSE)
    texte = repr(compte)
    sans_adresse(texte)
    assert compte.id in texte
