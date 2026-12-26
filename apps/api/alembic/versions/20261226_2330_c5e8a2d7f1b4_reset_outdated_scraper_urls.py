"""Adresses de lecture par défaut figées en base (med283_urls_scrapers)

Revision ID: c5e8a2d7f1b4
Revises: b4d7f1a9c6e2
Create Date: 2026-12-26 23:30:00

Jusqu'à MED-283, l'écran d'administration enregistrait en base les adresses par défaut du code, et la base passe avant
le code. Alterna relirait donc ses PDF d'août 2025, toujours en ligne, et ALPIQ un document que son site interdit aux
robots. Une liste strictement égale à un ancien défaut devient NULL : le scraper suit alors les adresses du code. Celles
d'EDF, de TotalEnergies et de Mint sont encore bonnes : les libérer évite la même panne à leur prochain changement.

Une liste modifiée à la main n'est jamais touchée, aucune offre non plus. Passerelle seulement : un client ne lit pas
les fournisseurs. Le retour arrière rend l'ancien défaut aux fournisseurs dont la liste est vide (NULL), comme le ferait
l'ancien code à l'ouverture de l'écran.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "c5e8a2d7f1b4"
down_revision: Union[str, None] = "b4d7f1a9c6e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ALTERNA_CDN = "https://cdn.prod.website-files.com/615af985c108852be8901cfa/"
ALPIQ_SITE = "https://particuliers.alpiq.fr/grille-tarifaire/particuliers/"
EDF_SITE = "https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/"
TOTALENERGIES_SITE = "https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT/"
MINT_SITE = "https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs_"

# Anciens défauts de chaque fournisseur ; le premier est celui que rend le retour arrière
FORMER_DEFAULTS: dict[str, list[list[str]]] = {
    "Alterna": [
        [
            ALTERNA_CDN + "688b6fcff1d0a686a80761d5_76e7d2dffb9053aa443fd116a2b022f7_DOC%20Grille%20tarifaire"
            "%20electricite%20100%20locale%20fixe%201%20an%2001082025.pdf",
            ALTERNA_CDN + "688b7b0241867184285ec473_ac29f3c6efb209797cc696cf1d421f69_DOC%20Grille%20Tarifaire"
            "%20elec%20100%20fran%C3%A7aise%20fixe%201%20an%20010825.pdf",
            ALTERNA_CDN + "688b3cfc505fecedaf50d6f5_a21bf56bba165b3760c175fe83b9c903_DOC%20Grille%20Tarifaire"
            "%20elec%20100%25%20VE%20010825.pdf",
        ],
    ],
    "ALPIQ": [
        [ALPIQ_SITE + "PRIX_STABLE_18.pdf", ALPIQ_SITE + "gtr_elec_part.pdf"],
        ["https://www.hellowatt.fr/fournisseurs/alpiq/electricite"],
    ],
    "EDF": [[EDF_SITE + "Grille_prix_Tarif_Bleu.pdf", EDF_SITE + "grille-prix-zen-week-end.pdf"]],
    "TotalEnergies": [
        [
            TOTALENERGIES_SITE + "grille-tarifaire-offre-essentielle-souscrite-a-partir-du-03-03-2022-particuliers.pdf",
            TOTALENERGIES_SITE + "grille-tarifaire-verte-fixe-particuliers.pdf",
        ],
        # Page commerciale posée par l'ancien script migrations/add_scraper_urls_to_providers.py : aucun prix à y lire
        ["https://totalenergies.fr/particuliers/electricite-gaz/offres/electricite"],
    ],
    "Mint Énergie": [
        [MINT_SITE + "21912_ONLINE_GREEN.pdf", MINT_SITE + "23012_CLASSIC_GREEN.pdf", MINT_SITE + "23224_SMART_GREEN.pdf"],
    ],
}


def _skipped() -> bool:
    from config import settings

    # Client : rien à écrire. SQL hors ligne (--sql) : aucune ligne à lire pour décider
    return not settings.SERVER_MODE or bool(op.get_context().as_sql)


def _providers() -> sa.TableClause:
    from models.base import TZDateTime

    return sa.table(
        "energy_providers",
        sa.column("id", sa.String),
        sa.column("name", sa.String),
        sa.column("scraper_urls", sa.JSON(none_as_null=True)),
        sa.column("updated_at", TZDateTime()),
    )


def _rewrite(bind: sa.Connection, new_urls: dict[str, list[str] | None], former: dict[str, list[list[str] | None]]) -> None:
    """Remplace la liste d'un fournisseur si elle est une des `former` ; comparée ici, le type json n'a pas d'égalité"""
    providers = _providers()
    # Lignes verrouillées (PostgreSQL) : une liste modifiée dans l'écran entre la lecture et l'écriture serait perdue
    query = (
        sa.select(providers.c.id, providers.c.name, providers.c.scraper_urls)
        .where(providers.c.name.in_(former))
        .with_for_update()
    )
    for row in bind.execute(query).all():
        if row.scraper_urls in former[row.name]:
            bind.execute(
                providers.update()
                .where(providers.c.id == row.id)
                .values(scraper_urls=new_urls[row.name], updated_at=datetime.now(UTC))
            )


def upgrade() -> None:
    if not _skipped():
        _rewrite(op.get_bind(), dict.fromkeys(FORMER_DEFAULTS), {name: [*urls] for name, urls in FORMER_DEFAULTS.items()})


def downgrade() -> None:
    if not _skipped():
        _rewrite(
            op.get_bind(),
            {name: urls[0] for name, urls in FORMER_DEFAULTS.items()},
            {name: [None] for name in FORMER_DEFAULTS},
        )
