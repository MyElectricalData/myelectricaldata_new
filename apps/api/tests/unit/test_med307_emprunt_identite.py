"""Contrôle du PDL et de la clé de cache lors d'un emprunt d'identité."""

from unittest.mock import AsyncMock, call

import pytest
from sqlalchemy import select

from src.config import settings
from src.models import PDL, Token
from src.routers import enedis
from src.services.cache import cache_service

from .med307_support import autorisation, banc  # noqa: F401

PDL_PROPRIETAIRE = "11111111111111"
PDL_APPELANT = "22222222222222"
CONTRATS = {PDL_PROPRIETAIRE: "contrat du propriétaire", PDL_APPELANT: "contrat de l'appelant"}


@pytest.mark.parametrize(("profil", "partage", "entete", "pdl", "autorise"), [
    pytest.param("moderator", True, True, PDL_PROPRIETAIRE, False, id="moderateur"),
    pytest.param("visitor", True, True, PDL_PROPRIETAIRE, False, id="visiteur"),
    pytest.param("inconnu", True, True, PDL_PROPRIETAIRE, False, id="role_inconnu"),
    pytest.param("orphelin", True, True, PDL_PROPRIETAIRE, False, id="role_orphelin"),
    pytest.param("sans_role", True, True, PDL_PROPRIETAIRE, False, id="sans_role"),
    pytest.param("admin", True, True, PDL_PROPRIETAIRE, True, id="role_admin"),
    pytest.param("is_admin", True, True, PDL_PROPRIETAIRE, True, id="is_admin"),
    pytest.param("courriel", True, True, PDL_PROPRIETAIRE, True, id="courriel_admin"),
    pytest.param("admin", False, True, PDL_PROPRIETAIRE, False, id="sans_partage"),
    pytest.param("moderator", True, True, PDL_APPELANT, True, id="propre_pdl"),
    pytest.param("moderator", True, False, PDL_APPELANT, True, id="sans_entete"),
])
async def test_acces_au_contrat(banc, monkeypatch, profil, partage, entete, pdl, autorise):
    """Le contrat et sa clé suivent le compte qui possède réellement le PDL."""
    proprietaire = await banc.compte("sans_role", nom="proprietaire", partage=partage)
    # Un rôle présent rend observable tout chargement superflu avant le drapeau ou le courriel.
    role = "visitor" if profil in ("is_admin", "courriel") else profil
    appelant = await banc.compte(role, administrateur=profil == "is_admin")
    if profil == "courriel":
        monkeypatch.setattr(settings, "ADMIN_EMAILS", appelant.email)
    async with banc.sessions() as db:
        db.add_all([PDL(usage_point_id=PDL_PROPRIETAIRE, user_id=proprietaire.id),
                    PDL(usage_point_id=PDL_APPELANT, user_id=appelant.id)])
        await db.commit()

    jeton = AsyncMock(return_value={"access_token": "jeton-enedis"})
    contrat = AsyncMock(side_effect=lambda identifiant, token: {"contrat": CONTRATS[identifiant]})
    lecture = AsyncMock(return_value=None)
    ecriture = AsyncMock()
    monkeypatch.setattr(enedis, "_global_token_renewal", None)
    monkeypatch.setattr(enedis.enedis_adapter, "get_client_credentials_token", jeton)
    monkeypatch.setattr(enedis.enedis_adapter, "get_contract", contrat)
    monkeypatch.setattr(enedis.rate_limiter, "increment_and_check", AsyncMock(return_value=(True, 1, 100)))
    monkeypatch.setattr(cache_service, "get", lecture)
    monkeypatch.setattr(cache_service, "set", ecriture)

    headers = {**autorisation(appelant), "X-MED-Format": "2026"}
    if entete:
        headers["X-Impersonate-User-Id"] = proprietaire.id
    repetitions = 2 if profil in ("moderator", "admin") else 1
    reponses = []
    for tour in range(repetitions):
        banc.requetes.clear()
        reponses.append(await banc.client.get(f"/enedis/contract/{pdl}", headers=headers))
        # La lecture du propriétaire par id reste légitime, seul le lookup du Bearer disparaît.
        recherches_secret = [sql for sql in banc.requetes if "WHERE users.client_secret" in sql]
        assert len(recherches_secret) == (1 if tour == 0 else 0)
        if reponses[-1].status_code == 200:
            court_circuit = not entete or profil in ("sans_role", "courriel", "is_admin")
            banc.verifier_lectures_roles(0 if court_circuit else 1)

    for reponse in reponses:
        assert reponse.status_code == 200, reponse.text
        resultat = reponse.json()
        assert resultat["success"] is autorise
        if autorise:
            assert resultat["data"] == {"contrat": CONTRATS[pdl]}
        else:
            assert resultat["error"]["code"] == "ACCESS_DENIED"
            assert CONTRATS[PDL_PROPRIETAIRE] not in reponse.text

    async with banc.sessions() as db:
        assert dict((await db.execute(select(PDL.usage_point_id, PDL.user_id))).all()) == {
            PDL_PROPRIETAIRE: proprietaire.id, PDL_APPELANT: appelant.id,
        }
        jetons_stockes = (await db.scalars(select(Token.access_token))).all()
        assert jetons_stockes == (["jeton-enedis"] if autorise else [])
    if autorise:
        cle = proprietaire.client_secret if pdl == PDL_PROPRIETAIRE else appelant.client_secret
        entree = cache_service.make_cache_key(pdl, "contract")
        jeton.assert_awaited_once()
        assert contrat.await_args_list == [call(pdl, "jeton-enedis")] * repetitions
        assert lecture.await_args_list == [call(entree, cle)] * repetitions
        assert ecriture.await_args_list == [call(entree, {"contrat": CONTRATS[pdl]}, cle)] * repetitions
    else:
        jeton.assert_not_awaited()
        contrat.assert_not_awaited()
        lecture.assert_not_awaited()
        ecriture.assert_not_awaited()
