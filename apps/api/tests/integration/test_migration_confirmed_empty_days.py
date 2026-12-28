"""Migration des jours vides confirmés, sous SQLite et sur PostgreSQL hors ligne."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

API_DIR = Path(__file__).resolve().parents[2]
TABLE = "confirmed_empty_days"


def scripts():
    return ScriptDirectory.from_config(Config(str(API_DIR / "alembic.ini")))


def revision():
    matches = [rev for rev in scripts().walk_revisions() if TABLE in Path(rev.path).read_text(encoding="utf-8")]
    assert matches, "aucune migration ne cree confirmed_empty_days"
    assert len(matches) == 1, "plusieurs migrations mentionnent confirmed_empty_days"
    return matches[0]


def parent(rev):
    assert isinstance(rev.down_revision, str), "la migration doit avoir une seule révision parente"
    return rev.down_revision


def alembic(url, *args):
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=API_DIR,
                          env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True, timeout=120)


def execute(url, *args):
    result = alembic(url, *args)
    assert result.returncode == 0, result.stderr[-3000:]
    return result


def tables(path):
    with sqlite3.connect(path) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_une_seule_tete():
    assert len(scripts().get_heads()) == 1


def test_upgrade_cree_colonnes_et_unicite(tmp_path):
    revision()
    path = tmp_path / "client.db"
    execute(f"sqlite+aiosqlite:///{path}", "upgrade", "head")
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})")}
        assert {"id", "usage_point_id", "data_type", "granularity", "day", "checked_at"} <= columns
        sql = f"INSERT INTO {TABLE} (id, usage_point_id, data_type, granularity, day, checked_at) VALUES (?, ?, ?, ?, ?, ?)"
        conn.execute(sql, ("1", "12345678901234", "consumption", "daily", "2026-01-01", "2026-01-02 00:00:00+00:00"))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, ("2", "12345678901234", "consumption", "daily", "2026-01-01", "2026-01-02 00:00:00+00:00"))


def test_upgrade_idempotent_apres_create_all(tmp_path):
    rev = revision()
    path = tmp_path / "client.db"
    url = f"sqlite+aiosqlite:///{path}"
    # Le bootstrap SQLite de env.py utilise Base.metadata.create_all puis stamp la tête.
    execute(url, "upgrade", "head")
    assert TABLE in tables(path)
    execute(url, "stamp", parent(rev))
    execute(url, "upgrade", rev.revision)
    assert TABLE in tables(path)


def test_downgrade_retire_table_et_conserve_les_autres(tmp_path):
    rev = revision()
    path = tmp_path / "client.db"
    url = f"sqlite+aiosqlite:///{path}"
    execute(url, "upgrade", "head")
    execute(url, "downgrade", rev.revision)
    before = tables(path)
    assert TABLE in before
    execute(url, "downgrade", parent(rev))
    after = tables(path)
    assert TABLE not in after
    assert after == before - {TABLE}


def test_migration_genere_sql_postgresql_hors_ligne():
    rev = revision()
    result = execute("postgresql+asyncpg://user:password@localhost/test", "upgrade",
                     f"{parent(rev)}:{rev.revision}", "--sql")
    assert "CREATE TABLE confirmed_empty_days" in result.stdout
