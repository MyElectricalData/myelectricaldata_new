"""Source des prix d'une offre : adresse du document, jour de lecture, empreinte SHA-256 (MED-300)

Revision ID: d7a3f1c8e5b2
Revises: c5e8a2d7f1b4
Create Date: 2026-12-30 12:00:00

- `energy_offers` : source_url, source_read_on, source_sha256 ; les trois décrivent une seule lecture.
- `offer_contributions` : source_read_on et source_sha256 déclarées par le contributeur (l'adresse est price_sheet_url),
  offer_url pour la page de l'offre.

Colonnes facultatives, sans valeur par défaut, créées aussi chez les clients : le modèle les lit à chaque offre.

Reprise, passerelle seulement (un client reçoit la source par la synchronisation du catalogue) : les grilles du Tarif
Bleu et de Tempo dont la puissance, le jour de début et les prix sont exactement ceux d'une période de
alembic/data/edf_tarifs_reglementes.json. Ni prix, ni offer_url, ni date de mise à jour n'est modifié, et une source
déjà renseignée, même en partie, est gardée.

Rejouable. Le retour arrière retire les colonnes, donc les sources saisies depuis.
"""

import json
import logging
from collections.abc import Iterator, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Union
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision: str = "d7a3f1c8e5b2"
down_revision: Union[str, None] = "c5e8a2d7f1b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "edf_tarifs_reglementes.json"
PARIS = ZoneInfo("Europe/Paris")

# (table, colonne, type)
COLUMNS: tuple[tuple[str, str, sa.types.TypeEngine[Any]], ...] = (
    ("energy_offers", "source_url", sa.String(1024)),
    ("energy_offers", "source_read_on", sa.Date()),
    ("energy_offers", "source_sha256", sa.String(64)),
    ("offer_contributions", "source_read_on", sa.Date()),
    ("offer_contributions", "source_sha256", sa.String(64)),
    ("offer_contributions", "offer_url", sa.String(1024)),
)

# Grille en vigueur : PDF du site d'EDF. Le fichier ne donne que la date de sa première lecture
CURRENT_PERIOD = "2026-08-01"
CURRENT_READ_ON = date(2026, 12, 26)
CURRENT_SHA256 = "a0c131fc33d0af392c444a308f2c4cbbe87b6ab5d40f8ddc57ecc1f073679d6c"
# Grilles closes : copies de web.archive.org. Une empreinte n'est donnée que si l'adresse d'archive, relue, rend bien
# le fichier lu ce jour-là ; sinon elle manque, sans être déduite
ARCHIVES_READ_ON = date(2026, 12, 25)
ARCHIVES_SHA256: dict[str, str] = {}

PRICE_FIELDS: dict[str, tuple[str, ...]] = {
    "BASE": ("base_price",),
    "HC_HP": ("hc_price", "hp_price"),
    "TEMPO": ("tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp"),
}
ALL_PRICES = ("subscription_price", *(field for fields in PRICE_FIELDS.values() for field in fields))

providers = sa.table("energy_providers", sa.column("id", sa.String), sa.column("name", sa.String))


def _offers() -> sa.TableClause:
    """Table décrite ici, sans le modèle : la migration ne suit pas ses évolutions, et aucun onupdate ne touche updated_at"""
    from models.base import TZDateTime

    return sa.table(
        "energy_offers",
        sa.column("id", sa.String),
        sa.column("provider_id", sa.String),
        sa.column("name", sa.String),
        sa.column("offer_type", sa.String),
        sa.column("power_kva", sa.Integer),
        *(sa.column(field, sa.Numeric(10, 5)) for field in ALL_PRICES),
        sa.column("valid_from", TZDateTime()),
        sa.column("source_url", sa.String),
        sa.column("source_read_on", sa.Date),
        sa.column("source_sha256", sa.String),
    )


def _existing_columns() -> set[tuple[str, str]]:
    inspector = sa.inspect(op.get_bind())
    return {(table, column["name"]) for table in {c[0] for c in COLUMNS} for column in inspector.get_columns(table)}


def _sources() -> Iterator[tuple[dict[str, Any], str, dict[str, Any]]]:
    """(grille, jour de début, source) de chaque grille réglementée du fichier"""
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    for period in data["periodes"]:
        start = period["debut"]
        if start == CURRENT_PERIOD:
            url, read_on, sha256 = data["source"]["url"], CURRENT_READ_ON, CURRENT_SHA256
        elif start < CURRENT_PERIOD:
            url, read_on, sha256 = period["url"], ARCHIVES_READ_ON, ARCHIVES_SHA256.get(start)
        else:
            # Période ajoutée au fichier après cette migration : sa lecture n'est pas connue ici
            continue
        for grid in period["grilles"]:
            yield grid, start, {"source_url": url, "source_read_on": read_on, "source_sha256": sha256}


def _fill_regulated_grids() -> int:
    offers = _offers()
    bind = op.get_bind()
    query = (
        sa.select(offers)
        .join(providers, providers.c.id == offers.c.provider_id)
        .where(
            providers.c.name == "EDF",
            # Tempo s'appelle « Tempo » en vente, et « Tarif Bleu » dans l'historique ajouté par MED-284
            (offers.c.name == "Tarif Bleu") | ((offers.c.name == "Tempo") & (offers.c.offer_type == "TEMPO")),
            offers.c.valid_from.is_not(None),
            offers.c.source_url.is_(None),
            offers.c.source_read_on.is_(None),
            offers.c.source_sha256.is_(None),
        )
    )
    rows = [
        (row, row["valid_from"].astimezone(PARIS).date().isoformat()) for row in bind.execute(query).mappings().all()
    ]
    count = 0
    for grid, start, source in _sources():
        prices = {field: Decimal(grid[field]) for field in ("subscription_price", *PRICE_FIELDS[grid["offer_type"]])}
        ids = [
            row["id"]
            for row, day in rows
            if day == start
            and (row["offer_type"], row["power_kva"]) == (grid["offer_type"], grid["power_kva"])
            and all(row[field] == price for field, price in prices.items())
        ]
        if ids:
            bind.execute(offers.update().where(offers.c.id.in_(ids)).values(**source))
            count += len(ids)
    return count


def upgrade() -> None:
    from config import settings

    offline = bool(op.get_context().as_sql)
    existing = set() if offline else _existing_columns()
    for table, name, column_type in COLUMNS:
        if (table, name) not in existing:
            op.add_column(table, sa.Column(name, column_type, nullable=True))

    # Client : rien à reprendre. SQL hors ligne (--sql) : aucune ligne à lire pour décider
    if settings.SERVER_MODE and not offline:
        logger.info("Source des tarifs réglementés EDF : %d grilles renseignées", _fill_regulated_grids())


def downgrade() -> None:
    existing = {column[:2] for column in COLUMNS} if op.get_context().as_sql else _existing_columns()
    for table, name, _ in reversed(COLUMNS):
        if (table, name) in existing:
            op.drop_column(table, name)
