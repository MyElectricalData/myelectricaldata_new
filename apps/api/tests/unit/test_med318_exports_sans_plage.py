# ruff: noqa: F811
"""MED-318, partage HC/HP des exports sans plage habituelle et reprise après mise à jour."""

import json
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import insert

from src.models import PDL
from src.models.client_mode import ConsumptionData, DataGranularity
from src.services.exporters import victoriametrics
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.mqtt import MQTTExporter
from src.services.exporters.victoriametrics import hchp_fingerprint
from src.services.statistics import StatisticsService

from .med293_support import client_local as client_local
from .test_med253_vm_hchp import HCHP, exporteur, lire_ligne, serie, verifier_champs
from .test_med311_passage_de_version import (
    CONSO,
    CURSEUR,
    FERIE,
    HC_MIDI,
    HC_NUIT,
    JOUR_ENTIER,
    MER_18,
    MIDI,
    SAMEDI,
    ajouter_courbe,
    ancien_etat,
    catalogue as catalogue,
    choisir,
    figer as figer_passage,
    importer as importer,
    jour_ha,
    passage as passage,
    verifier_points,
    verifier_reprise,
)
from .test_med311_regles_fournisseur import (
    EDF_HC,
    OCTOPUS,
    OFFRES_HCHP,
    OHM,
    PARIS,
    PRM,
    SEMAINE_OHM,
    TABLE,
    courbe_demi_horaire,
    db as db,
    figer,
    installer,
    moteur as moteur,
    plages_page_euro,
    publication as publication,
    releves,
    verifier_heures,
    verifier_panneau,
)

EMPREINTES = json.loads((Path(__file__).parents[1] / "fixtures" / "hchp_fingerprints.json").read_text(encoding="utf-8"))
SANS = "sans plage"
MERCREDI = "mercredi coché creux, sans plage"
ETE = "été seul, mercredi coché creux, sans plage"
HIVER = "hiver seul, mercredi coché creux, sans plage"
SANS_PLAGE = [nom for nom, compteur in TABLE["meters"].items() if not (compteur or {}).get("ranges")]
OPTION_HC = "sans offre, option HC_HP"
OPTION_NUIT = "sans offre, option HC_NUIT_WEEKEND"
REFERENCES = {OPTION_HC: OCTOPUS, OPTION_NUIT: OHM}


async def configurer(db, offre, compteur):
    if offre.startswith("sans offre, option "):
        option = offre.removeprefix("sans offre, option ")
        plages = TABLE["meters"][compteur]
        db.add(PDL(user_id="client", usage_point_id=PRM, pricing_option=option, offpeak_hours=plages))
        await db.flush()
    else:
        await installer(db, offre, compteur)


class HeureParis(datetime):
    """Simule le fuseau local du processus VM sans consulter celui du système à chaque demi-heure."""

    def timestamp(self):
        if self.tzinfo is None:
            return self.replace(tzinfo=PARIS).timestamp()
        return super().timestamp()


@pytest.mark.parametrize(
    "offre,compteur",
    [(o, c) for o in OFFRES_HCHP for c in TABLE["meters"]] + [(o, c) for o in REFERENCES for c in SANS_PLAGE],
)
async def test_vm_plages_page_euro(db, monkeypatch, offre, compteur):
    monkeypatch.setattr(victoriametrics, "datetime", HeureParis)
    await configurer(db, offre, compteur)
    vm = exporteur()
    tarif = await vm._hchp_tariff(db, PRM)
    if EMPREINTES[offre][compteur][0] is None:
        assert tarif is None
        return

    assert tarif is not None
    plages = plages_page_euro(REFERENCES.get(offre, offre), compteur)
    await courbe_demi_horaire(db, plages)
    lignes = [lire_ligne(texte) async for lot in vm._iter_hchp_lines(db, PRM, *tarif) for texte in lot]
    kwh = defaultdict(float)
    for ligne in serie(lignes, HCHP):
        instant = datetime.fromtimestamp(ligne.timestamp / 1e9, PARIS)
        for periode in ("hc", "hp"):
            kwh[instant.date(), instant.hour, periode] += ligne.champs[f"{periode}_kwh"]
    verifier_heures(plages, kwh)


async def quotidiens(db, jours):
    await db.execute(
        insert(ConsumptionData),
        [dict(usage_point_id=PRM, date=j, granularity=DataGranularity.DAILY, value=24000) for j in jours],
    )


@pytest.mark.parametrize("offre", ["HC_HP", OHM, EDF_HC])
@pytest.mark.parametrize("compteur", SANS_PLAGE)
async def test_panneau_quotidien_seul(db, offre, compteur):
    await installer(db, offre, compteur)
    plages = plages_page_euro(offre, compteur)
    await quotidiens(db, plages)
    await verifier_panneau(db, plages)


@pytest.mark.parametrize("offre,compteur", [(o, c) for o, compteurs in EMPREINTES.items() for c in compteurs])
async def test_empreintes_vm(db, offre, compteur):
    await configurer(db, offre, compteur)
    tarif = await exporteur()._hchp_tariff(db, PRM)
    actuelle = avant_regle = None
    if tarif is not None:
        actuelle = hchp_fingerprint(*tarif)
        _, plages = tarif
        if hasattr(plages, "meter_profile") and hasattr(plages, "meter"):
            avant_regle = hchp_fingerprint(plages.meter_profile, plages.meter)
    assert [actuelle, avant_regle] == EMPREINTES[offre][compteur]


@pytest.mark.parametrize("offre", ["HC_HP", OCTOPUS, OPTION_HC])
async def test_sans_plage_seul_le_panneau_estime(db, offre):
    await configurer(db, offre, SANS)
    jour = date(2026, 7, 13)
    await releves(db, [jour])
    assert await exporteur()._hchp_tariff(db, PRM) is None
    assert await HomeAssistantExporter({})._get_hp_hc_summary(db, PRM, jour) is None
    await verifier_panneau(db, {jour: "00:00-06:00 22:00-24:00"})


JUILLET = date(2026, 7, 19)
NOVEMBRE = date(2026, 11, 22)
SEMAINES = pytest.mark.parametrize(
    "offre,compteur,dimanche,hc,hp",
    [
        ("HC_HP", MERCREDI, JUILLET, 24, 144),
        (OCTOPUS, MERCREDI, JUILLET, 24, 144),
        (OHM, MERCREDI, JUILLET, 72, 96),
        (OHM, SANS, JUILLET, 88, 80),
        (OPTION_NUIT, SANS, JUILLET, 88, 80),
        ("HC_HP", ETE, NOVEMBRE, 24, 144),
        (EDF_HC, ETE, NOVEMBRE, 72, 96),
        (OHM, HIVER, JUILLET, 72, 96),
        (EDF_HC, HIVER, JUILLET, 96, 72),  # Le mardi 14 est aussi creux chez EDF.
    ],
)


async def semaine(db, offre, compteur, dimanche):
    await configurer(db, offre, compteur)
    await releves(db, [dimanche - timedelta(days=i) for i in range(7)])


@SEMAINES
async def test_resume_semaine(db, offre, compteur, dimanche, hc, hp):
    await semaine(db, offre, compteur, dimanche)
    resume = await HomeAssistantExporter({})._get_hp_hc_summary(db, PRM, dimanche)
    assert resume is not None
    assert (resume.get("this_week_hc_kwh"), resume.get("this_week_hp_kwh")) == (hc, hp)


@SEMAINES
async def test_publication_mqtt(db, monkeypatch, offre, compteur, dimanche, hc, hp):
    figer(monkeypatch, dimanche)
    await semaine(db, offre, compteur, dimanche)
    mqtt = MQTTExporter({"broker": "mqtt.invalid"})
    connexion = AsyncMock()
    monkeypatch.setattr(mqtt, "_get_mqtt_client", AsyncMock(return_value=connexion))
    resultat = await mqtt.run_full_export(db, [PRM])
    assert not resultat["errors"]
    messages = [
        json.loads(appel.kwargs["payload"])
        for appel in connexion.__aenter__.return_value.publish.await_args_list
        if appel.args[0] == f"myelectricaldata/{PRM}/consumption/stats"
    ]
    assert len(messages) == 1
    stats = messages[0]
    assert (stats.get("this_week_hc_kwh"), stats.get("this_week_hp_kwh")) == (hc, hp)


LUNDI_OHM = pytest.mark.parametrize(
    "compteur,kwh,couts",
    [
        (SANS, (8, 16), SEMAINE_OHM),
        ("22h-6h", (8, 16), SEMAINE_OHM),
        (HIVER, (0, 24), (5.76, 0, 5.76)),
    ],
)


@LUNDI_OHM
async def test_carte_linky_ohm(db, monkeypatch, publication, compteur, kwh, couts):
    figer(monkeypatch, date(2026, 7, 14))
    await installer(db, OHM, compteur)
    await releves(db, [date(2026, 7, 13)])
    await HomeAssistantExporter({})._export_linky_card_stats(MagicMock(), StatisticsService(db), db, PRM)
    carte = publication.await_args.kwargs["attributes"]
    assert (carte["yesterday_HC"], carte["yesterday_HP"]) == kwh
    assert carte["daily_cost"] == pytest.approx(couts[0])
    assert tuple(float(carte[cle].split(",")[0]) for cle in ("dailyweek_HC", "dailyweek_HP")) == kwh
    cles = ("dailyweek_cost", "dailyweek_costHC", "dailyweek_costHP")
    assert [float(carte[cle].split(",")[0]) for cle in cles] == pytest.approx(couts)


@LUNDI_OHM
async def test_capteurs_cout_ohm(db, monkeypatch, publication, compteur, kwh, couts):
    figer(monkeypatch, date(2026, 7, 14))
    await installer(db, OHM, compteur)
    await releves(db, [date(2026, 7, 13)])
    await HomeAssistantExporter({})._export_cost_sensors(MagicMock(), StatisticsService(db), db, PRM)
    capteurs = {
        appel.kwargs["attributes"].get("tariff", "total"): appel.kwargs for appel in publication.await_args_list
    }
    partage = tuple(capteurs[t]["state"] / capteurs[t]["attributes"]["price_kwh"] for t in ("HC", "HP"))
    assert partage == pytest.approx(kwh)
    assert tuple(capteurs[t]["state"] for t in ("total", "HC", "HP")) == pytest.approx(couts)


@pytest.mark.parametrize(
    "offre,identifiant,compteur,heures,jours_creux",
    [
        pytest.param(OHM, "ohm", SANS, HC_NUIT, (SAMEDI,), id="ohm"),
        pytest.param("HC_HP", "HC_HP", ETE, set(), (FERIE, MER_18), id="hc-hp"),
        pytest.param(EDF_HC, "edf", ETE, set(), (FERIE, SAMEDI, MER_18), id="edf"),
    ],
)
async def test_vm_mise_a_jour(catalogue, passage, offre, identifiant, compteur, heures, jours_creux):
    choisir(catalogue, identifiant, TABLE["meters"][compteur])
    # Les autres points récents sont tous un mercredi ou un samedi, entièrement creux chez EDF.
    jeudi = date(2026, 11, 19)
    ajouter_courbe(catalogue, jeudi, [0], mise_a_jour=CURSEUR + timedelta(hours=1))
    premier, etat = await passage(ancien_etat(EMPREINTES[offre][compteur][0]))
    second, _ = await passage(etat)
    assert second == []
    verifier_points(premier[:-1], heures, jours_creux)
    assert premier[-1].timestamp == int(datetime(2026, 11, 19).timestamp() * 1e9)
    hc = 1000 if offre == OHM else 0
    verifier_champs(premier[-1], hc, 1000 - hc)


async def test_vm_changement_de_plages(catalogue, passage):
    choisir(catalogue, "HC_HP", MIDI)
    premier, etat = await passage(ancien_etat(EMPREINTES["HC_HP"]["22h-6h"][0]))
    second, _ = await passage(etat)
    assert second == []
    verifier_points(premier, HC_MIDI, historique=True)


@pytest.mark.parametrize(
    "dernier,quotidien",
    [
        pytest.param(date(2026, 11, 17), False, id="mardi"),
        pytest.param(MER_18, False, id="mercredi"),
        pytest.param(date(2026, 11, 16), True, id="lundi-quotidien"),
    ],
)
async def test_reprise_ha_sans_plage(catalogue, importer, monkeypatch, dernier, quotidien):
    figer_passage(monkeypatch, dernier + timedelta(days=3))
    choisir(catalogue, "HC_HP", TABLE["meters"][MERCREDI])
    jours = [dernier + timedelta(days=i) for i in range(-6, 3)]
    for jour in jours:
        if quotidien and jour == dernier:
            await quotidiens(catalogue.db, [jour])
        else:
            ajouter_courbe(catalogue, jour, range(24))
    await catalogue.db.commit()

    historique = {}
    for jour in jours[:7]:
        jour_ha(historique, jour, JOUR_ENTIER if jour.weekday() == 2 else HC_NUIT, 0.20, 0.30)
    attendu = deepcopy(historique)
    for jour in jours[7:]:
        jour_ha(attendu, jour, JOUR_ENTIER if jour.weekday() == 2 else set(), 0.20, 0.30)

    async def importer_et_verifier_partage(recorder):
        await importer(recorder)
        for jour in jours[7:]:
            partage = tuple(
                sum(
                    point["state"]
                    for instant, point in recorder.rows[f"{CONSO}_{tarif}"].items()
                    if instant.astimezone(PARIS).date() == jour
                )
                for tarif in ("hc", "hp")
            )
            assert partage == ((24, 0) if jour.weekday() == 2 else (0, 24)), jour

    await verifier_reprise(importer_et_verifier_partage, historique, attendu)
