"""Index de recherche des secrets clients et rejouabilité de la migration de tête."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from src.models import Base

API_DIR = Path(__file__).resolve().parents[2]


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    """Exécuter Alembic sur la base de test."""
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=API_DIR,
        env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True, timeout=120,
    )


def _executer(url, *args):
    """Vérifier le succès d'une commande Alembic."""
    result = _alembic(url, *args)
    assert result.returncode == 0, result.stderr[-2000:]


def test_index_secret_apres_migration(tmp_path):
    """La base migrée possède un index sur le secret ou son empreinte."""
    path = tmp_path / "client.db"
    _executer(f"sqlite+aiosqlite:///{path}", "upgrade", "head")
    with sqlite3.connect(path) as conn:
        indexes = []
        for row in conn.execute("PRAGMA index_list(users)").fetchall():
            nom = row[1].replace('"', '""')
            indexes.append([col[2] for col in conn.execute(f'PRAGMA index_info("{nom}")')])
    assert ["client_secret"] in indexes or ["client_secret_sha256"] in indexes, (
        f"Aucun index sur le secret client ou son empreinte : {indexes}"
    )


def test_index_secret_dans_metadata():
    """Le modèle déclare le même type d'index que la base migrée."""
    indexes = [[col.name for col in index.columns] for index in Base.metadata.tables["users"].indexes]
    assert ["client_secret"] in indexes or ["client_secret_sha256"] in indexes, (
        f"Aucun index sur le secret client ou son empreinte : {sorted(indexes)}"
    )


def test_revision_tete_rejouable_sans_perte_utilisateur(tmp_path):
    """Un aller-retour de la révision de tête conserve les utilisateurs."""
    path = tmp_path / "client.db"
    url = f"sqlite+aiosqlite:///{path}"
    _executer(url, "upgrade", "head")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO users (id, email, hashed_password, client_id, client_secret, "
            "is_active, is_admin, email_verified, debug_mode, admin_data_sharing) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, 1, 0, 0)",
            ("user-test", "user@example.test", "hash-test", "client-test", "secret-test"),
        )
    _executer(url, "downgrade", "-1")
    _executer(url, "upgrade", "head")
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT id, email FROM users").fetchall() == [("user-test", "user@example.test")]
