"""Consommation et coûts observés après le choix local puis la lecture de la passerelle."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import delete

from src.models import EnergyOffer
from src.models.tempo_day import TempoDay

from .med293_support import (
    CAS,
    DAYS,
    PARIS,
    PRM,
    Client,
    Mesures,
    Series,
    client_local as client_local,
    mesurer,
    releves,
    tarif_horaire,
)

Totaux = dict[tuple[date, str], float]


def reference(profil: str, offre: str | None, *, carte: bool = False) -> tuple[Totaux, Totaux]:
    energies, couts = defaultdict(float), defaultdict(float)
    for jour in DAYS:
        for heure in range(24):
            tag, prix = tarif_horaire(jour, heure, profil, offre, carte=carte)
            kwh = 3 if heure == 6 else 2 if heure == 22 else 1
            energies[jour, tag] += kwh
            couts[jour, tag] += prix * kwh
    return dict(energies), dict(couts)


def totaux(series: Series) -> Totaux:
    valeurs = defaultdict(float)
    for tag, lignes in series.items():
        for ligne in lignes:
            valeurs[date.fromisoformat(ligne["start"][:10]), tag] += ligne["state"]
    return dict(valeurs)


@pytest.fixture
async def courbe(client: Client) -> None:
    for jour in DAYS:
        await releves(client.db, jour)


@dataclass
class Export:
    valeurs: Mesures
    profil: str
    offre: str | None
    energies: Totaux
    couts: Totaux


@pytest.fixture(params=CAS, ids=[f"{option or 'absente'}-offre-{offre or 'aucune'}" for option, offre, _ in CAS])
async def export(client: Client, courbe: None, request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture) -> Export:
    option, offre, profil = request.param
    await client.verifier_plages()
    if offre:
        await client.choisir(offre)
    await client.synchroniser(option)
    valeurs = await mesurer(client.db)
    await client.verifier_plages()
    return Export(valeurs, profil, offre, *reference(profil, offre))


def test_series_par_jour(export: Export, caplog: pytest.LogCaptureFixture) -> None:
    assert totaux(export.valeurs.conso) == pytest.approx(export.energies)
    assert totaux(export.valeurs.cout) == pytest.approx(export.couts if export.offre else {})
    if export.offre:
        for record in caplog.get_records("setup"):
            assert "No prices found in offer" not in record.getMessage()
            assert "Option tarifaire non reconnue" not in record.getMessage()


def test_carte_resume_et_victoriametrics(export: Export) -> None:
    valeurs, profil = export.valeurs, export.profil
    energies, couts = reference(profil, export.offre, carte=True)
    hier = DAYS[-1]
    ventilation = profil != "BASE"
    hc = sum(v for (jour, tag), v in energies.items() if jour == hier and tag.endswith("hc"))
    hp = 27 - hc
    cout = sum(v for (jour, _), v in couts.items() if jour == hier)
    assert all(f"dailyweek_{champ}" in valeurs.carte for champ in ("HC", "HP", "cost"))
    carte = [float(valeurs.carte[f"dailyweek_{champ}"].split(",")[0]) for champ in ("HC", "HP", "cost")]
    assert carte == pytest.approx([hc if ventilation else -1, hp if ventilation else -1, cout])
    if export.offre == "BASE_WEEKEND":
        # Dimanche, chaque période est facturée au prix unique du week-end.
        for champ, kwh in (("costHC", 10), ("costHP", 17), ("cost", 27)):
            assert float(valeurs.carte[f"dailyweek_{champ}"].split(",")[1]) == pytest.approx(kwh * 0.15)
    if ventilation:
        assert valeurs.resume is not None
        assert [valeurs.resume[f"yesterday_{tag}_kwh"] for tag in ("hc", "hp")] == [hc, hp]
        hier_vm = [
            ligne for ligne in valeurs.lignes if ligne.startswith("electricity_hchp_stats,") and "period=yesterday" in ligne
        ]
        assert len(hier_vm) == 1 and f"usage_point_id={PRM}" in hier_vm[0]
        champs = dict(champ.split("=") for champ in hier_vm[0].split()[1].split(","))
        assert [float(champs[tag]) for tag in ("hc_kwh", "hp_kwh")] == [hc, hp]
    else:
        assert valeurs.resume is None and valeurs.lignes == []


def test_capteurs_publies(export: Export) -> None:
    hier = {tag: cout for (jour, tag), cout in export.couts.items() if jour == DAYS[-1]}
    capteurs = {"cost": sum(hier.values())}
    if export.profil in ("HC_HP", "HC_NUIT_WEEKEND"):
        capteurs.update({f"cost_{tag}": hier[tag] for tag in ("hc", "hp")})
    assert export.valeurs.capteurs == pytest.approx(capteurs)


@pytest.mark.parametrize(
    "stockee,offre,profil",
    [
        ("BASE", "TEMPO", "TEMPO"),
        ("TEMPO", "HC_HP", "HC_HP"),
        ("HC_HP", "saisie", "BASE"),
    ],
)
async def test_installation_deja_desynchronisee(client: Client, courbe: None, stockee: str, offre: str, profil: str) -> None:
    await client.choisir(offre)
    client.pdl.pricing_option = stockee
    await client.db.commit()
    mesures = await mesurer(client.db)
    energies, couts = reference(profil, offre)
    assert totaux(mesures.conso) == pytest.approx(energies)
    assert totaux(mesures.cout) == pytest.approx(couts)
    await client.verifier_plages()


async def test_retrait_offre(client: Client, courbe: None) -> None:
    await client.choisir("TEMPO")
    await client.choisir(None)
    await client.synchroniser("BASE")
    mesures = await mesurer(client.db)
    assert totaux(mesures.conso) == reference("BASE", None)[0]
    assert mesures.cout == {}


async def test_sans_couleur(client: Client, courbe: None) -> None:
    await client.db.execute(delete(TempoDay))
    await client.choisir("TEMPO")
    await client.synchroniser("TEMPO")
    mesures = await mesurer(client.db)
    assert not any(mesures.conso.values()) and not any(mesures.cout.values())
    assert mesures.capteurs == {}
    for champ in ("cost", "costHC", "costHP"):
        assert set(mesures.carte[f"dailyweek_{champ}"].split(",")) == {"-1"}


async def test_tarif_bleu_deux_grilles(client: Client, courbe: None) -> None:
    bascule = datetime.combine(DAYS[4], time(), PARIS)
    recente = await client.db.get(EnergyOffer, "BASE")
    recente.valid_from = bascule
    client.db.add(
        EnergyOffer(
            id="ancienne",
            provider_id="edf",
            name="Tarif Bleu",
            offer_type="BASE",
            power_kva=9,
            subscription_price=10,
            base_price=0.19,
            valid_to=bascule - timedelta(seconds=1),
            is_active=False,
        )
    )
    await client.choisir("BASE")
    await client.synchroniser("HC_HP")
    mesures = await mesurer(client.db)
    energies, _ = reference("HC_HP", "BASE")
    attendus = {(jour, tag): kwh * (0.19 if jour < bascule.date() else 0.25) for (jour, tag), kwh in energies.items()}
    assert totaux(mesures.cout) == pytest.approx(attendus)
