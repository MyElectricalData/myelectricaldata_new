"""Origine des valeurs utilisées pour calculer les périodes et le coût publié."""

import json
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.models import EnergyOffer
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import ranges_for_day
from src.services.statistics import StatisticsService

from .med293_support import DAYS, PRM, client_local as client_local, releves
from .med295_support import H, P, marque


@pytest.mark.parametrize(
    "marques,puissance,plages",
    [
        ({}, 9, {(1380, 420)}),
        ({P: marque(6), H: marque([[0, 300]])}, 6, {(1380, 420)}),
        ({P: marque(12), H: marque([[1200, 480]])}, 9, {(1200, 480)}),
    ],
    ids=["sans-marque", "plages-perimees", "puissance-perimee"],
)
async def test_contrat_effectif_par_champ_et_format_herite(client, marques, puissance, plages):
    client.pdl.subscribed_power = 6
    client.pdl.offpeak_hours = {"default": "20h00-08h00", **({"manual": marques} if marques else {})}
    await client.db.commit()
    _, horaires, kva = await HomeAssistantExporter({})._get_pdl_contract_info(client.db, PRM)
    assert (kva, set(horaires)) == (puissance, plages)


async def test_sans_contrat_les_exports_relisent_le_compte(client):
    await client.db.delete(client.contrat)
    client.pdl.subscribed_power = 6
    client.pdl.offpeak_hours = {"ranges": ["20:00-08:00"]}
    await client.db.commit()
    _, horaires, kva = await HomeAssistantExporter({})._get_pdl_contract_info(client.db, PRM)
    assert (kva, set(horaires)) == (6, {(1200, 480)})


@pytest.mark.parametrize(
    "offre,ete,jours",
    [
        (None, {(720, 840)}, {6}),
        ("TEMPO", {(1320, 360)}, set()),
        ("ZEN_FLEX", {(780, 1080), (1200, 480)}, set()),
    ],
)
async def test_priorite_du_calendrier_local_et_des_grilles_fournisseur(client, offre, ete, jours):
    if offre == "ZEN_FLEX":
        client.db.add(
            EnergyOffer(
                id=offre, provider_id="edf", name="Offre fictive", offer_type=offre, subscription_price=10, power_kva=9
            )
        )
        await client.db.flush()
    client.pdl.selected_offer_id = offre
    client.pdl.offpeak_hours = {
        "ranges": ["01:00-04:00"],
        "manual": {H: marque([[60, 240]])},
        "seasons": {"summer": ["12:00-14:00"]},
        "full_offpeak_weekdays": [6],
    }
    client.contrat.offpeak_hours = {
        "ranges": ["23:00-07:00"],
        "seasons": {"summer": ["03:00-05:00"]},
        "full_offpeak_weekdays": [2],
    }
    await client.db.commit()
    profil, plages, _ = await HomeAssistantExporter({})._get_pdl_contract_info(client.db, PRM)
    assert set(ranges_for_day(plages, date(2026, 7, 1))) == ete
    assert profil.full_offpeak_days == jours


async def test_tous_les_jours_decoches_ne_reprend_pas_ceux_du_contrat(client):
    client.pdl.offpeak_hours = {"ranges": ["01:00-04:00"], "full_offpeak_weekdays": []}
    client.contrat.offpeak_hours = {"ranges": ["23:00-07:00"], "full_offpeak_weekdays": [6]}
    await client.db.commit()
    profil, _, _ = await HomeAssistantExporter({})._get_pdl_contract_info(client.db, PRM)
    assert profil.full_offpeak_days == frozenset()


@pytest.mark.parametrize("manuelle", [False, True], ids=["sans-marque", "saisie"])
async def test_repli_tarif_bleu_reste_sur_la_puissance_du_compte(client, manuelle):
    """Témoin : ce repli lit déjà le PDL. Une saisie marquée y est égale, et sans marque rien ne change."""
    client.pdl.subscribed_power = 6
    if manuelle:
        client.pdl.offpeak_hours = {**client.pdl.offpeak_hours, "manual": {P: marque(6)}}
    client.db.add(
        EnergyOffer(
            id="six",
            provider_id="edf",
            name="Tarif Bleu",
            offer_type="HC_HP",
            power_kva=6,
            subscription_price=10,
            hc_price=0.4,
            hp_price=0.5,
        )
    )
    # Une seule heure pleine de 1 kWh, le coût de la carte identifie la grille choisie.
    await releves(client.db, DAYS[-1], range(12, 13), quotidien=False)
    mqtt = MagicMock(publish=AsyncMock())
    await HomeAssistantExporter({})._export_linky_card_stats(mqtt, StatisticsService(client.db), client.db, PRM)
    attributs = [
        json.loads(a.kwargs["payload"]) for a in mqtt.publish.await_args_list if a.args[0].endswith("/attributes")
    ]
    couts = [float(a["dailyweek_cost"].split(",")[0]) for a in attributs if "dailyweek_cost" in a]
    assert couts == pytest.approx([0.50])
