"""Migration MED-38 : colonne users.analysis_period (période d'analyse du client local).

La migration qui ajoute la colonne est retrouvée par son contenu (elle n'est plus la tête depuis MED-191) ;
sa révision parente est calculée au lieu d'être codée en dur, pour survivre au recalage de down_revision
exigé avant la fusion (jamais deux têtes).
Une base SQLite neuve est amorcée par create_all puis stamp : seule une base déjà en service rejoue la
révision, d'où le retrait de la colonne puis la repose de la révision parente.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[2]
COLUMN = "analysis_period"


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=API_DIR, env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True, timeout=120,
    )


def _parent_of_migration() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(API_DIR / "alembic.ini")))
    assert len(script.get_heads()) == 1, "jamais deux têtes"
    matches = [rev for rev in script.walk_revisions() if COLUMN in Path(rev.path).read_text(encoding="utf-8")]
    assert len(matches) == 1, "une seule migration doit porter users.analysis_period"
    parent = matches[0].down_revision
    assert isinstance(parent, str), "la migration doit avoir UNE révision parente"
    return parent


def _user_columns(path: Path) -> dict[str, tuple]:
    with sqlite3.connect(path) as conn:
        return {r[1]: r for r in conn.execute("PRAGMA table_info(users)")}


def _base_avant_migration(tmp_path: Path) -> tuple[str, Path]:
    path = tmp_path / "client.db"
    url = f"sqlite+aiosqlite:///{path}"
    assert _alembic(url, "upgrade", "head").returncode == 0
    with sqlite3.connect(path) as conn:
        if COLUMN in {r[1] for r in conn.execute("PRAGMA table_info(users)")}:
            conn.execute(f"ALTER TABLE users DROP COLUMN {COLUMN}")
        conn.execute("INSERT INTO users (id, email, hashed_password, client_id, client_secret, is_active, is_admin, email_verified, debug_mode, admin_data_sharing) "
                     "VALUES ('u1', 'a@b.c', 'x', 'cid', 'cs', 1, 1, 1, 0, 0)")
        conn.execute("UPDATE alembic_version SET version_num = ?", (_parent_of_migration(),))
    assert COLUMN not in _user_columns(path)
    return url, path


def test_upgrade_ajoute_la_colonne_nullable_sans_perte(tmp_path):
    url, path = _base_avant_migration(tmp_path)

    result = _alembic(url, "upgrade", "head")
    assert result.returncode == 0, result.stderr[-2000:]

    columns = _user_columns(path)
    assert COLUMN in columns, "colonne users.analysis_period absente après upgrade head"
    assert columns[COLUMN][3] == 0, "la colonne doit être nullable (NULL = année civile)"
    with sqlite3.connect(path) as conn:
        assert conn.execute(f"SELECT email, {COLUMN} FROM users").fetchall() == [("a@b.c", None)]


def test_upgrade_idempotent_quand_la_colonne_existe_deja(tmp_path):
    url, path = _base_avant_migration(tmp_path)
    assert _alembic(url, "upgrade", "head").returncode == 0
    assert COLUMN in _user_columns(path)

    # base amorcée par create_all (colonne déjà là) puis stampée à la révision parente : la migration ne doit pas planter
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE alembic_version SET version_num = ?", (_parent_of_migration(),))
    result = _alembic(url, "upgrade", "head")

    assert result.returncode == 0, result.stderr[-2000:]
    assert COLUMN in _user_columns(path)


def test_downgrade_retire_la_colonne_et_garde_les_comptes(tmp_path):
    url, path = _base_avant_migration(tmp_path)
    assert _alembic(url, "upgrade", "head").returncode == 0
    with sqlite3.connect(path) as conn:
        conn.execute(f"UPDATE users SET {COLUMN} = '{{\"preset\": \"calendar\", \"custom_date\": null}}'")

    result = _alembic(url, "downgrade", _parent_of_migration())

    assert result.returncode == 0, result.stderr[-2000:]
    assert COLUMN not in _user_columns(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT email FROM users").fetchall() == [("a@b.c",)]
    assert _alembic(url, "upgrade", "head").returncode == 0
    assert COLUMN in _user_columns(path)
