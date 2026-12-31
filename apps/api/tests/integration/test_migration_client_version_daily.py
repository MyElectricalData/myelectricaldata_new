"""MED-249 lot 3 : migration additive de l'historique quotidien des versions de clients."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

API = Path(__file__).resolve().parents[2]
TABLE = "client_version_daily"


def scripts():
    return ScriptDirectory.from_config(Config(str(API / "alembic.ini")))


def revision():
    matches = [r for r in scripts().walk_revisions() if TABLE in Path(r.path).read_text(encoding="utf-8")]
    assert len(matches) == 1, "une migration doit créer client_version_daily"
    return matches[0]


def commande(url, *args):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=API, env={**os.environ, "DATABASE_URL": url},
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-3000:]


def tables(path):
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_une_tete_et_parent():
    heads = scripts().get_heads()
    assert len(heads) == 1
    rev = revision()
    assert rev.down_revision == "f7b3d9e1a5c2"
    # La tête change à chaque nouvelle migration : seule compte sa filiation.
    assert rev.revision in {r.revision for r in scripts().iterate_revisions(heads[0], "base")}


def test_upgrade_downgrade_upgrade(tmp_path):
    rev = revision()
    path = tmp_path / "test.db"
    url = f"sqlite+aiosqlite:///{path}"
    commande(url, "upgrade", "head")
    avant = tables(path)
    assert TABLE in avant
    commande(url, "downgrade", rev.down_revision)
    apres = tables(path)
    # Le downgrade défait aussi les migrations postérieures, dont les tables partent légitimement (MED-317)
    posterieures = {"announcements", "ejp_days"}
    assert TABLE not in apres and avant - {TABLE} - posterieures <= apres
    commande(url, "upgrade", "head")
    assert TABLE in tables(path)
