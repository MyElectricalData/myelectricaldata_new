# ruff: noqa: F811
"""Migration de la source des grilles EDF sur la passerelle et chez les clients."""

from datetime import date, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from src.models import EnergyOffer, EnergyProvider, OfferContribution
from tests.unit.postgres_reel import postgres_url  # noqa: F401
from tests.unit.test_med284_tarifs_reglementes_source import KWH, source

from .test_med284_migration_tarifs_reglementes import a_paris, alembic, scripts, url_base as url_base

PARENT = "c5e8a2d7f1b4"
EMPREINTE_EDF = "a0c131fc33d0af392c444a308f2c4cbbe87b6ab5d40f8ddc57ecc1f073679d6c"
EMPREINTES_ARCHIVES = {"2023-08-01": "e040c67a9e7d1140d4dd6cf4863141402ad09a399c6dd2f1ce6930971ee1bcef", "2024-02-01": "9b8d088bb8960e61a610eebf26344c09adcfbee1a178bc2aee376ceb1f91b419", "2024-11-01": "bfbc323748c8ad53cdf074dd2377c508f9ee5bdd62dfca1a59bcd83107c7805d", "2025-02-01": "dd6bc13f02f00c8eee6f9ff5c6cb3089abb4c7b80abb4b0aa99e80a0dbfe43dd", "2025-08-01": "93286590cba9e9301281cd2629319f451a26590266b6101ecfff6bccff9a6106", "2026-02-01": "14041285e302d4ac806eedc522b0aeca83f65bd1a785e45a29a8fbc497217613"}
ARCHIVES_CONFIRMEES: set[str] = set()

VIDE = (None, None, None)
COMMUN = {"source_read_on": "DATE", "source_sha256": "VARCHAR(64)"}
COLONNES = {
    EnergyOffer: {"source_url": "VARCHAR(1024)", **COMMUN},
    OfferContribution: {"offer_url": "VARCHAR(1024)", **COMMUN},
}


def test_une_seule_tete_apres_la_revision_initiale():
    historique = scripts()
    assert len(historique.get_heads()) == 1
    assert list(historique.iterate_revisions("head", PARENT))


@pytest.mark.parametrize("modele", COLONNES)
def test_colonnes_facultatives_du_modele(modele):
    colonnes = modele.__table__.c
    for nom, type_sql in COLONNES[modele].items():
        assert nom in colonnes
        colonne = colonnes[nom]
        assert str(colonne.type) == type_sql and colonne.nullable
        assert colonne.default is None and colonne.server_default is None


def verifier_schema(connexion, presentes):
    inspection = sa.inspect(connexion)
    for modele, attendues in COLONNES.items():
        colonnes = {c["name"]: c for c in inspection.get_columns(modele.__tablename__)}
        if not presentes:
            assert attendues.keys().isdisjoint(colonnes)
            continue
        assert attendues.keys() <= colonnes.keys()
        for nom, type_sql in attendues.items():
            colonne = colonnes[nom]
            assert str(colonne["type"]) == type_sql and colonne["nullable"] and colonne["default"] is None


def catalogue():
    fichier = source()
    grilles, attendues = {}, {}
    for periode in fichier["periodes"]:
        debut, fin = periode["debut"], periode["fin"]
        if fin:
            empreinte = EMPREINTES_ARCHIVES[debut] if debut in ARCHIVES_CONFIRMEES else None
            lecture = (periode["url"], date(2026, 12, 25), empreinte)
        else:
            lecture = (fichier["source"]["url"], date(2026, 12, 26), EMPREINTE_EDF)
        for grille in periode["grilles"]:
            option = grille["offer_type"]
            prix = {cle: Decimal(grille[cle]) for cle in ("subscription_price", *KWH[option])}
            identifiant = str(uuid4())
            # Tempo s'appelle « Tarif Bleu » dans l'historique ajouté par MED-284, comme en production.
            # Même jour civil, y compris si l'offre n'a pas commencé à minuit pile.
            heure = time(12) if grille["power_kva"] == 3 else time.min
            grilles[identifiant] = dict(
                provider_id="edf", name="Tempo" if option == "TEMPO" and fin is None else "Tarif Bleu",
                offer_type=option, power_kva=grille["power_kva"], is_active=fin is None,
                valid_from=a_paris(debut, heure), valid_to=a_paris(fin, time(23, 59, 59)) if fin else None,
                offer_url="https://example.test/vente", price_updated_at=a_paris("2026-12-01"),
                updated_at=a_paris("2026-12-02"), **prix,
            )
            attendues[identifiant] = lecture

    assert sum(g["valid_to"] is None for g in grilles.values()) == 26
    assert sum(g["valid_to"] is not None for g in grilles.values()) == 144
    base = next(g for g in grilles.values() if g["offer_type"] == "BASE" and g["is_active"])
    for cle, valeur in {
        "provider_id": "autre", "name": "Zen", "power_kva": 42, "offer_type": "EJP",
        "valid_from": base["valid_from"] + timedelta(days=1),
        "subscription_price": base["subscription_price"] + Decimal("0.01"),
    }.items():
        grilles[cle] = base | {cle: valeur}
        attendues[cle] = VIDE
    for option, champs in KWH.items():
        temoin = next(g for g in grilles.values() if g["offer_type"] == option and not g["is_active"])
        for champ in champs:
            grilles[champ] = temoin | {champ: temoin[champ] + Decimal("0.0001")}
            attendues[champ] = VIDE
    return grilles, attendues


async def photo(base, avec_source=False):
    champs = COLONNES[EnergyOffer]
    colonnes = [c for c in EnergyOffer.__table__.c if avec_source or c.name not in champs]
    async with base.connect() as conn:
        lignes = (await conn.execute(sa.select(*colonnes))).mappings()
        return {ligne.id: dict(ligne) for ligne in lignes}


@pytest.mark.parametrize("serveur", [True, False], ids=["passerelle", "client"])
async def test_migration_reprise_rejeu_et_retour_arriere(url_base, serveur):
    base = create_async_engine(url_base)
    try:
        alembic(base, "upgrade", PARENT, serveur)
        if base.dialect.name == "sqlite":
            # Sur base vide, env.py crée le schéma courant et marque la tête, même en ciblant le parent.
            alembic(base, "downgrade", PARENT, serveur)
        grilles, attendues = catalogue()
        async with base.begin() as conn:
            await conn.run_sync(verifier_schema, False)
            await conn.execute(sa.insert(EnergyProvider), [{"id": "edf", "name": "EDF"}, {"id": "autre", "name": "Autre"}])
            for identifiant, grille in grilles.items():
                await conn.execute(sa.insert(EnergyOffer).values(id=identifiant, **grille))
        avant = await photo(base)
        assert avant.keys() == grilles.keys()
        alembic(base, "upgrade", "head", serveur)
        async with base.connect() as conn:
            await conn.run_sync(verifier_schema, True)
        assert await photo(base) == avant
        apres = await photo(base, True)
        documentees = [o for o in apres.values() if o["source_url"] is not None]
        assert sum(o["valid_to"] is None for o in documentees) == (26 if serveur else 0)
        assert sum(o["valid_to"] is not None for o in documentees) == (144 if serveur else 0)
        for identifiant, lecture in attendues.items():
            assert tuple(apres[identifiant][c] for c in COLONNES[EnergyOffer]) == (lecture if serveur else VIDE), identifiant

        # Au rejeu, même une adresse seule doit rester intacte. updated_at fixé : le modèle l'avancerait (onupdate).
        async with base.begin() as conn:
            for identifiant, lecture in zip(list(grilles)[:2], [
                ("https://example.test/a", None, None), ("https://example.test/b", date(2025, 1, 1), "ab" * 32),
            ], strict=True):
                await conn.execute(sa.update(EnergyOffer).where(EnergyOffer.id == identifiant)
                                   .values(updated_at=avant[identifiant]["updated_at"],
                                           **dict(zip(COLONNES[EnergyOffer], lecture, strict=True))))
        temoin = await photo(base, True)
        alembic(base, "stamp", PARENT, serveur)
        alembic(base, "upgrade", "head", serveur)
        assert await photo(base, True) == temoin
        alembic(base, "downgrade", PARENT, serveur)
        async with base.connect() as conn:
            await conn.run_sync(verifier_schema, False)
        assert await photo(base) == avant
    finally:
        await base.dispose()
