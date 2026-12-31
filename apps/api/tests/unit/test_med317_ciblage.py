"""MED-317, ciblage des versions et stockage des annonces."""

from datetime import UTC, datetime, timedelta, timezone
from importlib import import_module

import pytest
from sqlalchemy import Boolean, Integer, insert, select
from sqlalchemy.ext.asyncio import create_async_engine

from src import models
from src.models.base import TZDateTime


@pytest.mark.parametrize(
    "version,avant,attendu",
    [
        ("unknown", None, True),
        ("", None, True),
        ("unknown", "", True),
        ("", "", True),
        ("2.90", None, True),
        ("1.0", "0.9", True),
        ("1.0", "1.0", True),
        ("1.0.0", "1.0", False),
        ("unknown", "2.70", False),
        ("", "2.70", False),
        ("dev", "2.70", False),
        ("2.9.0", "2.50", True),
        ("2.50", "2.9.0", False),
        ("2.70", "2.70", False),
        ("2.70", "2.70.0", False),
        ("2.70.0", "2.70", False),
        ("2.70", "2.70.1", True),
        ("2.70.1", "2.70", False),
        ("2.70.0rc1", "2.70.0", False),
        ("2.70.0-dev", "2.70", False),
        ("2.70.0rc1", "2.70.1", True),
        ("2.70.0-dev", "2.71", True),
    ],
)
def test_ciblage(version, avant, attendu):
    service = import_module("src.services.announcements")
    assert service.is_version_targeted(version, avant) is attendu


async def test_modele_et_relecture_sqlite():
    """Deux identifiants générés, révision initiale et conservation des instants avec fuseau."""
    modele = import_module("src.models.announcement").Announcement
    assert models.Announcement is modele
    table = modele.__table__
    assert table.name == "announcements"
    assert table.c.id.primary_key and isinstance(table.c.id.type, Integer)
    assert isinstance(table.c.active.type, Boolean)
    assert isinstance(table.c.revision.type, Integer)
    for champ in ("starts_at", "ends_at"):
        assert isinstance(table.c[champ].type, TZDateTime)

    debut = datetime(2026, 12, 30, 12, tzinfo=timezone(timedelta(hours=2)))
    fin = debut + timedelta(days=1)
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with moteur.begin() as conn:
            await conn.run_sync(table.create)
            message = dict(title="Maintenance", body="Ce soir", severity="info", active=True)
            await conn.execute(insert(table).values(**message))
            await conn.execute(insert(table).values(**message, starts_at=debut, ends_at=fin))
            lignes = (await conn.execute(select(table))).mappings().all()
        assert len(lignes) == len({ligne.id for ligne in lignes}) == 2
        for ligne in lignes:
            assert type(ligne.id) is int and ligne.revision == 1
            assert ligne.created_at and ligne.updated_at
            assert ligne.link is ligne.before_version is None
            assert {cle: ligne[cle] for cle in message} == message
        assert {(r.starts_at, r.ends_at) for r in lignes} == {
            (None, None), (debut.astimezone(UTC), fin.astimezone(UTC))
        }
    finally:
        await moteur.dispose()
