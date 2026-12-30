"""MED-317, ajout réversible des annonces sur une passerelle existante."""

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, insert, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from src.models import Base, User
from tests.unit.postgres_reel import postgres_url  # noqa: F401

API = Path(__file__).resolve().parents[2]
PARENT = "c5e8a2d7f1b4"


def scripts():
    config = Config(str(API / "alembic.ini"))
    config.set_main_option("script_location", str(API / "alembic"))
    return ScriptDirectory.from_config(config)


def migration_annonces():
    """Retrouvée par la table qu'elle crée : les migrations suivantes du projet ne doivent pas casser ce test."""
    trouvees = [r for r in scripts().walk_revisions() if '"announcements"' in Path(r.path).read_text("utf-8")]
    assert len(trouvees) == 1, f"Une migration créant announcements attendue, {len(trouvees)} trouvée(s)"
    return trouvees[0]


def test_une_seule_tete_et_parent_attendu():
    assert len(scripts().get_heads()) == 1
    assert migration_annonces().down_revision == PARENT


def alembic(url, action, cible):
    env = dict(os.environ, DATABASE_URL=url, SERVER_MODE="true", SECRET_KEY="7c21484ac5a6495abb6474bfceb0a4ad")
    resultat = subprocess.run([sys.executable, "-m", "alembic", action, cible], cwd=API,
                              env=env, capture_output=True, text=True, timeout=120)
    assert resultat.returncode == 0, resultat.stderr[-4000:]


@pytest.fixture(params=["sqlite", "postgresql"])
def url_base(request, tmp_path):
    if request.param == "sqlite":
        return f"sqlite+aiosqlite:///{tmp_path / 'passerelle.db'}"
    return request.getfixturevalue("postgres_url")


async def etat(moteur):
    async with moteur.connect() as conn:
        tables = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
        compte = (await conn.execute(select(User.__table__))).mappings().one()
        revision = await conn.scalar(text("SELECT version_num FROM alembic_version"))
        return tables, dict(compte), revision


async def test_aller_retour_sans_perte(url_base):
    moteur = create_async_engine(url_base)
    try:
        if moteur.dialect.name == "sqlite":
            # À vide, env.py créerait déjà la table et marquerait la tête, même pour upgrade PARENT.
            anciennes = [t for t in Base.metadata.sorted_tables if t.name != "announcements"]
            async with moteur.begin() as conn:
                await conn.run_sync(Base.metadata.create_all, tables=anciennes)
                await conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
                await conn.execute(text("INSERT INTO alembic_version VALUES (:rev)"), {"rev": PARENT})
        else:
            alembic(url_base, "upgrade", PARENT)
        async with moteur.begin() as conn:
            await conn.execute(insert(User).values(id=str(uuid4()), email="med317@example.test",
                                                   hashed_password="hachage", client_id="med317", client_secret="secret"))
        tables, compte, revision = await etat(moteur)
        assert revision == PARENT and "announcements" not in tables

        alembic(url_base, "upgrade", migration_annonces().revision)
        apres, conserve, tete = await etat(moteur)
        assert apres == tables | {"announcements"}
        assert conserve == compte and tete != PARENT
        async with moteur.connect() as conn:
            if moteur.dialect.name == "sqlite":  # sans AUTOINCREMENT, un identifiant supprimé est redonné
                ddl = await conn.scalar(text("SELECT sql FROM sqlite_master WHERE name = 'announcements'"))
                assert "AUTOINCREMENT" in ddl
            colonnes = await conn.run_sync(lambda c: inspect(c).get_columns("announcements"))
            assert {c["name"] for c in colonnes} == {
                "id", "title", "body", "severity", "link", "before_version", "starts_at", "ends_at",
                "active", "revision", "created_at", "updated_at",
            }

        alembic(url_base, "downgrade", PARENT)
        assert await etat(moteur) == (tables, compte, PARENT)
    finally:
        await moteur.dispose()
