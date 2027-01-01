"""MED-322 croisée avec la livraison précédente : constat des jours manquants (MED-328) et partage retiré (MED-330)

PDL en EJP, horloge figée au samedi 21 novembre 2026 (cf. test_med322_reprise_exports).
"""

from copy import deepcopy
from datetime import date, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import delete

from src.models import PDL
from src.services.exporters import victoriametrics
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.victoriametrics import EJP_PENDING_KEY, VictoriaMetricsExporter

from .med293_support import PRM, Horloge, client_local as client_local
from .test_med311_passage_de_version import ajouter_courbe, catalogue as catalogue
from .test_med322_reprise_exports import EJP, VEILLE, ejp as ejp, exporteur, jours, publier
from .test_med328_import_jours import CONSO, PREFIXE, Enregistreur

PREMIER, DERNIER = date(2026, 11, 9), date(2026, 11, 20)
DANS_HA = jours(date(2026, 11, 17), date(2026, 11, 19))
AVANT_HA = jours(PREMIER, DANS_HA[0] - timedelta(days=1))


def iso(*dates: date) -> list[str]:
    return [jour.isoformat() for jour in dates]


async def historique(client, trou: date) -> Enregistreur:
    """Douze jours en base, dont trois seulement dans Home Assistant, et un jour absent du calendrier EJP"""
    for jour in jours(PREMIER, DERNIER):
        ajouter_courbe(client, jour, range(24))
    await publier(client, *(j for j in jours(PREMIER - timedelta(days=1), DERNIER) if j != trou))
    ha = Enregistreur()
    for jour in DANS_HA:
        ha.ajouter_minuit(f"{CONSO}hc", jour)
    return ha


async def importer(client, ha, monkeypatch, methode: str, *, differentiel: bool) -> dict:
    instance = HomeAssistantExporter(
        {"ha_url": "http://ha.invalid", "ha_token": "jeton", "statistic_id_prefix": PREFIXE}
    )
    monkeypatch.setattr(instance, "_ws_connect", ha.connect)
    monkeypatch.setattr(instance, "_now", lambda: Horloge.instant)
    options = {"progress_callback": AsyncMock()} if methode == "import_statistics_with_progress" else {}
    resultat = await getattr(instance, methode)(
        client.db, [PRM], clear_first=not differentiel, incremental=differentiel, sync_delay_ms=0, **options
    )
    assert resultat["success"] and not resultat["errors"], resultat
    return resultat


METHODES = pytest.mark.parametrize("methode", ["import_statistics", "import_statistics_with_progress"])


@METHODES
async def test_trou_ejp_au_milieu_ne_conseille_pas_un_import_complet(ejp, monkeypatch, methode):
    """Un Complet conserverait l'historique sans rien écrire : les jours d'avant restent en attente du calendrier"""
    ha = await historique(ejp, date(2026, 11, 10))
    resultat = await importer(ejp, ha, monkeypatch, methode, differentiel=True)
    constat = resultat["missing_days"][PRM]["consumption"]
    assert constat["full_import"] == []
    assert constat["erased_by_full_import"] == []
    assert set(iso(*AVANT_HA)) <= set(constat["withheld"])
    assert resultat["day_report"]["warnings"] == []
    attente, = resultat["day_report"]["notices"]
    assert "calendrier tarifaire" in attente
    assert not [m for m in resultat["warnings"] if "import Complet ajoutera" in m.replace("l'ajoutera", "ajoutera")]


@METHODES
async def test_trou_ejp_a_la_fin_laisse_le_conseil_d_import_complet(ejp, monkeypatch, methode):
    """Seul le dernier jour manque au calendrier : un Complet écrit bien les jours d'avant, le dire reste juste"""
    ha = await historique(ejp, DERNIER)
    resultat = await importer(ejp, ha, monkeypatch, methode, differentiel=True)
    constat = resultat["missing_days"][PRM]["consumption"]
    assert constat["full_import"] == iso(*AVANT_HA)
    assert constat["withheld"] == iso(DERNIER)
    assert any("seul un import Complet" in m for m in resultat["day_report"]["warnings"])


@METHODES
async def test_import_complet_sans_calendrier_n_annonce_aucune_perte(ejp, monkeypatch, methode):
    """Historique conservé : les jours présents dans Home Assistant seulement par lui ne sont pas « effaçables »"""
    ha = await historique(ejp, date(2026, 11, 10))
    avant = deepcopy(ha.rows)
    resultat = await importer(ejp, ha, monkeypatch, methode, differentiel=False)
    assert ha.rows[f"{CONSO}hc"] == avant[f"{CONSO}hc"]
    constat = resultat["missing_days"][PRM]["consumption"]
    assert constat["erased_by_full_import"] == constat["full_import"] == []
    assert constat["withheld"] == iso(*AVANT_HA, DERNIER)
    assert any("calendrier incomplet au début de l'import" in m for m in resultat["warnings"])


@pytest.mark.parametrize("retrait", ["avant-envoi", "entre-deux-lots", "aucun"])
async def test_vm_partage_retire_oublie_ses_jours_en_attente(ejp, monkeypatch, retrait):
    """Un partage retiré pendant la passe ne laisse ni série ni jour EJP à rattraper, et plus aucune ligne ne part"""
    ejp.pdl.shared_owner_id = "proprietaire"
    # Le lendemain du jour EJP n'est pas au calendrier : il attend
    for jour in (VEILLE, EJP, EJP + timedelta(days=1)):
        ajouter_courbe(ejp, jour, range(24))
    await publier(ejp, VEILLE - timedelta(days=1), VEILLE, EJP)
    await ejp.db.commit()
    envoyees: list[str] = []
    retire: list[bool] = []

    async def retirer() -> None:
        await ejp.db.execute(delete(PDL).where(PDL.usage_point_id == PRM))
        await ejp.db.commit()
        retire.append(True)

    def recevoir(requete):
        envoyees.extend(requete.content.decode().splitlines())
        return httpx.Response(204)

    client_http = httpx.AsyncClient
    monkeypatch.setattr(
        victoriametrics.httpx, "AsyncClient",
        lambda *a, **k: client_http(*a, transport=httpx.MockTransport(recevoir), **k),
    )
    if retrait == "avant-envoi":
        lire = VictoriaMetricsExporter._removed_shares

        async def retirer_puis_lire(self, db, shared):
            await retirer()
            return await lire(self, db, shared)

        monkeypatch.setattr(VictoriaMetricsExporter, "_removed_shares", retirer_puis_lire)
    elif retrait == "entre-deux-lots":
        async def pause(_secondes):
            if not retire:
                await retirer()

        monkeypatch.setattr(victoriametrics, "BATCH_SIZE", 1)
        monkeypatch.setattr(victoriametrics, "_sleep", pause)

    resultat = await exporteur(export_stats=False).run_full_export(ejp.db, [PRM])

    assert resultat["errors"] == []
    etat = resultat["export_state"]
    if retrait == "aucun":
        assert etat[EJP_PENDING_KEY] == {PRM: {(EJP + timedelta(days=1)).isoformat(): None}}
        assert etat["series"] and envoyees
    else:
        assert EJP_PENDING_KEY not in etat and etat["series"] == []
        assert len(envoyees) == (1 if retrait == "entre-deux-lots" else 0)
