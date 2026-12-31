"""Contrôles communs aux décisions par lot."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from src.models import OfferContribution
from src.routers import energy_offers

from .med312_support import FEVRIER, JANVIER

operations = pytest.mark.parametrize("operation", ["bulk-approve", "bulk-reject"])
NOMS = {"a": "Soleil des Alpilles", "b": "Brise du Morvan", "c": "Clarté des Vosges"}
NOTIFICATIONS = (
    energy_offers.send_rejection_notification,
    energy_offers.send_batch_rejection_notification,
    energy_offers.send_batch_approval_notification,
)


async def preparer(banc, monkeypatch, ids="abc", autre_auteur=None):
    for i in ids:
        await banc.proposer(i, NOMS[i])
    banc.destinataires = {}
    async with banc.sessions.begin() as db:
        for jour, i in enumerate(ids, 1):
            auteur = banc.moderateur if i == autre_auteur else banc.auteur
            banc.destinataires[i] = auteur.email
            offre = await db.get(OfferContribution, i)
            offre.contributor_user_id = auteur.id
            offre.created_at = JANVIER.replace(day=jour)
            if i == "c":
                offre.offer_type = "HC_HP"

    banc.envois = []

    async def relever(to_email, subject, html_content, text_content):
        async with banc.sessions() as db:
            offres = await db.scalars(select(OfferContribution))
            banc.envois.append((to_email, subject, html_content, text_content, {o.id: o for o in offres}))
        return True

    for fonction in NOTIFICATIONS:
        monkeypatch.setattr(energy_offers, fonction.__name__, fonction)
    banc.mail = AsyncMock(side_effect=relever)
    monkeypatch.setattr(energy_offers.email_service, "send_email", banc.mail)


def panne_python(monkeypatch):
    appliquer = energy_offers.apply_contribution_changes

    async def appliquer_puis_echouer(contribution, db, reviewer_id):
        resultat = await appliquer(contribution, db, reviewer_id)
        if contribution.id == "b":
            await db.flush()
            raise ValueError("Échec après écriture de b")
        return resultat

    monkeypatch.setattr(energy_offers, "apply_contribution_changes", appliquer_puis_echouer)


def succes(reponse):
    assert reponse.status_code == 200, reponse.text
    corps = reponse.json()
    assert corps["success"] is True, corps
    return corps["data"]


async def verifier_annulation(banc, reponse):
    assert reponse.status_code == 200, reponse.text
    corps = reponse.json()
    assert corps["success"] is False, corps
    assert corps["error"]["code"] == "DATABASE_ERROR"
    banc.mail.assert_not_called()
    await banc.verifier([(i, NOMS[i], "pending", None) for i in "abc"], [])


def verifier_mails(banc, traitees, statut):
    groupes = {}
    for i in traitees:
        groupes.setdefault(banc.destinataires[i], []).append(i)
    assert banc.mail.await_count == len(banc.envois) == len(groupes)
    for adresse, sujet, html, texte, offres in banc.envois:
        ids = groupes.pop(adresse)
        for i in traitees:
            assert (offres[i].status, offres[i].reviewed_by) == (statut, banc.admin.id)
        if statut == "rejected" and len(ids) == 1:
            assert "Contribution rejetée" in sujet and NOMS[ids[0]] in sujet
        else:
            assert sujet.startswith(f"{len(ids)} contribution")
        for contenu in (html, texte):
            if statut == "rejected":
                assert "Tarif incorrect" in contenu
            for i, nom in NOMS.items():
                assert (nom in contenu) == (i in ids)
                if i in ids:
                    assert offres[i].offer_type in contenu
                    assert offres[i].created_at.strftime("%d/%m/%Y à %H:%M") in contenu


async def verifier_lot(banc, reponse, operation, traitees="ac", *, echec=True, ignorees=0, b_approuvee=False):
    donnees = succes(reponse)
    statut = "approved" if operation == "bulk-approve" else "rejected"
    decisions = []
    grilles = []
    for i in banc.destinataires:
        etat = statut if i in traitees else "pending"
        if i == "b" and b_approuvee:
            etat = "approved"
        decisions.append((i, NOMS[i], etat, None if etat == "pending" else banc.admin.id))
        if etat == "approved":
            grilles.extend((NOMS[i], kva, FEVRIER, None) for kva in (6, 9))
    await banc.verifier(decisions, grilles)
    assert donnees["email_errors"] is None
    verifier_mails(banc, traitees, statut)
    assert (donnees["processed"], donnees["skipped"]) == (len(traitees), ignorees + int(echec))
    message = donnees["message"]
    if len(traitees) == 2:
        assert "2 contributions traitées" in message
    if echec:
        (erreur,) = donnees["errors"]
        assert erreur["contribution_id"] == "b"
        assert isinstance(erreur["error"], str) and erreur["error"].strip()
        assert "en échec" in message
        if not ignorees:
            assert "déjà traitée" not in message
    else:
        assert donnees["errors"] is None
        assert "en échec" not in message
    if ignorees:
        assert "ignorée" in message
