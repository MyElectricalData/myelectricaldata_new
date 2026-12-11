import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES_ENEDIS_2026 = Path(__file__).parent.parent / "fixtures" / "enedis_2026"


@pytest.fixture
def enedis_fixture():
    """Charge une réponse Enedis capturée en prod (anonymisée) depuis tests/fixtures/enedis_2026."""

    def _load(name: str) -> Any:
        return json.loads((FIXTURES_ENEDIS_2026 / f"{name}.json").read_text())

    return _load


@pytest.fixture(autouse=True)
def _reset_sync_quota_block(monkeypatch: pytest.MonkeyPatch) -> None:
    """Le blocage de quota de la synchro est un état de module : ne pas le laisser fuir d'un test à l'autre."""
    from src.services import sync

    monkeypatch.setattr(sync, "_quota_blocked_until", None)
    # Liste des PDL mémorisée par sync_all (MED-171) : autre état de module
    monkeypatch.setattr(sync, "_pdl_list_cache", None)


@pytest.fixture(autouse=True)
def _reset_enedis_quota() -> Any:
    """Compteurs, pauses et statistiques du plafond horaire Enedis (MED-131) : état de module, vidé à chaque test."""
    from src.services import enedis_quota

    enedis_quota.reset()
    yield
    enedis_quota.reset()


@pytest.fixture(autouse=True)
def _reset_enedis_admission() -> None:
    """Créneaux locaux, places en vol et appels partagés de l'admission Enedis (MED-174) : états de module."""
    from src.services import enedis_admission

    enedis_admission.reset()
    enedis_admission.current_user.set(None)
