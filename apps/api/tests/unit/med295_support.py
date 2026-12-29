"""Contrats fictifs divergents du compte et du relevé quotidien."""

from copy import deepcopy

from sqlalchemy import select

from src.models import PDL
from src.models.client_mode import ContractData
from src.routers import pdl as route
from src.services.exporters.home_assistant import HomeAssistantExporter

from .med294_support import HC, LOCAL, PRM

P = "subscribed_power"
H = "offpeak_hours"
DATE = "2026-01-03"
ENEDIS = ["23:54-08:54"]
MIN_ENEDIS = [[1434, 534]]
MIN_COMPTE = [[1350, 390]]


def marque(valeur, reference=None, jour=DATE):
    entree = {"at": jour, "value": valeur}
    if reference is not None:
        entree["enedis"] = reference
    return entree


async def compte(banc, puissance=6, heures=HC):
    banc.passerelle.pdl.update({P: puissance, H: deepcopy(heures)})
    async with banc.sessions() as db:
        pdl = await db.get(PDL, LOCAL)
        pdl.subscribed_power = puissance
        pdl.offpeak_hours = deepcopy(heures)
        await db.commit()


async def contrat(banc, puissance=9, plages=ENEDIS):
    async with banc.sessions() as db:
        ligne = (await db.scalars(select(ContractData).where(ContractData.usage_point_id == PRM))).one_or_none()
        if ligne is None:
            ligne = ContractData(usage_point_id=PRM)
            db.add(ligne)
        ligne.subscribed_power = puissance
        ligne.offpeak_hours = {"ranges": plages} if plages else None
        await db.commit()


def donnees(reponse):
    assert reponse.status_code == 200, reponse.text
    assert reponse.json()["success"] is True
    return reponse.json()["data"]


async def page(banc, liste=False):
    # La liste et le détail utilisent le même utilisateur fictif que le PATCH.
    app = banc.client._transport.app
    app.dependency_overrides[route.get_current_user] = app.dependency_overrides[route.require_not_demo]
    resultat = donnees(await banc.client.get("/pdl" if liste else f"/pdl/{LOCAL}"))
    return resultat[0] if liste else resultat


async def export(banc):
    async with banc.sessions() as db:
        _, plages, puissance = await HomeAssistantExporter({})._get_pdl_contract_info(db, PRM)
        return puissance, set(plages)
