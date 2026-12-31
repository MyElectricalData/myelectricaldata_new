"""MED-322, exports d'un PDL en EJP : jour inconnu, reprise, passage de version, capteurs et VictoriaMetrics

Semaine d'essai : 1 kWh par heure, un seul jour EJP, le mercredi 18 novembre 2026 (pointe de 7 h à 1 h le jeudi).
"""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from src.models import EjpDay, EnergyOffer
from src.services.exporters import victoriametrics
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.victoriametrics import EJP_PENDING_KEY, hchp_fingerprint
from src.services.exporters.tariff import tariff_profile
from src.services.statistics import StatisticsService

from .med293_support import PRM, client_local as client_local
from .test_med253_vm_hchp import HCHP, exporteur, lire_ligne, serie
from .test_med293_reprise_ha import Recorder
from .test_med311_passage_de_version import (
    CONSO, COUT, HC_NUIT, JOUR_ENTIER, NUIT, ajouter_courbe, ancien_etat, catalogue as catalogue, choisir, figer,
    importer as importer, jour_ha, verifier_reprise,
)

EJP = date(2026, 11, 18)
NORMAL, POINTE = 0.18, 0.43
VEILLE, LENDEMAIN = EJP - timedelta(days=1), EJP + timedelta(days=1)


def normales(jour: date) -> set[int]:
    return set(range(7)) if jour == EJP else set(range(1, 24)) if jour == LENDEMAIN else JOUR_ENTIER


def jours(debut: date, fin: date) -> list[date]:
    return [debut + timedelta(days=n) for n in range((fin - debut).days + 1)]


async def publier(client, *connus: date) -> None:
    for jour in connus:
        client.db.add(EjpDay(id=jour.isoformat(), date=jour, is_peak=jour == EJP))
    await client.db.commit()


@pytest.fixture
async def ejp(catalogue, monkeypatch):
    catalogue.db.add(EnergyOffer(id="ejp", provider_id="edf", name="Tarif Bleu EJP", offer_type="EJP", power_kva=9,
                                 subscription_price=10, ejp_normal=NORMAL, ejp_peak=POINTE))
    await catalogue.db.commit()
    choisir(catalogue, "ejp", NUIT)
    figer(monkeypatch, EJP + timedelta(days=3))
    return catalogue


def exporteur_ha() -> HomeAssistantExporter:
    return HomeAssistantExporter({})


async def heures_par_jour(client) -> dict[str, dict[str, int]]:
    """Nombre d'heures exportées par série et par jour"""
    series = await exporteur_ha()._get_consumption_statistics_by_tariff(client.db, PRM)
    comptes: dict[str, dict[str, int]] = {tag: {} for tag in series}
    for tag, lignes in series.items():
        for ligne in lignes:
            comptes[tag][ligne["start"][:10]] = comptes[tag].get(ligne["start"][:10], 0) + 1
    return comptes


# --- Home Assistant -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("connus", [2, 3, 4], ids=["avant-ejp", "jour-ejp", "lendemain"])
async def test_ha_arret_puis_reprise(ejp, importer, connus):
    """Les séries et le coût s'arrêtent au premier jour inconnu, puis reprennent sans trou ni doublon"""
    semaine = jours(EJP - timedelta(days=2), EJP + timedelta(days=2))
    for jour in semaine:
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, semaine[0] - timedelta(days=1), *semaine[:connus])
    recorder = Recorder()
    await importer(recorder)
    assert max(max(lignes) for lignes in recorder.rows.values() if lignes) < datetime.combine(
        semaine[connus], datetime.min.time(), UTC
    )
    await publier(ejp, *semaine[connus:])
    attendu: dict = {}
    for jour in semaine:
        jour_ha(attendu, jour, normales(jour), NORMAL, POINTE)
    for _ in range(2):
        await importer(recorder)
        assert {cle: lignes for cle, lignes in recorder.rows.items() if lignes}.keys() == attendu.keys()
        for cle, lignes in attendu.items():
            assert recorder.rows[cle].keys() == lignes.keys(), cle
            for instant, point in lignes.items():
                assert recorder.rows[cle][instant] == pytest.approx(point, abs=2e-3), (cle, instant)


@pytest.mark.parametrize("ecart", range(-2, 3))
async def test_ha_passage_de_version(ejp, importer, ecart):
    """Ancien découpage sur 22h-6h, puis la règle EJP : l'historique reste, aucune heure n'est comptée deux fois

    À chaque jour de bascule possible autour du jour EJP, l'ancienne version laisse hc à 23 h et hp à 21 h.
    """
    semaine = jours(EJP - timedelta(days=6), EJP + timedelta(days=2))
    bascule = EJP + timedelta(days=ecart)
    await publier(ejp, semaine[0] - timedelta(days=1), *semaine)
    historique: dict = {}
    for jour in semaine:
        ajouter_courbe(ejp, jour, range(24))
        if jour < bascule:
            jour_ha(historique, jour, HC_NUIT, NORMAL, POINTE)
    attendu = deepcopy(historique)
    for jour in semaine:
        if jour >= bascule:
            jour_ha(attendu, jour, normales(jour), NORMAL, POINTE)
    await verifier_reprise(importer, historique, attendu)


async def test_ha_passage_de_version_en_cours_de_journee(ejp, importer):
    """Ancienne version arrêtée à midi : hc s'arrête à 5 h, hp à 11 h ; les heures 6 à 11 ne passent pas aussi dans hc"""
    await publier(ejp, *jours(EJP - timedelta(days=5), EJP))
    jour = EJP - timedelta(days=3)
    ajouter_courbe(ejp, jour, range(24))
    complet: dict = {}
    jour_ha(complet, jour, HC_NUIT, NORMAL, POINTE)
    midi = datetime.combine(jour, datetime.min.time(), UTC) + timedelta(hours=11)
    recorder = Recorder()
    recorder.rows = {cle: {t: point for t, point in lignes.items() if t < midi} for cle, lignes in complet.items()}
    recorder.metadata = {cle: {"statistic_id": cle, "source": "med311"} for cle in complet}
    await importer(recorder)
    hc, hp = recorder.rows[f"{CONSO}_hc"], recorder.rows[f"{CONSO}_hp"]
    assert not hc.keys() & hp.keys()
    assert len(hc) + len(hp) == 24
    assert len(recorder.rows[COUT]) == 24


async def test_ha_ete_sans_calendrier(ejp):
    for jour in jours(date(2026, 7, 14), date(2026, 7, 15)):
        ajouter_courbe(ejp, jour, range(24))
    assert await heures_par_jour(ejp) == {"hc": {"2026-07-14": 24, "2026-07-15": 24}, "hp": {}}


async def test_ha_hiver_avant_le_calendrier_saute(ejp):
    """Février 2019 ne sera jamais connu : il est sauté, l'été 2019 et la suite sont exportés"""
    for jour in (date(2019, 2, 1), date(2019, 7, 1), VEILLE):
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, VEILLE - timedelta(days=1), VEILLE)
    ha = exporteur_ha()
    ha._export_warnings = []
    series = await ha._get_consumption_statistics_by_tariff(ejp.db, PRM)
    assert {ligne["start"][:10] for ligne in series["hc"]} == {"2019-07-01", VEILLE.isoformat()}
    assert any("novembre 2019" in message for message in ha._export_warnings)


@pytest.mark.parametrize(
    "releves,connus,conserve",
    [
        ((date(2026, 7, 1), VEILLE), (), True),
        ((VEILLE,), (LENDEMAIN,), True),
        ((date(2026, 7, 1),), (), False),
        # Seul le dernier jour manque : l'import complet n'en perd rien, la reprise l'ajoutera
        ((VEILLE, EJP), (VEILLE - timedelta(days=1), VEILLE), False),
        # Un hiver manque au milieu : l'import s'y arrêterait, après avoir effacé tout ce qui suit
        ((date(2025, 7, 1), date(2025, 11, 15), date(2026, 7, 1), VEILLE), (VEILLE - timedelta(days=1), VEILLE), True),
    ],
    ids=["calendrier-vide", "premier-jour-inconnu", "ete-seul", "dernier-jour-inconnu", "trou-au-milieu"],
)
async def test_ha_import_complet_n_efface_pas_sans_calendrier(ejp, releves, connus, conserve):
    for jour in releves:
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, *connus)
    assert await exporteur_ha()._pdls_without_calendar(ejp.db, [PRM]) == ({PRM} if conserve else set())


# --- Capteurs -------------------------------------------------------------------------------------------------------


async def capteurs(client, monkeypatch, methode: str) -> dict[str, dict]:
    publies: dict[str, dict] = {}

    async def publier_capteur(self, client_mqtt, **capteur):
        publies[capteur["unique_id"]] = capteur

    monkeypatch.setattr(HomeAssistantExporter, "_publish_sensor_old_format", publier_capteur)
    await getattr(exporteur_ha(), methode)(None, StatisticsService(client.db), client.db, PRM)
    return publies


@pytest.mark.parametrize(
    "hier,connus,courbe,cout",
    [
        (EJP, True, True, 7 * NORMAL + 17 * POINTE),
        (LENDEMAIN, True, True, 23 * NORMAL + POINTE),
        (VEILLE, True, True, 24 * NORMAL),
        # Sans courbe : tout le jour au prix de la pointe serait plus de deux fois trop cher
        (VEILLE, True, False, 24 * NORMAL),
        (EJP, True, False, None),
        (LENDEMAIN, True, False, None),
        (VEILLE, False, True, None),
        (VEILLE, False, False, None),
    ],
)
async def test_cout_d_hier(ejp, monkeypatch, hier, connus, courbe, cout):
    from src.models.client_mode import ConsumptionData, DataGranularity

    figer(monkeypatch, hier + timedelta(days=1))
    if courbe:
        ajouter_courbe(ejp, hier, range(24))
    ejp.db.add(ConsumptionData(usage_point_id=PRM, date=hier, granularity=DataGranularity.DAILY, value=24000))
    if connus:
        await publier(ejp, *jours(EJP - timedelta(days=3), LENDEMAIN))
    publies = await capteurs(ejp, monkeypatch, "_export_cost_sensors")
    etat = next((c["state"] for cle, c in publies.items() if cle.endswith("_cost")), None)
    assert etat == (None if cout is None else pytest.approx(cout, abs=0.011))


async def test_option_ejp_sans_offre_n_a_pas_de_prix_invente(ejp):
    """Aucune grille EJP en vigueur au catalogue : ni les prix HC/HP du Tarif Bleu ni les valeurs codées en dur"""
    choisir(ejp, None, NUIT)
    ejp.pdl.pricing_option = "EJP"
    ejp.db.expunge(await ejp.db.get(EnergyOffer, "ejp"))
    offre = await ejp.db.get(EnergyOffer, "ejp")
    offre.is_active = False
    await publier(ejp, *jours(EJP - timedelta(days=3), EJP))
    assert await exporteur_ha()._get_pdl_prices(ejp.db, PRM, VEILLE) == {}


async def test_carte_linky(ejp, monkeypatch):
    """Jour inconnu : -1 en heures creuses, pleines et coût, jamais toute la journée en pointe"""
    figer(monkeypatch, LENDEMAIN + timedelta(days=1))
    for jour in jours(VEILLE, LENDEMAIN):
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, VEILLE - timedelta(days=1), VEILLE, EJP)
    carte = next(iter((await capteurs(ejp, monkeypatch, "_export_linky_card_stats")).values()))["attributes"]
    assert carte["dailyweek_HC"].split(",")[:3] == ["-1", "7.0", "24.0"]
    assert carte["dailyweek_HP"].split(",")[:3] == ["-1", "17.0", "0.0"]
    assert carte["dailyweek_cost"].split(",")[:3] == ["-1", str(round(7 * NORMAL + 17 * POINTE, 2)), str(24 * NORMAL)]
    assert (carte["yesterday_HC"], carte["yesterday_HP"]) == (-1, -1)


@pytest.mark.parametrize("complet", [True, False])
async def test_carte_linky_pourcentage_de_pointe(ejp, monkeypatch, complet):
    """Part de pointe de l'année : -1 (non disponible) avec un jour inconnu, jamais un pourcentage partiel"""
    figer(monkeypatch, LENDEMAIN + timedelta(days=1))
    for jour in jours(VEILLE, LENDEMAIN):
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, *(j for j in jours(date(2025, 12, 31), LENDEMAIN) if complet or j != EJP))
    carte = next(iter((await capteurs(ejp, monkeypatch, "_export_linky_card_stats")).values()))["attributes"]
    assert carte["peak_offpeak_percent"] == (25.0 if complet else -1)


async def test_totaux_non_publies_avec_un_jour_inconnu(ejp):
    for jour in (VEILLE, EJP, LENDEMAIN):
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, VEILLE - timedelta(days=1), VEILLE, EJP)
    ha = exporteur_ha()
    assert await ha._get_hp_hc_summary(ejp.db, PRM, LENDEMAIN + timedelta(days=1)) is None
    await publier(ejp, LENDEMAIN)
    totaux = await ha._get_hp_hc_summary(ejp.db, PRM, LENDEMAIN + timedelta(days=1))
    assert totaux is not None
    assert (totaux["this_month_hc_kwh"], totaux["this_month_hp_kwh"]) == (24 + 7 + 23, 17 + 1)


# --- VictoriaMetrics ------------------------------------------------------------------------------------------------


@pytest.fixture
async def passe(ejp, monkeypatch):
    """Une passe d'export ; rend {(jour, heure): (Wh hc, Wh hp)}, un point envoyé deux fois fait échouer"""
    client_http = httpx.AsyncClient

    async def lancer(etat, *, echec=False):
        lignes: list = []

        def recevoir(requete):
            lignes.extend(lire_ligne(ligne) for ligne in requete.content.decode().splitlines())
            return httpx.Response(503 if echec else 204)

        monkeypatch.setattr(
            victoriametrics.httpx, "AsyncClient",
            lambda *a, **k: client_http(*a, transport=httpx.MockTransport(recevoir), **k),
        )
        await ejp.db.commit()
        resultat = await exporteur(export_stats=False).run_full_export(ejp.db, [PRM], export_state=deepcopy(etat))
        assert bool(resultat["errors"]) is echec
        points = serie(lignes, HCHP)
        instants = [datetime.fromtimestamp(p.timestamp / 1e9) for p in points]
        assert len(set(instants)) == len(instants)
        return {(i.date(), i.hour): (p.champs["hc_wh"], p.champs["hp_wh"]) for i, p in zip(instants, points)}, resultat["export_state"]

    return lancer


def attendus(*jours_attendus: date) -> dict:
    return {(j, h): (1000, 0) if h in normales(j) else (0, 1000) for j in jours_attendus for h in range(24)}


async def test_vm_calendrier_vide_puis_rempli(ejp, passe):
    """Les jours sautés faute de calendrier partent plus tard, entiers et une seule fois, même après un échec d'envoi"""
    ete = date(2026, 7, 1)
    for jour in (ete, VEILLE, EJP, LENDEMAIN):
        ajouter_courbe(ejp, jour, range(24))
    points, etat = await passe(None)
    assert points == attendus(ete)
    assert etat[EJP_PENDING_KEY] == {PRM: dict.fromkeys((VEILLE.isoformat(), EJP.isoformat(), LENDEMAIN.isoformat()))}

    await publier(ejp, VEILLE - timedelta(days=1), VEILLE, EJP)
    _, apres_echec = await passe(etat, echec=True)
    assert apres_echec == etat
    points, etat = await passe(etat)
    assert points == attendus(VEILLE, EJP)
    assert etat[EJP_PENDING_KEY] == {PRM: {LENDEMAIN.isoformat(): None}}

    await publier(ejp, LENDEMAIN)
    points, etat = await passe(etat)
    assert points == attendus(LENDEMAIN)
    assert EJP_PENDING_KEY not in etat
    assert (await passe(etat))[0] == {}


async def test_vm_jour_en_attente_recu_pendant_la_passe_envoye_une_fois(ejp, passe):
    """Courbe complétée après coup d'un jour en attente : ni doublon entre rattrapage et différentiel, ni heure perdue"""
    ajouter_courbe(ejp, VEILLE, range(12))
    _, etat = await passe(None)
    ajouter_courbe(ejp, VEILLE, range(12, 24), mise_a_jour=datetime.now(UTC) + timedelta(days=1))
    await publier(ejp, VEILLE - timedelta(days=1), VEILLE)
    assert (await passe(etat))[0] == attendus(VEILLE)


@pytest.mark.parametrize("calendrier", [True, False], ids=["calendrier-connu", "calendrier-plus-tard"])
async def test_vm_passage_de_version(ejp, passe, calendrier):
    """Points déjà envoyés dans l'ancien découpage : jamais renvoyés (doublons sur VictoriaMetrics), la suite est en EJP"""
    empreinte = hchp_fingerprint(tariff_profile("EJP"), [(22 * 60, 6 * 60)])
    etat = {**ancien_etat(empreinte), "offer_rules": True}
    curseur = datetime.fromisoformat(etat["cursor"])
    ajouter_courbe(ejp, VEILLE, range(24), mise_a_jour=curseur - timedelta(hours=1))
    ajouter_courbe(ejp, EJP, range(24), mise_a_jour=curseur + timedelta(hours=1))
    connus = (VEILLE - timedelta(days=1), VEILLE, EJP)
    if not calendrier:
        points, etat = await passe(etat)
        assert points == {}
    await publier(ejp, *connus)
    points, etat = await passe(etat)
    assert points == attendus(EJP)
    # Un nouveau jour au calendrier ne renvoie rien
    await publier(ejp, LENDEMAIN)
    assert (await passe(etat))[0] == {}


async def test_vm_passage_de_version_au_milieu_d_un_jour_en_attente(ejp, passe):
    """Matin envoyé par l'ancienne version, suite reçue sans calendrier : seule la suite part, le matin serait en double"""
    empreinte = hchp_fingerprint(tariff_profile("EJP"), [(22 * 60, 6 * 60)])
    etat = {**ancien_etat(empreinte), "offer_rules": True}
    curseur = datetime.fromisoformat(etat["cursor"])
    ajouter_courbe(ejp, VEILLE, range(12), mise_a_jour=curseur - timedelta(hours=1))
    ajouter_courbe(ejp, VEILLE, range(12, 24), mise_a_jour=curseur + timedelta(hours=1))
    for _ in range(2):
        points, etat = await passe(etat)
        assert points == {}
    await publier(ejp, VEILLE - timedelta(days=1), VEILLE)
    points, etat = await passe(etat)
    assert points == {(VEILLE, h): (1000, 0) for h in range(12, 24)}
    assert (await passe(etat))[0] == {}


async def test_vm_rattrapage_signale_les_jours_inconnus(ejp, monkeypatch):
    """Un rattrapage ne se dit pas réussi quand des jours sans calendrier n'ont pas été envoyés"""
    for jour in (VEILLE, EJP):
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, VEILLE - timedelta(days=1), VEILLE)
    envoyes: list = []

    async def envoyer(self, lignes):
        envoyes.extend(lignes)

    monkeypatch.setattr(victoriametrics.VictoriaMetricsExporter, "_send_lines", envoyer)
    resultat = await exporteur().run_backfill(ejp.db, [PRM], hchp_only=True)
    assert resultat["hchp"] == len(envoyes) == 24
    assert len(resultat["errors"]) == 1 and EJP.isoformat() in resultat["errors"][0]
    await publier(ejp, EJP)
    assert (await exporteur().run_backfill(ejp.db, [PRM], hchp_only=True))["errors"] == []
