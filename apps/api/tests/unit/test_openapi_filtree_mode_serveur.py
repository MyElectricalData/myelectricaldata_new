"""Les tests de la spec filtrée exigent le mode serveur (MED-163).

Les routeurs d'administration ne sont montés que si `SERVER_MODE=true` AU CHARGEMENT de `src.main`,
alors que le reste de la suite tourne en mode client (défaut). Sans ce relais, un `pytest` ordinaire
IGNORERAIT les deux fichiers de MED-163 et la garde passerait sans rien prouver : on les rejoue donc dans
un sous-processus en mode serveur, et leur échec fait échouer ce test.

Lancement direct (même résultat) :
    SERVER_MODE=true DEBUG=true python -m pytest tests/unit/test_openapi_filtree_profils.py \
        tests/unit/test_gardes_en_dependance.py
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.config import settings

API_DIR = Path(__file__).resolve().parents[2]
FICHIERS = ("tests/unit/test_openapi_filtree_profils.py", "tests/unit/test_gardes_en_dependance.py")

pytestmark = pytest.mark.skipif(settings.SERVER_MODE, reason="déjà en mode serveur : les fichiers tournent en direct")


def test_spec_filtree_rejouee_en_mode_serveur() -> None:
    env = {**os.environ, "SERVER_MODE": "true", "DEBUG": "true"}
    termine = subprocess.run(
        [sys.executable, "-m", "pytest", *FICHIERS, "-q", "--tb=short", "-p", "no:cacheprovider"],
        cwd=API_DIR, env=env, capture_output=True, text=True, timeout=600,
    )
    assert termine.returncode == 0, termine.stdout[-4000:] + termine.stderr[-1000:]
    assert " skipped" not in termine.stdout.splitlines()[-1], "tests ignorés : la preuve n'a pas eu lieu"
