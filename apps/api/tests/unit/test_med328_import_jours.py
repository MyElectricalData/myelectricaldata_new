"""MED-328, de SQLite au panneau Énergie, avec et sans progression."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete

from src.models.client_mode import ConfirmedEmptyDay, ConsumptionData, DataGranularity, ProductionData
from src.models.tempo_day import TempoDay
from src.services.exporters.home_assistant import HomeAssistantExporter

# Base.metadata.create_all sur SQLite en mémoire, horloge de Paris figée au 15 décembre.
from .med293_support import DAYS, PARIS, PRM, TODAY, Client, client_local as client_local, releves
from .test_med285_zen_flex_types_de_jour_reprise import FakeRecorder

PREFIXE = "med328"
CONSO = f"{PREFIXE}:consumption_{PRM}_"
PROD = f"{PREFIXE}:production_{PRM}"
CATEGORIES = ("missing", "full_import", "not_written", "pending", "confirmed_empty", "withheld", "erased_by_full_import")


def avant(n: int) -> date:
    return TODAY - timedelta(days=n)


def bilan(**jours: Iterable[date]) -> dict[str, list[str]]:
    return {cle: [j.isoformat() for j in jours.get(cle, ())] for cle in CATEGORIES}


async def quotidiens(client: Client, jours: Iterable[date], modele=ConsumptionData) -> None:
    client.db.add_all(
        modele(usage_point_id=PRM, date=j, granularity=DataGranularity.DAILY, value=24000) for j in jours
    )
    await client.db.commit()


class Enregistreur(FakeRecorder):
    """Le faux WebSocket conserve les séries entre les connexions et les imports."""

    def __init__(self):
        super().__init__()
        self.commandes = []
        self.lecture_impossible = False

    def handle(self, msg):
        self.commandes.append(msg)
        if self.lecture_impossible and msg.get("period") == "hour":
            raise ConnectionError("Lecture horaire interrompue")
        return super().handle(msg)

    def ajouter_minuit(self, serie: str, jour: date):
        self.metadata[serie] = {"statistic_id": serie}
        instant = datetime.combine(jour, time(), PARIS).astimezone(UTC)
        self.rows.setdefault(serie, {})[instant] = {"state": 0, "sum": 0}

    def jours_conso(self) -> set[date]:
        return {
            instant.astimezone(PARIS).date()
            for serie, lignes in self.rows.items() if serie.startswith(CONSO)
            for instant in lignes
        }


@pytest.fixture
def ha() -> Enregistreur:
    return Enregistreur()


@pytest.fixture
def exporteur(ha, monkeypatch):
    instance = HomeAssistantExporter({
        "ha_url": "http://ha.invalid", "ha_token": "jeton", "statistic_id_prefix": PREFIXE,
    })
    monkeypatch.setattr(instance, "_ws_connect", ha.connect)
    return instance


@pytest.fixture(params=["import_statistics", "import_statistics_with_progress"], ids=["direct", "progression"])
def importer(request, exporteur, client):
    async def lancer(*, differentiel=False) -> dict[str, Any]:
        options = {"progress_callback": AsyncMock()} if request.param == "import_statistics_with_progress" else {}
        resultat = await getattr(exporteur, request.param)(
            client.db, [PRM], clear_first=not differentiel, incremental=differentiel, sync_delay_ms=0, **options
        )
        assert resultat["success"] is True and not resultat["errors"], resultat
        return resultat

    return lancer


async def test_temoin_les_heures_importees_se_relisent_par_websocket(client, exporteur, ha):
    await client.choisir("saisie")
    await quotidiens(client, [avant(1)])
    resultat = await exporteur.import_statistics(client.db, [PRM], sync_delay_ms=0)
    assert resultat["success"] and resultat["consumption"] == 24, resultat
    reprise = await exporteur.get_last_statistic_dates([PRM])
    assert reprise["success"], reprise
    serie = CONSO + "base"
    assert reprise["last_sums"][serie] == pytest.approx(24)
    assert datetime.fromisoformat(reprise["last_dates"][serie]) == datetime.combine(avant(1), time(23), PARIS)
    assert exporteur._recent_hours[serie] == {datetime.combine(avant(1), time(h), PARIS) for h in range(24)}
    assert (await exporteur.clear_statistics())["success"]
    assert not ha.jours_conso()


async def test_trou_comble_en_base_seul_un_import_complet_explicite_le_repare(client, ha, importer):
    await client.choisir("saisie")
    # Le trou est antérieur à la fenêtre de reprise de 30 jours.
    periode = [avant(n) for n in range(48, 0, -1)]
    trou = periode[2:16]
    presents = set(periode) - set(trou)
    await quotidiens(client, presents)
    premier = await importer(differentiel=True)
    assert ha.jours_conso() == presents

    await quotidiens(client, trou)
    reprise = await importer(differentiel=True)
    assert ha.jours_conso() == presents
    assert reprise["consumption"] == 0
    assert not any(m["type"] == "recorder/clear_statistics" for m in ha.commandes)

    complet = await importer()
    assert ha.jours_conso() == set(periode)
    assert complet["consumption"] == 24 * len(periode)

    plage = f"du {trou[0]:%d/%m/%Y} au {trou[-1]:%d/%m/%Y}"
    for resultat, categorie, mot in [(premier, "missing", "manque"), (reprise, "full_import", "import Complet")]:
        assert resultat["missing_days"] == {PRM: {"consumption": bilan(**{categorie: trou})}}
        assert resultat["incomplete"] is True
        assert resultat["notices"] == []
        assert resultat["day_report"] == {"warnings": resultat["warnings"], "notices": []}
        alerte, = resultat["warnings"]
        assert mot in alerte and "14 jours" in alerte and plage in alerte
    assert complet["missing_days"] == {PRM: {"consumption": bilan()}}
    assert complet["warnings"] == complet["notices"] == []
    assert complet["day_report"] == {"warnings": [], "notices": []}
    assert complet["incomplete"] is False


async def test_hier_et_jour_confirme_vide_depuis_plus_de_sept_jours_informent_seulement(client, importer):
    client.db.add(ConfirmedEmptyDay(
        usage_point_id=PRM, data_type="consumption", granularity="daily", day=avant(14),
        checked_at=datetime.combine(avant(10), time(), UTC),
    ))
    await quotidiens(client, [avant(n) for n in range(16, 1, -1) if n != 14])
    resultat = await importer()
    assert resultat["missing_days"] == {PRM: {"consumption": bilan(pending=[avant(1)], confirmed_empty=[avant(14)])}}
    assert resultat["incomplete"] is False
    assert resultat["warnings"] == []
    infos = resultat["notices"]
    assert len(infos) == 2
    assert any("en attente" in m and "14/12/2026" in m for m in infos)
    assert any("sans mesure" in m and "01/12/2026" in m for m in infos)
    assert resultat["day_report"] == {"warnings": [], "notices": infos}


async def test_production_seule_ignore_les_anciens_releves_de_consommation(client, importer):
    client.pdl.has_consumption = False
    client.pdl.has_production = True
    await quotidiens(client, [avant(12)])
    await quotidiens(client, [j for j in DAYS if j != avant(5)], ProductionData)
    resultat = await importer()
    assert resultat["production"] == 8 * 24 and resultat["consumption"] == 0
    assert resultat["missing_days"] == {PRM: {"production": bilan(missing=[avant(5)])}}
    assert resultat["incomplete"] is True
    assert any("production" in m and "10/12/2026" in m for m in resultat["warnings"])


async def test_quotidien_seul_suffit_sans_courbe(client, importer):
    await quotidiens(client, DAYS)
    resultat = await importer()
    assert resultat["consumption"] == len(DAYS) * 24
    assert resultat["warnings"] == []
    assert resultat["missing_days"] == {PRM: {"consumption": bilan()}}
    assert resultat["incomplete"] is False


async def test_calendrier_tempo_arrete_les_jours_sans_aucune_heure_sont_retenus(client, ha, importer):
    await client.choisir("TEMPO")
    await client.db.execute(delete(TempoDay).where(TempoDay.date >= datetime.combine(avant(3), time(), UTC)))
    for jour in DAYS:
        await releves(client.db, jour, quotidien=False)
    resultat = await importer()
    # La couleur de J-4 couvre encore les six premières heures de J-3.
    assert ha.jours_conso() == set(DAYS[:-2])
    assert resultat["missing_days"] == {PRM: {"consumption": bilan(withheld=DAYS[-2:])}}
    assert resultat["incomplete"] is False
    assert resultat["day_report"]["warnings"] == []
    assert any("calendrier" in m and "2 jours" in m for m in resultat["notices"])


async def test_minuit_a_zero_compte_uniquement_pour_la_bonne_serie_avant_ecriture(client, ha, importer):
    await quotidiens(client, [avant(7), *DAYS[-4:]])
    ha.ajouter_minuit(CONSO + "hc", avant(7))
    ha.ajouter_minuit(CONSO + "hc", avant(6))
    ha.ajouter_minuit(PROD, avant(5))
    ha.ajouter_minuit(f"{PREFIXE}:cost_{PRM}_hc", avant(5))
    ha.ajouter_minuit(f"{PREFIXE}:consumption_99999999999991_hc", avant(5))
    ha.ajouter_minuit(f"autre:consumption_{PRM}_hc", avant(5))
    resultat = await importer(differentiel=True)
    premiere_ecriture = next(i for i, m in enumerate(ha.commandes) if m["type"] == "recorder/import_statistics")
    assert any(
        m.get("period") == "hour" and CONSO + "hc" in m["statistic_ids"]
        for m in ha.commandes[:premiere_ecriture]
    )
    assert resultat["missing_days"] == {
        PRM: {"consumption": bilan(missing=[avant(5)], erased_by_full_import=[avant(6)])}
    }


async def test_production_et_consommation_ont_des_historiques_distincts(client, ha, importer):
    client.pdl.has_production = True
    await quotidiens(client, DAYS[-7:])
    await quotidiens(client, [j for j in DAYS[-7:] if j != avant(5)], ProductionData)
    ha.ajouter_minuit(CONSO + "hc", avant(7))
    ha.ajouter_minuit(PROD, avant(7))
    ha.ajouter_minuit(PROD, avant(5))
    resultat = await importer(differentiel=True)
    assert ha.jours_conso() == set(DAYS[-7:])
    assert avant(6) not in {instant.astimezone(PARIS).date() for instant in ha.rows[PROD]}
    assert resultat["missing_days"] == {
        PRM: {
            "consumption": bilan(),
            "production": bilan(full_import=[avant(6)], erased_by_full_import=[avant(5)]),
        }
    }
    assert resultat["incomplete"] is True
    assert any("production" in m and "effacerait" in m for m in resultat["day_report"]["warnings"])


async def test_avertissement_tempo_hors_constat_des_jours(client, importer):
    await client.choisir("TEMPO")
    await client.db.execute(delete(TempoDay).where(TempoDay.id == avant(5).isoformat()))
    await quotidiens(client, DAYS)
    resultat = await importer()
    # Une couleur manquante au milieu du calendrier est remplacée par du bleu.
    assert any("calendrier Tempo" in m for m in resultat["warnings"])
    assert resultat["day_report"] == {"warnings": [], "notices": []}
    assert resultat["incomplete"] is False


async def test_lecture_impossible_pendant_le_complet_garde_le_trou_local(client, ha, importer):
    await quotidiens(client, [j for j in DAYS if j != avant(5)])
    ha.ajouter_minuit(CONSO + "hc", avant(1))
    ha.lecture_impossible = True
    resultat = await importer()
    assert ha.jours_conso() == set(DAYS) - {avant(5)}
    assert resultat["missing_days"] == {PRM: {"consumption": bilan(missing=[avant(5)])}}
    assert resultat["incomplete"] is True
    assert any("vérification" in m.lower() and "impossible" in m.lower() for m in resultat["warnings"])
    assert any("manque" in m and "10/12/2026" in m for m in resultat["day_report"]["warnings"])
