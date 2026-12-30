"""Normalisation réversible des URL par défaut figées en base."""

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import JSON, insert, null, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from src.models import EnergyOffer, EnergyProvider
from tests.integration.test_med284_migration_tarifs_reglementes import (
    alembic, completer_schema, scripts, url_base as base_de_test,
)
from tests.unit.postgres_reel import postgres_url  # noqa: F401

url_base = base_de_test

PARENT = "b4d7f1a9c6e2"
LOCALE = "https://cdn.prod.website-files.com/615af985c108852be8901cfa/688b6fcff1d0a686a80761d5_76e7d2dffb9053aa443fd116a2b022f7_DOC%20Grille%20tarifaire%20electricite%20100%20locale%20fixe%201%20an%2001082025.pdf"
FRANCAISE = "https://cdn.prod.website-files.com/615af985c108852be8901cfa/688b7b0241867184285ec473_ac29f3c6efb209797cc696cf1d421f69_DOC%20Grille%20Tarifaire%20elec%20100%20fran%C3%A7aise%20fixe%201%20an%20010825.pdf"
VE = "https://cdn.prod.website-files.com/615af985c108852be8901cfa/688b3cfc505fecedaf50d6f5_a21bf56bba165b3760c175fe83b9c903_DOC%20Grille%20Tarifaire%20elec%20100%25%20VE%20010825.pdf"
STABLE = "https://particuliers.alpiq.fr/grille-tarifaire/particuliers/PRIX_STABLE_18.pdf"
GENERAL = "https://particuliers.alpiq.fr/grille-tarifaire/particuliers/gtr_elec_part.pdf"
ALTERNA = [LOCALE, FRANCAISE, VE]
ALPIQ = [STABLE, GENERAL]
HELLOWATT = ["https://www.hellowatt.fr/fournisseurs/alpiq/electricite"]
PERSO = ["https://example.org/b", "https://example.org/a"]
EDF = "https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres"
TOTALENERGIES = "https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT"
MINT = "https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs"
# Défauts du code avant la migration : figés, ceux d'aujourd'hui ont changé (MED-290)
ANCIENS_DEFAUTS = {
    "EDF": [f"{EDF}/Grille_prix_Tarif_Bleu.pdf", f"{EDF}/grille-prix-zen-week-end.pdf"],
    "TotalEnergies": [
        f"{TOTALENERGIES}/grille-tarifaire-offre-essentielle-souscrite-a-partir-du-03-03-2022-particuliers.pdf",
        f"{TOTALENERGIES}/grille-tarifaire-verte-fixe-particuliers.pdf",
    ],
    "Mint Énergie": [f"{MINT}_21912_ONLINE_GREEN.pdf", f"{MINT}_23012_CLASSIC_GREEN.pdf", f"{MINT}_23224_SMART_GREEN.pdf"],
}
TEMOINS = ["Enercoop", "Priméo Énergie", "Vattenfall", "Ekwateur", "Engie", "Octopus", "EDF"]


def revision():
    trouvees = [r for r in scripts().walk_revisions() if "med283_urls_scrapers" in Path(r.path).read_text("utf-8")]
    assert len(trouvees) == 1, "Une migration med283_urls_scrapers est attendue"
    return trouvees[0]


@pytest.fixture
async def base(url_base):
    moteur = create_async_engine(url_base)
    try:
        alembic(moteur, "upgrade", PARENT)
        if moteur.dialect.name == "sqlite":
            # SQLite marque la tête lors de la création du schéma.
            alembic(moteur, "stamp", PARENT)
        await completer_schema(moteur)
        yield moteur
    finally:
        await moteur.dispose()


def test_ascendance():
    assert revision().down_revision == PARENT
    assert len(scripts().get_heads()) == 1


async def semer(base, listes):
    async with base.begin() as conn:
        for nom, urls in listes.items():
            identifiant = str(uuid4())
            await conn.execute(
                insert(EnergyProvider).values(
                    id=identifiant,
                    name=nom,
                    scraper_urls=urls,
                    logo_url="https://example.org/logo",
                    website="https://example.org",
                )
            )
            await conn.execute(
                insert(EnergyOffer).values(
                    provider_id=identifiant,
                    name="Offre historique",
                    offer_type="BASE",
                    subscription_price=15,
                    base_price=0.25,
                )
            )


async def photo(base):
    async with base.connect() as conn:
        fournisseurs = (await conn.execute(select(EnergyProvider.__table__))).mappings()
        offres = (await conn.execute(select(EnergyOffer.__table__))).mappings()
        return {r.name: dict(r) for r in fournisseurs}, {r.id: dict(r) for r in offres}


def verifier(origine, actuel, urls_attendues, horodatages_libres):
    fournisseurs, offres = actuel
    assert offres == origine[1]
    assert fournisseurs.keys() == origine[0].keys()
    for nom, ligne in fournisseurs.items():
        attendue = origine[0][nom] | {"scraper_urls": urls_attendues[nom]}
        if nom in horodatages_libres:
            attendue["updated_at"] = ligne["updated_at"]
        assert ligne == attendue, nom


@pytest.mark.parametrize(
    ("alterna", "alpiq"),
    [
        (ALTERNA, ALPIQ),
        (PERSO, HELLOWATT),
        (ALTERNA[::-1], ALPIQ[::-1]),
        (ALTERNA[:2], ALPIQ[:1]),
        (ALTERNA + PERSO[:1], ALPIQ + PERSO[:1]),
        (PERSO, PERSO),
        ([], []),
        (JSON.NULL, JSON.NULL),
        (null(), null()),
        (ALTERNA, [GENERAL]),
    ],
    ids=[
        "anciens",
        "hellowatt",
        "inverses",
        "tronques",
        "ajouts",
        "personnalises",
        "vides",
        "null-json",
        "null-sql",
        "general-seul",
    ],
)
async def test_aller_retour(base, alterna, alpiq):
    listes = dict.fromkeys(TEMOINS, PERSO) | {"Témoin": ALTERNA, "Alterna": alterna, "ALPIQ": alpiq}
    await semer(base, listes)
    origine = await photo(base)
    depart = {nom: f["scraper_urls"] for nom, f in origine[0].items()}
    montee = depart.copy()
    if depart["Alterna"] == ALTERNA:
        montee["Alterna"] = None
    if depart["ALPIQ"] in (ALPIQ, HELLOWATT):
        montee["ALPIQ"] = None
    cible = revision().revision
    alembic(base, "upgrade", cible)
    premier = await photo(base)
    verifier(origine, premier, montee, {n for n in depart if depart[n] != montee[n]})

    descente = montee.copy()
    for nom, defaut in [("Alterna", ALTERNA), ("ALPIQ", ALPIQ)]:
        if montee[nom] is None:
            descente[nom] = defaut
    alembic(base, "downgrade", PARENT)
    retour = await photo(base)
    touches = {n for n in montee if descente[n] != montee[n]}
    verifier(premier, retour, descente, touches)
    alembic(base, "upgrade", cible)
    verifier(premier, await photo(base), montee, touches)


@pytest.mark.parametrize("listes", [{}, {"Témoin": ALTERNA, "EDF": ALPIQ}], ids=["vide", "sans-cibles"])
async def test_sans_fournisseurs_vises(base, listes):
    await semer(base, listes)
    avant = await photo(base)
    alembic(base, "upgrade", revision().revision)
    assert await photo(base) == avant


async def test_mode_client(base):
    """Un client ne lit pas les fournisseurs : rien n'y change, ni à la montée ni à la descente."""
    await semer(base, {"Alterna": ALTERNA, "ALPIQ": HELLOWATT, "EDF": null()})
    avant = await photo(base)
    alembic(base, "upgrade", revision().revision, serveur=False)
    assert await photo(base) == avant
    alembic(base, "downgrade", PARENT, serveur=False)
    assert await photo(base) == avant


@pytest.mark.parametrize("nom", ANCIENS_DEFAUTS)
async def test_defauts_encore_bons_liberes(base, nom):
    """Figés en base, ils survivraient à leur prochain changement dans le code."""
    defaut = ANCIENS_DEFAUTS[nom]
    await semer(base, {nom: defaut, "Témoin": defaut})
    origine = await photo(base)
    alembic(base, "upgrade", revision().revision)
    verifier(origine, await photo(base), {nom: None, "Témoin": defaut}, {nom})
    alembic(base, "downgrade", PARENT)
    verifier(origine, await photo(base), {nom: defaut, "Témoin": defaut}, {nom})


async def test_page_commerciale_totalenergies(base):
    """L'ancien défaut sans aucun prix est libéré ; une liste réordonnée à la main ne l'est pas."""
    page = ["https://totalenergies.fr/particuliers/electricite-gaz/offres/electricite"]
    await semer(base, {"TotalEnergies": page, "EDF": ANCIENS_DEFAUTS["EDF"][::-1]})
    origine = await photo(base)
    alembic(base, "upgrade", revision().revision)
    attendu = {"TotalEnergies": None, "EDF": origine[0]["EDF"]["scraper_urls"]}
    verifier(origine, await photo(base), attendu, {"TotalEnergies"})


async def test_liste_modifiee_pendant_la_migration(base):
    """PostgreSQL : la migration attend l'administrateur qui enregistre, puis respecte sa liste."""
    if base.dialect.name != "postgresql":
        pytest.skip("SQLite n'a qu'un écrivain à la fois")
    await semer(base, {"Alterna": ALTERNA})
    async with base.connect() as admin:
        await admin.execute(update(EnergyProvider).values(scraper_urls=PERSO))
        montee = asyncio.create_task(asyncio.to_thread(alembic, base, "upgrade", revision().revision))
        bloquees = 0
        for _ in range(200):
            async with base.connect() as temoin:
                bloquees = await temoin.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))
            if bloquees or montee.done():
                break
            await asyncio.sleep(0.05)
        assert bloquees and not montee.done(), "La migration n'a pas attendu l'écriture en cours"
        await admin.commit()
    await montee
    assert (await photo(base))[0]["Alterna"]["scraper_urls"] == PERSO
