"""Historisation des tarifs EDF sur une copie du catalogue public de décembre 2026."""

import asyncio
import os
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Column, delete, insert, inspect, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.models import EnergyOffer, EnergyProvider, PDL, User
from src.routers.energy_offers import list_offers
from tests.unit.postgres_reel import postgres_url  # noqa: F401
from tests.unit.test_med284_tarifs_reglementes_source import API, KWH, catalogue, chaine, source

TETE_INITIALE = "a8c4e2f6b3d1"
PARIS = ZoneInfo("Europe/Paris")


def scripts():
    return ScriptDirectory.from_config(Config(str(API / "alembic.ini")))


def revision():
    return scripts().get_revision("b4d7f1a9c6e2")


def alembic(base, action, cible, serveur=True):
    env = dict(os.environ, DATABASE_URL=base.url.render_as_string(hide_password=False),
               SERVER_MODE=str(serveur).lower(), SECRET_KEY="7c21484ac5a6495abb6474bfceb0a4ad")
    resultat = subprocess.run([sys.executable, "-m", "alembic", action, cible], cwd=API,
                              env=env, capture_output=True, text=True, timeout=120)
    assert resultat.returncode == 0, resultat.stderr[-4000:]


def migrer(base, serveur=True):
    alembic(base, "upgrade", revision().revision, serveur)


async def completer_schema(base):
    """Ajoute les colonnes plus récentes que la révision migrée : ces tests lisent les offres par le modèle courant"""
    def ajouter(connexion):
        operations = Operations(MigrationContext.configure(connexion))
        for table in (EnergyOffer.__table__, PDL.__table__):
            presentes = {c["name"] for c in inspect(connexion).get_columns(table.name)}
            for colonne in table.c:
                if colonne.name not in presentes:
                    operations.add_column(table.name, Column(colonne.name, colonne.type, nullable=True))

    async with base.begin() as conn:
        await conn.run_sync(ajouter)


async def administrer(url, sql):
    moteur = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with moteur.connect() as conn:
            await conn.execute(text(sql))
    finally:
        await moteur.dispose()


@pytest.fixture(params=["sqlite", "postgresql"])
def url_base(request, tmp_path):
    if request.param == "sqlite":
        yield f"sqlite+aiosqlite:///{tmp_path / 'catalogue.db'}"
    else:
        admin = request.getfixturevalue("postgres_url")
        nom = f"med284_{uuid4().hex}"
        asyncio.run(administrer(admin, f"CREATE DATABASE {nom}"))
        try:
            yield f"{admin.rsplit('/', 1)[0]}/{nom}"
        finally:
            asyncio.run(administrer(admin, f"DROP DATABASE {nom}"))


@pytest.fixture
async def base(url_base):
    moteur = create_async_engine(url_base)
    try:
        parent = revision().down_revision
        alembic(moteur, "upgrade", parent)
        if moteur.dialect.name == "sqlite":
            # Sur base vide, env.py crée le schéma courant et marque la tête, quelle que soit la cible.
            alembic(moteur, "stamp", parent)
        await completer_schema(moteur)
        yield moteur
    finally:
        await moteur.dispose()


def base_six_close(offres):
    return next(o for o in offres if chaine(o) == ("BASE", 6) and o.get("valid_to"))


def valeurs_offre(offre):
    valeurs = dict(offre)
    for champ in ("valid_from", "valid_to", "price_updated_at"):
        if champ in valeurs:
            valeurs[champ] = datetime.fromisoformat(valeurs[champ])
    for champ in ("subscription_price", *KWH[offre["offer_type"]]):
        valeurs[champ] = Decimal(valeurs[champ])
    return valeurs


async def instantane(base):
    async with base.connect() as conn:
        async def lignes(modele):
            resultat = await conn.execute(select(modele.__table__))
            return {r["id"]: dict(r) for r in resultat.mappings()}

        return await lignes(EnergyOffer), await lignes(PDL)


@pytest.fixture
async def avant(base):
    donnees = catalogue()
    reference = base_six_close(donnees["offers"])
    ecodigo = str(uuid4())
    utilisateur = str(uuid4())
    async with base.begin() as conn:
        await conn.execute(insert(EnergyProvider), [donnees["provider"], {"id": ecodigo, "name": "Ecodigo"}])
        for offre in donnees["offers"]:
            await conn.execute(insert(EnergyOffer).values(**valeurs_offre(offre)))
        copie = dict(valeurs_offre(reference), id=str(uuid4()), provider_id=ecodigo)
        await conn.execute(insert(EnergyOffer).values(**copie))
        await conn.execute(insert(User).values(id=utilisateur, email="med284@example.org", hashed_password="x",
                                               client_id="med284", client_secret="x"))
        await conn.execute(insert(PDL).values(user_id=utilisateur, usage_point_id="12345678901234",
                                              selected_offer_id=reference["id"]))
    return await instantane(base)


def a_paris(jour, heure=time.min):
    return datetime.combine(date.fromisoformat(jour), heure, PARIS).astimezone(UTC)


def en_vigueur(offre, instant):
    return ((offre["valid_from"] is None or offre["valid_from"] <= instant)
            and (offre["valid_to"] is None or instant <= offre["valid_to"]))


def test_une_tete_et_ascendance():
    rev = revision()
    assert len(scripts().get_heads()) == 1
    assert TETE_INITIALE in {r.revision for r in scripts().iterate_revisions(rev.down_revision, "base")}


def test_temoin_semis_et_lacune_de_mars_2026(avant):
    offres, pdls = avant
    fournisseur = catalogue()["provider"]["id"]
    edf = [o for o in offres.values() if o["provider_id"] == fournisseur]
    assert len(offres) == 51 and len(edf) == 50
    assert sum(o["valid_to"] is None for o in edf) == 26
    assert sum(o["valid_to"] is not None for o in edf) == 24
    assert [p["selected_offer_id"] for p in pdls.values()] == [base_six_close(edf)["id"]]
    mars = [o["base_price"] for o in edf if chaine(o) == ("BASE", 6) and en_vigueur(o, a_paris("2026-03-15"))]
    assert mars == [Decimal("0.1952")]
    assert Decimal("0.1940") not in mars


async def test_ajouts_recalages_et_lignes_preservees(base, avant):
    migrer(base)
    offres, pdls = await instantane(base)
    anciennes, anciens_pdls = avant
    assert pdls == anciens_pdls
    assert anciennes.keys() <= offres.keys()
    nouveaux = offres.keys() - anciennes.keys()
    assert len(nouveaux) == 120
    edf = catalogue()["provider"]["id"]
    periodes = source()["periodes"]
    revisees = {chaine(g) for g in periodes[4]["grilles"]}
    recalees = 0
    for identifiant, ancienne in anciennes.items():
        attendue = ancienne
        if ancienne["provider_id"] == edf and ancienne["valid_to"] and chaine(ancienne) in revisees:
            attendue = dict(ancienne, valid_from=a_paris("2025-08-01"), valid_to=a_paris("2026-01-31", time(23, 59, 59)))
            recalees += 1
        assert offres[identifiant] == attendue, identifiant
    assert recalees == 24

    attendues = {(p["debut"], chaine(g)): (p, g) for p in periodes[:6] if p["debut"] != "2025-08-01"
                 for g in p["grilles"]}
    for identifiant in nouveaux:
        offre = offres[identifiant]
        assert offre["provider_id"] == edf and offre["name"] == "Tarif Bleu"
        assert offre["is_active"] is False and offre["created_at"] and offre["price_updated_at"]
        assert offre["valid_from"] and offre["valid_to"]
        cle = (offre["valid_from"].astimezone(PARIS).date().isoformat(), chaine(offre))
        assert cle in attendues, cle
        periode, grille = attendues.pop(cle)
        assert offre["valid_from"] == a_paris(periode["debut"])
        assert offre["valid_to"] == a_paris(periode["fin"], time(23, 59, 59))
        for champ in ("subscription_price", *KWH[grille["offer_type"]]):
            assert offre[champ] == Decimal(grille[champ]), (cle, champ)
    assert not attendues


async def test_une_grille_par_jour_a_midi_de_paris(base, avant):
    migrer(base)
    offres, _ = await instantane(base)
    chaines = {chaine(g) for p in source()["periodes"][:6] for g in p["grilles"]}
    par_chaine = defaultdict(list)
    edf = catalogue()["provider"]["id"]
    for offre in offres.values():
        if offre["provider_id"] == edf:
            par_chaine[chaine(offre)].append(offre)
    jour = date(2023, 8, 1)
    while jour <= date(2026, 12, 24):
        midi = datetime.combine(jour, time(12), PARIS).astimezone(UTC)
        for cle in chaines:
            assert sum(en_vigueur(o, midi) for o in par_chaine[cle]) == 1, (jour, cle)
        jour += timedelta(days=1)


async def ids_visibles(base, historique):
    async with AsyncSession(base) as session:
        reponse = await list_offers(provider_id=None, include_history=historique, db=session)
        return {o["id"] for o in reponse.data}


async def test_liste_des_offres_avec_et_sans_historique(base, avant):
    courantes = await ids_visibles(base, False)
    historique = await ids_visibles(base, True)
    assert courantes == {i for i, o in avant[0].items() if o["is_active"] and o["valid_to"] is None}
    assert historique == avant[0].keys()
    migrer(base)
    assert await ids_visibles(base, False) == courantes
    apres = await ids_visibles(base, True)
    assert historique <= apres and len(apres - historique) == 120


async def test_rejeu_apres_stamp(base, avant):
    migrer(base)
    premier = await instantane(base)
    alembic(base, "stamp", revision().down_revision)
    migrer(base)
    assert await instantane(base) == premier


async def test_downgrade_restaure_les_deux_tables(base, avant):
    migrer(base)
    alembic(base, "downgrade", revision().down_revision)
    assert await instantane(base) == avant


async def test_downgrade_apres_selection_d_une_grille_ajoutee(base, avant):
    migrer(base)
    offres, _ = await instantane(base)
    ajouts = offres.keys() - avant[0].keys()
    assert ajouts, "Le PDL doit pouvoir choisir une grille ajoutée"
    async with base.begin() as conn:
        await conn.execute(update(PDL).values(selected_offer_id=min(ajouts)))
    alembic(base, "downgrade", revision().down_revision)
    offres, pdls = await instantane(base)
    assert offres == avant[0] and pdls.keys() == avant[1].keys()
    assert all(p["selected_offer_id"] is None or p["selected_offer_id"] in offres for p in pdls.values())


async def test_periode_deja_couverte(base, avant):
    edf = catalogue()["provider"]["id"]
    reference = base_six_close(o for o in avant[0].values() if o["provider_id"] == edf)
    # La grille englobe la période entière, sans en partager exactement les bornes.
    offre = dict(reference, id=str(uuid4()), valid_from=a_paris("2023-07-01"),
                 valid_to=a_paris("2024-01-31", time(23, 59, 59)))
    async with base.begin() as conn:
        await conn.execute(insert(EnergyOffer).values(**offre))
    origine = await instantane(base)
    migrer(base)
    offres, _ = await instantane(base)
    actives = [o["id"] for o in offres.values() if o["provider_id"] == edf and chaine(o) == ("BASE", 6)
               and en_vigueur(o, a_paris("2023-09-01", time(12)))]
    assert actives == [offre["id"]]
    assert len(offres.keys() - origine[0].keys()) == 119
    alembic(base, "downgrade", revision().down_revision)
    assert await instantane(base) == origine


async def test_grille_a_recaler_absente(base, avant):
    """Ancienne grille perdue : la période d'août 2025 est ajoutée comme les autres"""
    edf = catalogue()["provider"]["id"]
    reference = base_six_close(o for o in avant[0].values() if o["provider_id"] == edf)
    courante = next(o for o in avant[0].values() if o["provider_id"] == edf and chaine(o) == ("BASE", 6)
                    and o["valid_to"] is None)
    async with base.begin() as conn:
        await conn.execute(update(PDL).values(selected_offer_id=courante["id"]))
        await conn.execute(delete(EnergyOffer).where(EnergyOffer.id == reference["id"]))
    origine = await instantane(base)
    migrer(base)
    offres, _ = await instantane(base)
    assert len(offres.keys() - origine[0].keys()) == 121
    decembre = [o["base_price"] for o in offres.values() if o["provider_id"] == edf and chaine(o) == ("BASE", 6)
                and en_vigueur(o, a_paris("2025-12-15", time(12)))]
    assert decembre == [Decimal("0.1952")]
    alembic(base, "downgrade", revision().down_revision)
    assert await instantane(base) == origine


@pytest.mark.parametrize("exception", ["correction_manuelle", "prix_different", "fin_differente"])
async def test_recalage_cible_uniquement_les_anciennes_grilles_connues(base, avant, exception):
    edf = catalogue()["provider"]["id"]
    reference = base_six_close(o for o in avant[0].values() if o["provider_id"] == edf)
    changements = {
        "correction_manuelle": {"valid_from": a_paris("2025-09-01")},
        "prix_different": {"base_price": Decimal("0.19876")},
        "fin_differente": {"valid_to": a_paris("2026-07-31", time(12))},
    }
    async with base.begin() as conn:
        await conn.execute(update(EnergyOffer).where(EnergyOffer.id == reference["id"]).values(**changements[exception]))
    origine = await instantane(base)
    migrer(base)
    offres, _ = await instantane(base)
    assert offres[reference["id"]] == origine[0][reference["id"]]
    alembic(base, "downgrade", revision().down_revision)
    assert await instantane(base) == origine


async def test_mode_client(base, avant):
    migrer(base, serveur=False)
    assert await instantane(base) == avant


async def test_base_neuve_sans_edf(base):
    assert await instantane(base) == ({}, {})
    migrer(base)
    assert await instantane(base) == ({}, {})
    async with base.connect() as conn:
        assert (await conn.execute(select(EnergyProvider.id))).first() is None
