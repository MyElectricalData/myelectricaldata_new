"""Contrat de la migration additive des versions clients."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from alembic.config import Config
from alembic.script import ScriptDirectory

API = Path(__file__).resolve().parents[2]
TABLE = 'user_client_versions'

def scripts():
    return ScriptDirectory.from_config(Config(str(API / 'alembic.ini')))

def revision():
    matches = [r for r in scripts().walk_revisions() if TABLE in Path(r.path).read_text(encoding='utf-8')]
    assert len(matches) == 1, 'une migration doit créer user_client_versions'
    return matches[0]

def commande(url, *args):
    result = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=API, env={**os.environ, 'DATABASE_URL':url}, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-3000:]

def tables(path):
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

def test_une_tete():
    assert len(scripts().get_heads()) == 1

def test_revision_descend_de_la_tete_initiale():
    rev = revision()
    assert 'e6a2c8f4b1d7' in {r.revision for r in scripts().iterate_revisions(rev.revision, 'base')}
    assert rev.revision != 'e6a2c8f4b1d7'

def test_upgrade_downgrade_preserve_autres_tables(tmp_path):
    rev = revision()
    path = tmp_path / 'test.db'
    url = f'sqlite+aiosqlite:///{path}'
    commande(url, 'upgrade', 'head')
    avant = tables(path)
    assert TABLE in avant
    commande(url, 'downgrade', rev.down_revision)
    apres = tables(path)
    assert TABLE not in apres
    # Une base SQLite vide naît à la tête (create_all + stamp heads, alembic/env.py) : le downgrade
    # défait aussi les migrations postérieures, dont les tables partent légitimement.
    posterieures = {'client_version_daily', 'announcements', 'ejp_days'}
    assert avant - {TABLE} - posterieures <= apres
