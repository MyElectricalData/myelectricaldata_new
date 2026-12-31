"""MED-311. La mise à jour conserve le passé exporté et corrige les heures suivantes.

Garde-fous déjà verts pour HA : HC_HP ordinaire, reprise normale ou interrompue, avec ou sans heure à cheval.
Les reprises EDF après le dimanche et le 11 novembre prolongent aussi deux jours ouvrés déjà bien ventilés.
Pour VictoriaMetrics et InfluxDB, les empreintes et le différentiel restent stables sans offre, en HC_HP,
chez Octopus, LLUM et OHM, en Zen Flex et en Tempo.
"""

from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta

import httpx
import pytest

from src.models import EnergyOffer, EnergyProvider
from src.models.client_mode import ConsumptionData, DataGranularity
from src.services import statistics
from src.services.exporters import home_assistant, victoriametrics

from .med293_support import PARIS, PRM, Client, Horloge, client_local as client_local
from .test_med253_vm_hchp import HCHP, exporteur, lire_ligne, serie, verifier_champs
from .test_med293_reprise_ha import Recorder

NUIT = {"ranges": ["22:00-06:00"]}
MIDI = {"ranges": ["01:00-07:00", "12:00-14:00"]}
CHEVAL = {"ranges": ["23:32-05:32"]}
MERCREDI = {**NUIT, "full_offpeak_weekdays": [2]}
SAISONS = {
    **NUIT,
    "seasons": {
        "since": "2025-11-01",
        "winter": ["00:00-06:00", "22:00-24:00"],
        "summer": ["02:00-06:00", "11:00-15:00"],
    },
}
HC_NUIT = {0, 1, 2, 3, 4, 5, 22, 23}
HC_MIDI = {1, 2, 3, 4, 5, 6, 12, 13}
HC_ENERCOOP = {0, 1, 2, 3, 4, 5, 23}
HC_HIVER = {0, 1, 2, 3, 4, 5, 6, 13, 14, 15}
HC_ETE = {11, 12, 13, 14, 15, 16}
JOUR_ENTIER = set(range(24))

CONSO = f"med311:consumption_{PRM}"
COUT = f"med311:cost_{PRM}"
MER_18 = date(2026, 11, 18)
DIM_15 = date(2026, 11, 15)
FERIE = date(2026, 11, 11)


@pytest.fixture
async def catalogue(client: Client):
    db = client.db
    fournisseurs = {"Enercoop": "f1", "Octopus": "f2", "LLUM": "f3", "OHM": "f4"}
    for fournisseur, identifiant in fournisseurs.items():
        db.add(EnergyProvider(id=identifiant, name=fournisseur))
    fournisseurs["EDF"] = "edf"
    await db.flush()
    for identifiant, fournisseur, nom, type_offre in [
        ("nuit", "Enercoop", "FlexiWatt Nuit & Week-end", "HC_NUIT_WEEKEND"),
        ("saisons", "Enercoop", "FlexiWatt 2 saisons", "SEASONAL"),
        ("edf", "EDF", "Zen Week-End", "HC_WEEKEND"),
        ("zen", "EDF", "Zen Week-End Option Flex", "SEASONAL"),
        ("octopus", "Octopus", "Eco-saison", "SEASONAL"),
        ("llum", "LLUM", "2 saisons HP/HC", "SEASONAL"),
        ("ohm", "OHM", "Week-end", "HC_NUIT_WEEKEND"),
    ]:
        db.add(
            EnergyOffer(
                id=identifiant,
                provider_id=fournisseurs[fournisseur],
                name=nom,
                offer_type=type_offre,
                power_kva=9,
                subscription_price=10,
                hc_price=0.20,
                hp_price=0.30,
                hc_price_weekend=0.12 if identifiant == "edf" else None,
                hc_price_winter=0.21,
                hp_price_winter=0.34,
                hc_price_summer=0.16,
                hp_price_summer=0.27,
            )
        )
    await db.commit()
    return client


def choisir(client, offre, plages):
    client.pdl.selected_offer_id = offre
    client.pdl.offpeak_hours = client.contrat.offpeak_hours = plages


def ajouter_courbe(client, jour, heures, *, pas=60, mise_a_jour=None):
    for heure in heures:
        for minute in range(0, 60, pas):
            client.db.add(
                ConsumptionData(
                    usage_point_id=PRM,
                    date=jour,
                    granularity=DataGranularity.DETAILED,
                    interval_start=f"{heure:02}:{minute:02}",
                    value=1000,
                    raw_data={"p": f"PT{pas}M"},
                    updated_at=mise_a_jour or datetime.combine(jour, time(23), UTC),
                )
            )


def figer(monkeypatch, jour):
    class DateFixe(date):
        @classmethod
        def today(cls):
            return jour

    for module in (home_assistant, statistics, victoriametrics):
        monkeypatch.setattr(module, "date", DateFixe)
    monkeypatch.setattr(Horloge, "instant", datetime.combine(jour, time(12), PARIS))


def jour_ha(lignes, jour, creuses, prix_hc, prix_hp):
    """Prolonge à la main les cinq séries, à raison de 1 kWh par heure."""

    def inscrire(serie_id, valeur):
        serie_ha = lignes.setdefault(serie_id, {})
        cumul = next(reversed(serie_ha.values()))["sum"] if serie_ha else 0
        serie_ha[instant] = {"state": round(valeur, 4), "sum": round(cumul + valeur, 4)}

    for heure in range(24):
        instant = datetime.combine(jour, time(heure), PARIS).astimezone(UTC)
        hc = creuses.get(heure, 0) if isinstance(creuses, dict) else int(heure in creuses)
        for tag, part, prix in (("hc", hc, prix_hc), ("hp", 1 - hc, prix_hp)):
            if part:
                inscrire(f"{CONSO}_{tag}", part)
                inscrire(f"{COUT}_{tag}", part * prix)
        inscrire(COUT, hc * prix_hc + (1 - hc) * prix_hp)


def ancienne_version(jours, offre, plages, prix):
    lignes = {}
    compteur = HC_NUIT if plages == NUIT else HC_MIDI
    if plages == CHEVAL:
        # Parts arrondies au Wh, dont 32 minutes en HC à 5 h et 28 minutes à 23 h.
        compteur = {0: 1, 1: 1, 2: 1, 3: 1, 4: 1, 5: 0.533, 23: 0.467}
    for jour in jours:
        weekend = jour.weekday() >= 5
        creuses = JOUR_ENTIER if offre == "nuit" and weekend else compteur
        hc, hp = prix
        jour_ha(lignes, jour, creuses, 0.12 if offre == "edf" and weekend else hc, hp)
    return lignes


@pytest.fixture(params=["import_statistics", "import_statistics_with_progress"])
def importer(request, catalogue, monkeypatch):
    async def lancer(recorder):
        ha = home_assistant.HomeAssistantExporter(
            {"ha_url": "http://ha.invalid", "ha_token": "jeton", "statistic_id_prefix": "med311"}
        )
        monkeypatch.setattr(ha, "_ws_connect", recorder.connect)
        monkeypatch.setattr(ha, "_now", lambda: Horloge.instant)
        resultat = await getattr(ha, request.param)(catalogue.db, [PRM], incremental=True, sync_delay_ms=0)
        assert resultat["success"] and not resultat["errors"], resultat

    return lancer


async def verifier_reprise(importer, historique, attendu):
    recorder = Recorder()
    recorder.rows = deepcopy(historique)
    recorder.metadata = {cle: {"statistic_id": cle, "source": "med311"} for cle in historique}
    await importer(recorder)
    observe = deepcopy(recorder.rows)
    nombre = recorder.points_importes
    await importer(recorder)
    assert recorder.points_importes == nombre
    assert recorder.rows == observe

    assert {cle for cle, lignes in observe.items() if lignes} == attendu.keys()
    for cle, passe in historique.items():
        assert {t: observe[cle].get(t) for t in passe} == passe
    for cle in (COUT, f"{CONSO}_hc", f"{CONSO}_hp", f"{COUT}_hc", f"{COUT}_hp"):
        assert observe[cle].keys() == attendu[cle].keys(), cle
        for instant, point in attendu[cle].items():
            assert observe[cle][instant] == pytest.approx(point), (cle, instant.astimezone(PARIS))

    for prefixe in (CONSO, COUT):
        hc, hp = observe[f"{prefixe}_hc"], observe[f"{prefixe}_hp"]
        chevauchements = attendu[f"{prefixe}_hc"].keys() & attendu[f"{prefixe}_hp"].keys()
        assert hc.keys() & hp.keys() == chevauchements
        total = 9 * 24 if prefixe == CONSO else attendu[COUT][max(attendu[COUT])]["sum"]
        assert sum(p["state"] for s in (hc, hp) for p in s.values()) == pytest.approx(total)
        assert hc[max(hc)]["sum"] + hp[max(hp)]["sum"] == pytest.approx(total)

    assert nombre == sum(len(lignes) - len(historique[cle]) for cle, lignes in attendu.items())


@pytest.mark.parametrize(
    "offre,dernier,plages,creuses,prix",
    [
        pytest.param("nuit", MER_18, NUIT, HC_ENERCOOP, (0.20, 0.30), id="nuit-22h"),
        pytest.param("nuit", MER_18, MIDI, HC_ENERCOOP, (0.20, 0.30), id="nuit-midi"),
        pytest.param("saisons", MER_18, NUIT, HC_HIVER, (0.21, 0.34), id="hiver"),
        pytest.param("saisons", date(2026, 7, 15), MIDI, HC_ETE, (0.16, 0.27), id="ete"),
        pytest.param("edf", DIM_15, MIDI, HC_MIDI, (0.20, 0.30), id="edf-dimanche"),
        pytest.param("saisons", DIM_15, MIDI, HC_HIVER, (0.21, 0.34), id="saisons-dimanche"),
        pytest.param("edf", FERIE, MIDI, HC_MIDI, (0.20, 0.30), id="edf-ferie"),
        pytest.param("edf", date(2026, 11, 13), MIDI, JOUR_ENTIER, (0.20, 0.30), id="edf-avant-weekend"),
        pytest.param("HC_HP", MER_18, NUIT, HC_NUIT, (0.20, 0.30), id="hc-hp-normal"),
    ],
)
async def test_reprise_ha(catalogue, importer, monkeypatch, offre, dernier, plages, creuses, prix):
    figer(monkeypatch, dernier + timedelta(days=3))
    choisir(catalogue, offre, plages)
    jours = [dernier + timedelta(days=i) for i in range(-6, 3)]
    historique = ancienne_version(jours[:7], offre, plages, prix)
    attendu = deepcopy(historique)
    for jour in jours:
        ajouter_courbe(catalogue, jour, range(24))
    for jour in jours[7:]:
        hc, hp = prix
        jour_ha(attendu, jour, creuses, 0.12 if creuses == JOUR_ENTIER else hc, hp)
    await catalogue.db.commit()
    await verifier_reprise(importer, historique, attendu)


@pytest.mark.parametrize("plages", [CHEVAL, NUIT], ids=["a-cheval", "heures-entieres"])
async def test_reprise_ha_hp_en_retard(catalogue, importer, monkeypatch, plages):
    figer(monkeypatch, MER_18 + timedelta(days=3))
    choisir(catalogue, "HC_HP", plages)
    jours = [MER_18 + timedelta(days=i) for i in range(-6, 3)]
    for jour in jours:
        ajouter_courbe(catalogue, jour, range(24), pas=30)
    await catalogue.db.commit()
    attendu = ancienne_version(jours, "HC_HP", plages, (0.20, 0.30))
    historique = ancienne_version(jours[:7], "HC_HP", plages, (0.20, 0.30))
    for cle in (f"{CONSO}_hc", f"{COUT}_hc"):
        historique[cle] = attendu[cle]
    await verifier_reprise(importer, historique, attendu)


# Empreintes en base avant mise à jour, indépendantes du calcul de l'exporteur testé.
CLE_NUIT = "7ce77b3552c25f50"
CLE_MIDI = "82f5961fc951d06f"
CLE_MERCREDI = "4f236d409a6e58ab"
CLE_SAISONS = "5fed76a7773e325b"
CLE_WE_NUIT = "72470e5b4520e5a0"
CLE_WE_MIDI = "0c69acec2e891907"
CLE_WE_SAISONS = "597ab740a980568a"
CLE_ZEN = "314a268baaaedd81"
SAMEDI = date(2026, 11, 14)
HEURES = (0, 6, 9, 12, 13, 22, 23)
ANCIENS = [(date(2026, 11, 10), h) for h in HEURES] + [(MER_18, 8)]
RECENTS = [(j, h) for j in (FERIE, SAMEDI, MER_18) for h in HEURES]
CURSEUR = datetime(2026, 11, 19, 8, tzinfo=UTC)


def ancien_etat(empreinte):
    return {
        "cursor": CURSEUR.isoformat(),
        "series": [
            f"{PRM}:{direction}:{grain}"
            for direction in ("consumption", "production")
            for grain in ("daily", "detailed")
        ]
        + [f"{PRM}:hchp:{empreinte}"],
    }


@pytest.fixture
async def passage(catalogue, monkeypatch):
    figer(monkeypatch, date(2026, 11, 20))
    for jour, heure in ANCIENS:
        ajouter_courbe(catalogue, jour, [heure], mise_a_jour=CURSEUR - timedelta(hours=1))
    for jour, heure in RECENTS:
        ajouter_courbe(catalogue, jour, [heure], mise_a_jour=CURSEUR + timedelta(hours=1))

    client_http = httpx.AsyncClient

    async def lancer(etat, *, echec=False):
        lignes = []

        def recevoir(requete):
            lignes.extend(lire_ligne(ligne) for ligne in requete.content.decode().splitlines())
            return httpx.Response(503 if echec else 204)

        def simuler(*args, **kwargs):
            return client_http(*args, transport=httpx.MockTransport(recevoir), **kwargs)

        monkeypatch.setattr(victoriametrics.httpx, "AsyncClient", simuler)
        await catalogue.db.commit()
        vm = exporteur(export_stats=False)
        resultat = await vm.run_full_export(catalogue.db, [PRM], export_state=deepcopy(etat))
        if echec:
            assert serie(lignes, HCHP) and resultat["errors"]
            assert resultat["export_state"] == etat
        else:
            assert not resultat["errors"], resultat
        return serie(lignes, HCHP), resultat["export_state"]

    return lancer


def verifier_points(points, semaine, jours_creux=(), *, historique=False):
    creneaux = sorted(ANCIENS + RECENTS) if historique else RECENTS
    assert len(points) == len(creneaux)
    for ligne, (jour, heure) in zip(points, creneaux, strict=True):
        assert ligne.timestamp == int(datetime.combine(jour, time(heure)).timestamp() * 1e9)
        assert ligne.tags == {"usage_point_id": PRM}
        hc, hp = (1000, 0) if jour in jours_creux or heure in semaine else (0, 1000)
        assert ligne.champs["hc_wh"] == hc, (jour, heure)
        verifier_champs(ligne, hc, hp)


@pytest.mark.parametrize(
    "offre,plages,empreinte,semaine,jours_creux",
    [
        pytest.param(None, NUIT, CLE_NUIT, HC_NUIT, (), id="sans-offre"),
        pytest.param("HC_HP", MIDI, CLE_MIDI, HC_MIDI, (), id="hc-hp"),
        pytest.param("HC_HP", MERCREDI, CLE_MERCREDI, HC_NUIT, (FERIE, MER_18), id="mercredi"),
        pytest.param("octopus", SAISONS, CLE_SAISONS, HC_NUIT, (), id="octopus"),
        pytest.param("llum", MIDI, CLE_MIDI, HC_MIDI, (), id="llum"),
        pytest.param("ohm", NUIT, CLE_WE_NUIT, HC_NUIT, (SAMEDI,), id="ohm-nuit"),
        pytest.param("ohm", MIDI, CLE_WE_MIDI, HC_MIDI, (SAMEDI,), id="ohm-midi"),
        pytest.param("ohm", SAISONS, CLE_WE_SAISONS, HC_NUIT, (SAMEDI,), id="ohm-saisons"),
        pytest.param("zen", MIDI, CLE_ZEN, {*range(8), *range(13, 18), *range(20, 24)}, (), id="zen-flex"),
        pytest.param("TEMPO", MIDI, CLE_NUIT, HC_NUIT, (), id="tempo"),
    ],
)
async def test_vm_empreinte_stable(catalogue, passage, offre, plages, empreinte, semaine, jours_creux):
    choisir(catalogue, offre, plages)
    points, etat = await passage(ancien_etat(empreinte))
    verifier_points(points, semaine, jours_creux)
    cles = [cle for cle in etat["series"] if cle.startswith(f"{PRM}:hchp:")]
    assert cles == [f"{PRM}:hchp:{empreinte}"]


@pytest.mark.parametrize(
    "offre,plages,empreinte,semaine",
    [
        pytest.param("edf", NUIT, CLE_NUIT, HC_NUIT, id="edf"),
        pytest.param("edf", SAISONS, CLE_SAISONS, HC_NUIT, id="edf-saisons"),
        pytest.param("nuit", NUIT, CLE_WE_NUIT, HC_ENERCOOP, id="nuit-22h"),
        pytest.param("nuit", MIDI, CLE_WE_MIDI, HC_ENERCOOP, id="nuit-midi"),
        pytest.param("nuit", SAISONS, CLE_WE_SAISONS, HC_ENERCOOP, id="nuit-saisons"),
        pytest.param("saisons", NUIT, CLE_NUIT, HC_HIVER, id="hiver"),
        pytest.param("saisons", MIDI, CLE_MIDI, HC_HIVER, id="hiver-midi"),
        pytest.param("saisons", MERCREDI, CLE_MERCREDI, HC_HIVER, id="hiver-mercredi"),
        pytest.param("saisons", SAISONS, CLE_SAISONS, HC_HIVER, id="hiver-saisons"),
    ],
)
async def test_vm_mise_a_jour(catalogue, passage, offre, plages, empreinte, semaine):
    choisir(catalogue, offre, plages)
    premier, etat = await passage(ancien_etat(empreinte))
    second, _ = await passage(etat)
    assert second == []
    verifier_points(premier, semaine, (FERIE, SAMEDI))


@pytest.mark.parametrize(
    "avant,apres,plages,semaine",
    [
        pytest.param("edf", "edf", MIDI, HC_MIDI, id="plages-edf"),
        pytest.param("saisons", "HC_HP", NUIT, HC_NUIT, id="retour-hc-hp"),
        pytest.param("HC_HP", "saisons", NUIT, HC_HIVER, id="vers-enercoop"),
    ],
)
async def test_vm_changement_apres_mise_a_jour(catalogue, passage, avant, apres, plages, semaine):
    choisir(catalogue, avant, NUIT)
    premier, etat = await passage(ancien_etat(CLE_NUIT))
    second, etat = await passage(etat)
    assert second == []
    choisir(catalogue, apres, plages)
    reprise, _ = await passage(etat)
    verifier_points(reprise, semaine, () if apres == "HC_HP" else (FERIE, SAMEDI), historique=True)
    verifier_points(premier, HC_HIVER if avant == "saisons" else HC_NUIT, () if avant == "HC_HP" else (FERIE, SAMEDI))


async def test_vm_changement_de_plages_pendant_la_mise_a_jour(catalogue, passage):
    choisir(catalogue, "edf", MIDI)
    points, _ = await passage(ancien_etat(CLE_NUIT))
    verifier_points(points, HC_MIDI, (FERIE, SAMEDI), historique=True)


async def test_vm_reprise_apres_erreur_http(catalogue, passage):
    choisir(catalogue, "nuit", NUIT)
    tentative, etat = await passage(ancien_etat(CLE_WE_NUIT), echec=True)
    reprise, etat = await passage(etat)
    second, _ = await passage(etat)
    assert second == []
    assert tentative == reprise
    verifier_points(reprise, HC_ENERCOOP, (FERIE, SAMEDI))


async def test_reprise_ha_plages_modifiees(catalogue, importer, monkeypatch):
    """HC/HP ordinaire dont l'utilisateur change les plages : 22 h, déjà en HC, n'est pas ajoutée en HP."""
    figer(monkeypatch, MER_18 + timedelta(days=3))
    choisir(catalogue, "HC_HP", MIDI)
    jours = [MER_18 + timedelta(days=i) for i in range(-6, 3)]
    for jour in jours:
        ajouter_courbe(catalogue, jour, range(24))
    await catalogue.db.commit()
    historique = ancienne_version(jours[:7], "HC_HP", NUIT, (0.20, 0.30))
    attendu = deepcopy(historique)
    for jour in jours[7:]:
        jour_ha(attendu, jour, HC_MIDI, 0.20, 0.30)
    await verifier_reprise(importer, historique, attendu)


@pytest.mark.parametrize(
    "offre,dernier,plages",
    [
        pytest.param("nuit", MER_18, NUIT, id="22h"),
        pytest.param("edf", FERIE, MIDI, id="ferie"),
    ],
)
async def test_reprise_ha_courbe_apres_quotidien(catalogue, importer, monkeypatch, offre, dernier, plages):
    """Dernier jour exporté depuis son relevé quotidien (1 kWh par heure), dont la courbe à 3 kWh n'arrive qu'après.

    Ses heures changées de période restent celles de l'ancien export, même si leur énergie a changé.
    """
    figer(monkeypatch, dernier + timedelta(days=2))
    choisir(catalogue, offre, plages)
    historique = ancienne_version([dernier], offre, plages, (0.20, 0.30))
    ajouter_courbe(catalogue, dernier, range(24))
    ajouter_courbe(catalogue, dernier + timedelta(days=1), range(24))
    for objet in catalogue.db.new:
        if isinstance(objet, ConsumptionData) and objet.date == dernier:
            objet.value = 3000
    await catalogue.db.commit()
    recorder = Recorder()
    recorder.rows = deepcopy(historique)
    recorder.metadata = {cle: {"statistic_id": cle, "source": "med311"} for cle in historique}
    await importer(recorder)
    for prefixe in (CONSO, COUT):
        for tag in ("hc", "hp"):
            cle = f"{prefixe}_{tag}"
            jour = {t: v for t, v in recorder.rows[cle].items() if t.astimezone(PARIS).date() == dernier}
            assert jour == historique[cle], cle
    assert sum(max(recorder.rows[f"{CONSO}_{t}"].items())[1]["sum"] for t in ("hc", "hp")) == pytest.approx(48)


async def test_reprise_ha_au_bord_de_la_fenetre(catalogue, importer, monkeypatch):
    """Dernier export il y a 30 jours pile, un férié : HC reprend avant la fenêtre récente, HP dedans.

    Les heures de HP d'avant la fenêtre comptent aussi pour écarter celles que la règle range en HC.
    """
    figer(monkeypatch, FERIE + timedelta(days=30))
    monkeypatch.setattr(Horloge, "instant", datetime.combine(FERIE + timedelta(days=30), time(18), PARIS))
    choisir(catalogue, "edf", MIDI)
    jours = [FERIE - timedelta(days=1), FERIE, FERIE + timedelta(days=1)]
    for jour in jours:
        ajouter_courbe(catalogue, jour, range(24))
    await catalogue.db.commit()
    historique = ancienne_version(jours[:2], "edf", MIDI, (0.20, 0.30))
    attendu = deepcopy(historique)
    jour_ha(attendu, jours[2], HC_MIDI, 0.20, 0.30)
    recorder = Recorder()
    recorder.rows = deepcopy(historique)
    recorder.metadata = {cle: {"statistic_id": cle, "source": "med311"} for cle in historique}
    await importer(recorder)
    for cle, lignes in attendu.items():
        assert recorder.rows[cle].keys() == lignes.keys(), cle
        assert max(recorder.rows[cle].items())[1] == pytest.approx(max(lignes.items())[1]), cle
