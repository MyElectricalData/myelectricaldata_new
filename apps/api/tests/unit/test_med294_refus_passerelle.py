"""Refus de la passerelle et vérification des écritures incertaines."""

import httpx
import pytest

from .med294_support import HC, PRM, hors_marques

pytest_plugins = ("tests.unit.med294_support",)

PUISSANCE = {"subscribed_power": 9}
SAISIE = {**PUISSANCE, "offpeak_hours": {"ranges": ["02:00-06:00"]}}


def erreur(code):
    return {"success": False, "error": {"code": code, "message": "Erreur simulée"}}


def html(statut):
    return httpx.Response(statut, text="<html>Proxy</html>", headers={"Content-Type": "text/html"})


async def verifier_refus(banc, reponse, statuts, *fragments):
    etat = await banc.etat()
    assert reponse.status_code in statuts
    detail = reponse.json().get("detail")
    assert isinstance(detail, str) and detail.strip()
    for fragment in fragments:
        assert fragment in detail, detail
    assert etat == (6, HC)
    return detail


@pytest.mark.parametrize("methode", ["GET", "PATCH"])
@pytest.mark.parametrize(("statut", "corps", "attendu", "fragments"), [
    (401, {"error": "invalid_client"}, 502, ["MED_CLIENT_ID", "MED_CLIENT_SECRET"]),
    (403, {"detail": "Forbidden"}, 502, ["refus"]),
    (429, {"detail": "Too many requests"}, 429, ["uota"]),
    (200, erreur("RATE_LIMIT_EXCEEDED"), 429, ["uota"]),
])
async def test_authentification_et_quota(banc, methode, statut, corps, attendu, fragments):
    banc.passerelle.panne(methode, httpx.Response(statut, json=corps))
    reponse = await banc.saisir(SAISIE)
    await verifier_refus(banc, reponse, [attendu], *fragments)
    banc.verifier_appels(*(["GET"] if methode == "GET" else ["GET", "PATCH"]))


async def test_absence_du_pdl_distant(banc):
    banc.passerelle.liste.clear()
    reponse = await banc.saisir(SAISIE)
    await verifier_refus(banc, reponse, [404])
    banc.verifier_appels("GET")


@pytest.mark.parametrize("corps", [
    erreur("PDL_NOT_FOUND"), {"success": True}, {"success": True, "data": {}}, {"success": True, "data": []}, [],
    {"success": True, "data": {"usage_point_id": PRM}},
    {"success": True, "data": {"usage_point_id": PRM, "subscribed_power": 6, "offpeak_hours": HC}},
], ids=["refus-metier", "absent", "objet-vide", "liste", "corps-liste", "contrat-absent", "contrat-inchange"])
async def test_patch_sans_confirmation_exploitable(banc, corps):
    banc.passerelle.panne("PATCH", httpx.Response(200, json=corps))
    reponse = await banc.saisir(SAISIE)
    await verifier_refus(banc, reponse, [502])
    banc.verifier_appels("GET", "PATCH")


@pytest.mark.parametrize("incident", [
    httpx.ConnectError("connexion"), httpx.ReadTimeout("lecture"), html(502),
    httpx.Response(200, json=erreur("MAINTENANCE")),
], ids=["connexion", "delai", "html", "sans-liste"])
async def test_lecture_indisponible(banc, incident):
    banc.passerelle.panne("GET", incident)
    reponse = await banc.saisir(SAISIE)
    await verifier_refus(banc, reponse, [502], "indisponible")
    banc.verifier_appels("GET")


async def test_connexion_perdue_avant_le_patch(banc):
    """La saisie n'est jamais partie : l'état n'a rien d'incertain."""
    banc.passerelle.panne("PATCH", httpx.ConnectError("connexion"))
    reponse = await banc.saisir(SAISIE)
    detail = await verifier_refus(banc, reponse, [502], "indisponible")
    assert "incertain" not in detail


async def test_html_502_sur_patch(banc):
    banc.passerelle.panne("PATCH", html(502))
    reponse = await banc.saisir(SAISIE)
    await verifier_refus(banc, reponse, [502, 504])
    methodes = [appel.methode for appel in banc.passerelle.appels]
    assert methodes in (["GET", "PATCH"], ["GET", "PATCH", "GET"])


@pytest.mark.parametrize("incident", ["timeout", "504"])
@pytest.mark.parametrize("issue", ["applique", "absent", "partiel", "illisible"])
async def test_relecture_apres_delai_depasse(banc, incident, issue):
    gw = banc.passerelle
    panne = httpx.ReadTimeout("lecture") if incident == "timeout" else html(504)
    gw.panne("PATCH", panne, apres=issue in {"applique", "illisible"})
    if issue == "partiel":
        gw.pdl["subscribed_power"] = 9
    if issue == "illisible":
        gw.panne("GET", httpx.ConnectError("connexion"), numero=2)
    reponse = await banc.saisir(SAISIE)
    if issue == "applique":
        assert reponse.status_code == 200 and reponse.json()["success"] is True
        assert hors_marques(await banc.etat()) == (9, {**HC, **SAISIE["offpeak_hours"]})
    else:
        detail = await verifier_refus(banc, reponse, [504], "incertain", "ynchronis")
        assert "refus" not in detail.lower()
    banc.verifier_appels("GET", "PATCH", "GET")
