"""Historique des tarifs réglementés d'EDF au catalogue (MED-284)

Revision ID: b4d7f1a9c6e2
Revises: a8c4e2f6b3d1
Create Date: 2026-12-25 23:00:00

Le coût d'un jour passé suit la grille du Tarif Bleu ou de Tempo en vigueur ce jour-là : le catalogue doit donc
connaître les grilles passées. Il n'en avait qu'une par puissance, aux prix d'août 2025, sans date de début et
prolongée à tort jusqu'au 31/07/2026 (la grille de février 2026 manquait).

- grilles closes aux prix d'août 2025 : dates recalées sur leur vraie période (01/08/2025 - 31/01/2026) ;
- autres périodes closes depuis août 2023 : grilles ajoutées, inactives, donc jamais proposées comme courantes.

Prix lus dans alembic/data/edf_tarifs_reglementes.json (source et licence dans le fichier), sans appel réseau.
Passerelle seulement : un client reçoit ces lignes par la synchronisation du catalogue, qui efface toute offre
absente de la passerelle. Aucune grille ouverte ni aucun PDL n'est modifié.

Rejouable : une période déjà couverte n'est pas ajoutée, une grille déjà recalée ne correspond plus. Le retour
arrière retire les seules lignes ajoutées (identifiants calculés) et rend leurs dates aux grilles recalées. Il ne
distingue pas une grille saisie à la main avec exactement les dates et les prix recalés.
"""

import json
import logging
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, time
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Union
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision: str = "b4d7f1a9c6e2"
down_revision: Union[str, None] = "a8c4e2f6b3d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "edf_tarifs_reglementes.json"
PARIS = ZoneInfo("Europe/Paris")
NAME = "Tarif Bleu"
# Période de la grille close du catalogue, et la fin qu'elle portait à tort
RESTATED_PERIOD = "2025-08-01"
PREVIOUS_END = "2026-07-31"

PRICE_FIELDS: dict[str, tuple[str, ...]] = {
    "BASE": ("base_price",),
    "HC_HP": ("hc_price", "hp_price"),
    "TEMPO": ("tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp"),
}
DATE_FIELDS = ("valid_from", "valid_to", "price_updated_at", "created_at", "updated_at")
ALL_PRICES = ("subscription_price", *(field for fields in PRICE_FIELDS.values() for field in fields))

providers = sa.table("energy_providers", sa.column("id", sa.String), sa.column("name", sa.String))
pdls = sa.table("pdls", sa.column("selected_offer_id", sa.String))
contributions = sa.table("offer_contributions", sa.column("existing_offer_id", sa.String))


@cache
def _offers() -> sa.TableClause:
    """Table décrite ici, sans le modèle : la migration ne suit pas ses évolutions, et aucun onupdate ne touche updated_at"""
    # Import à l'usage : `src` n'est dans le chemin que sous env.py, pas pour qui lit seulement les révisions
    from models.base import TZDateTime

    return sa.table(
        "energy_offers",
        sa.column("id", sa.String),
        sa.column("provider_id", sa.String),
        sa.column("name", sa.String),
        sa.column("offer_type", sa.String),
        sa.column("power_kva", sa.Integer),
        *(sa.column(field, sa.Numeric(10, 5)) for field in ALL_PRICES),
        *(sa.column(field, TZDateTime()) for field in DATE_FIELDS),
        sa.column("is_active", sa.Boolean),
    )


def _start(day: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), time.min, PARIS).astimezone(UTC)


def _end(day: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), time(23, 59, 59), PARIS).astimezone(UTC)


def _skipped() -> bool:
    from config import settings

    # Client : rien à écrire. SQL hors ligne (--sql) : aucune ligne à lire pour décider
    return not settings.SERVER_MODE or bool(op.get_context().as_sql)


def _closed_grids() -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """(période, grille) du fichier, périodes closes seulement"""
    for period in json.loads(DATA_FILE.read_text(encoding="utf-8"))["periodes"]:
        if period["fin"] is not None:
            for grid in period["grilles"]:
                yield period, grid


def _prices(grid: dict[str, Any]) -> dict[str, Decimal]:
    return {field: Decimal(grid[field]) for field in ("subscription_price", *PRICE_FIELDS[grid["offer_type"]])}


def _grid_id(period: dict[str, Any], grid: dict[str, Any]) -> str:
    key = f"myelectricaldata/edf-tarif-reglemente/{period['debut']}/{grid['offer_type']}/{grid['power_kva']}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def _edf_rows(bind: sa.Connection) -> list[dict[str, Any]]:
    offers = _offers()
    query = sa.select(offers).join(providers, providers.c.id == offers.c.provider_id).where(providers.c.name == "EDF")
    return [dict(row) for row in bind.execute(query).mappings()]


def _restate(bind: sa.Connection, before: tuple[Any, Any], after: tuple[Any, Any]) -> int:
    """Change les dates `before` en `after` des grilles aux prix exacts de la période recalée"""
    offers = _offers()
    rows = _edf_rows(bind)
    count = 0
    for period, grid in _closed_grids():
        if period["debut"] != RESTATED_PERIOD:
            continue
        prices = _prices(grid)
        for row in rows:
            if (
                row["name"] == NAME
                and (row["offer_type"], row["power_kva"]) == (grid["offer_type"], grid["power_kva"])
                and (row["valid_from"], row["valid_to"]) == before
                and all(row[field] == price for field, price in prices.items())
            ):
                bind.execute(offers.update().where(offers.c.id == row["id"]).values(valid_from=after[0], valid_to=after[1]))
                count += 1
    return count


def _restated_dates() -> tuple[tuple[Any, Any], tuple[Any, Any]]:
    period = next(p for p, _ in _closed_grids() if p["debut"] == RESTATED_PERIOD)
    return (None, _end(PREVIOUS_END)), (_start(period["debut"]), _end(period["fin"]))


def upgrade() -> None:
    if _skipped():
        return
    bind = op.get_bind()
    edf_id = bind.execute(sa.select(providers.c.id).where(providers.c.name == "EDF")).scalar_one_or_none()
    if edf_id is None:
        return

    before, after = _restated_dates()
    # Avant tout ajout : sans date de début, une grille à recaler couvrirait toutes les périodes passées
    restated = _restate(bind, before, after)

    rows = _edf_rows(bind)
    now = datetime.now(UTC)
    added = []
    for period, grid in _closed_grids():
        start, end = _start(period["debut"]), _end(period["fin"])
        if period["debut"] == RESTATED_PERIOD or any(
            (row["offer_type"], row["power_kva"]) == (grid["offer_type"], grid["power_kva"])
            and (row["name"] == NAME or row["offer_type"] == "TEMPO")
            and (row["is_active"] or row["valid_to"] is not None)
            and (row["valid_from"] is None or row["valid_from"] <= start)
            and (row["valid_to"] is None or row["valid_to"] >= end)
            for row in rows
        ):
            continue
        added.append(
            {field: None for field in ALL_PRICES}
            | _prices(grid)
            | {
                "id": _grid_id(period, grid),
                "provider_id": edf_id,
                "name": NAME,
                "offer_type": grid["offer_type"],
                "power_kva": grid["power_kva"],
                "valid_from": start,
                "valid_to": end,
                "price_updated_at": start,
                "is_active": False,
                "created_at": now,
                "updated_at": now,
            }
        )
    if added:
        op.bulk_insert(_offers(), added)
    logger.info("Tarifs réglementés EDF : %d grilles recalées, %d grilles ajoutées", restated, len(added))


def downgrade() -> None:
    if _skipped():
        return
    bind = op.get_bind()
    ids = [_grid_id(period, grid) for period, grid in _closed_grids()]
    # SQLite n'applique pas les clés étrangères : références retirées ici, comme le fait ON DELETE SET NULL
    bind.execute(pdls.update().where(pdls.c.selected_offer_id.in_(ids)).values(selected_offer_id=None))
    bind.execute(contributions.update().where(contributions.c.existing_offer_id.in_(ids)).values(existing_offer_id=None))
    bind.execute(_offers().delete().where(_offers().c.id.in_(ids)))
    before, after = _restated_dates()
    _restate(bind, after, before)
