"""MED-216 : réduction des logs envoyés à Valkey."""

import logging
import queue
from types import SimpleNamespace

import pytest

from src.logging_config import RedisLogHandler


@pytest.fixture
def handler(monkeypatch):
    monkeypatch.setattr("threading.Thread.start", lambda self: None)
    instance = RedisLogHandler(SimpleNamespace(redis_client=object()), "redis://localhost")
    yield instance
    instance.close()


def enregistrer(handler, nom, niveau):
    record = logging.LogRecord(nom, niveau, __file__, 1, "message de test", (), None)
    handler.emit(record)


@pytest.mark.parametrize("nom,niveau", [("src.application", logging.INFO), ("uvicorn.access", logging.WARNING)], ids=["info-applicatif", "access-warning"])
def test_logs_exclus_de_valkey(handler, nom, niveau):
    """RED : INFO et les accès Uvicorn ne sont pas envoyés à Valkey."""
    enregistrer(handler, nom, niveau)
    assert handler._queue.empty()


@pytest.mark.parametrize("niveau", [logging.WARNING, logging.ERROR], ids=["warning", "error"])
def test_logs_importants_conserves_dans_valkey(handler, niveau):
    """GARDE : les avertissements et erreurs applicatifs restent dans la file Valkey."""
    enregistrer(handler, "src.application", niveau)
    assert handler._queue.get_nowait()[0] == logging.getLevelName(niveau)
    with pytest.raises(queue.Empty):
        handler._queue.get_nowait()
