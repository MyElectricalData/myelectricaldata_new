"""MED-336, envoi d’un lien par un administrateur et choix du mot de passe."""

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import PasswordResetToken, User
from src.models.database import get_db

from .med287_aide import MDP
from .med336_support import (  # noqa: F401
    CIBLE,
    INCONNU,
    NOUVEAU,
    Administration,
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


async def envoyer(gestion: Administration, numéro: int = 1) -> str:
    données = succès(await gestion.bouton())
    jeton = await gestion.vérifier_lien(gestion.cible, numéro)
    assert données.get("email_sent") is True
    return jeton


async def test_mot_de_passe_oublié(gestion):
    succès(await gestion.banc.poster("forgot-password", email=CIBLE))
    assert len(gestion.mail.messages) == 1
    message = gestion.mail.messages[0]
    assert message.get("to") == [CIBLE]
    assert message.get("subject") == ["Réinitialisation de votre mot de passe - MyElectricalData"]
    for format_mail in ("html", "text"):
        assert "Vous avez demandé à réinitialiser votre mot de passe" in "".join(message.get(format_mail, []))


async def test_ancien_mot_de_passe_valable_jusqu_au_choix(gestion):
    jeton = await envoyer(gestion)
    await gestion.vérifier_journal(gestion.cible)
    compte = await gestion.compte()
    assert compte.hashed_password == gestion.cible.hashed_password
    assert compte.client_secret == gestion.cible.client_secret
    assert compte.is_active is True
    succès(await gestion.connexion(MDP))
    succès(await gestion.choisir(jeton))
    refus(await gestion.connexion(MDP), "INVALID_CREDENTIALS")
    succès(await gestion.connexion(NOUVEAU))
    refus(await gestion.choisir(jeton), "INVALID_TOKEN")


async def test_second_envoi_remplace_le_premier(gestion):
    ancien = await envoyer(gestion)
    récent = await envoyer(gestion, 2)
    assert ancien != récent
    refus(await gestion.choisir(ancien), "INVALID_TOKEN")
    succès(await gestion.choisir(récent))
    succès(await gestion.connexion(NOUVEAU))


async def test_envois_simultanés_un_seul_lien_valable(gestion, application, monkeypatch):  # noqa: F811
    prêts = []
    ensemble = asyncio.Event()

    class SessionConcurrente(AsyncSession):
        async def commit(self) -> None:
            # Ancien lien effacé, nouveau pas encore écrit : laisser à l'autre envoi le temps d'en être là
            if any(isinstance(objet, PasswordResetToken) for objet in self.new):
                prêts.append(self)
                if len(prêts) == 2:
                    ensemble.set()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(ensemble.wait(), timeout=1)
            await super().commit()

    async def session():
        async with SessionConcurrente(gestion.banc.engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setitem(application.dependency_overrides, get_db, session)
    for réponse in await asyncio.gather(gestion.bouton(), gestion.bouton()):
        assert succès(réponse).get("email_sent") is True
    assert len(prêts) == len(gestion.mail.messages) == 2
    async with gestion.banc.sessions() as db:
        requête = select(PasswordResetToken).where(PasswordResetToken.user_id == gestion.cible.id)
        assert len((await db.scalars(requête)).all()) == 1


async def test_renvoi_après_expiration(gestion):
    ancien = await envoyer(gestion)
    async with gestion.banc.sessions() as db:
        expiration = datetime.now(UTC) - timedelta(minutes=1)
        requête = update(PasswordResetToken).where(PasswordResetToken.token == ancien)
        await db.execute(requête.values(expires_at=expiration))
        await db.commit()
    refus(await gestion.choisir(ancien), "TOKEN_EXPIRED")
    récent = await envoyer(gestion, 2)
    assert récent != ancien
    succès(await gestion.choisir(récent))
    succès(await gestion.connexion(NOUVEAU))


async def test_compte_désactivé(gestion):
    async with gestion.banc.sessions() as db:
        await db.execute(update(User).where(User.id == gestion.cible.id).values(is_active=False))
        await db.commit()
    jeton = await envoyer(gestion)
    assert (await gestion.compte()).is_active is False
    succès(await gestion.choisir(jeton))
    assert (await gestion.compte()).is_active is False
    refus(await gestion.connexion(NOUVEAU), "USER_INACTIVE")


async def test_utilisateur_inconnu(gestion):
    refus(await gestion.bouton(INCONNU), "USER_NOT_FOUND")
    assert not gestion.mail.messages


@pytest.mark.parametrize("statut", [401, 500, "transport"])
async def test_échec_du_renvoi(gestion, monkeypatch, statut):
    gestion.mail.configurer(monkeypatch, statut)
    données = succès(await gestion.bouton())
    assert données.get("email_sent") is False
    if statut != 401:
        assert len(gestion.mail.messages) == 1
    assert (await gestion.compte()).hashed_password == gestion.cible.hashed_password
    await gestion.vérifier_journal(gestion.cible, envoyé=False)
