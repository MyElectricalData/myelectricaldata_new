"""MED-164 : sans DEBUG_SQL, SQLAlchemy ne fabrique plus de LogRecord par requête ni par ligne.

py-spy sur la prod (rafale zen-flex du 05/12 11:45) : le logger « sqlalchemy » était réglé à DEBUG,
SQLAlchemy créait donc un enregistrement par requête (et par ligne de résultat) que les filtres des
handlers jetaient ensuite, environ 6 % du temps actif de la boucle.
"""

import logging

import pytest

from src import logging_config


@pytest.fixture
def journalisation(monkeypatch, tmp_path):
    monkeypatch.setattr(logging_config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(logging_config, "LOG_FILE", tmp_path / "app.log")
    racine = logging.getLogger()
    avant = (racine.level, list(racine.handlers))
    noms = ("sqlalchemy", "sqlalchemy.engine", "src")
    niveaux = {nom: logging.getLogger(nom).level for nom in noms}
    yield
    for handler in racine.handlers:
        if handler not in avant[1]:
            handler.close()
    racine.setLevel(avant[0])
    racine.handlers[:] = avant[1]
    for nom, niveau in niveaux.items():
        logging.getLogger(nom).setLevel(niveau)


def test_sans_debug_sql_sqlalchemy_ne_journalise_ni_requete_ni_ligne(journalisation):
    logging_config.setup_logging(debug_sql=False)
    moteur = logging.getLogger("sqlalchemy.engine.Engine")
    assert not moteur.isEnabledFor(logging.INFO), "chaque requête SQL fabriquerait un LogRecord"
    assert not moteur.isEnabledFor(logging.DEBUG), "chaque ligne de résultat fabriquerait un LogRecord"
    assert logging.getLogger("sqlalchemy.pool").isEnabledFor(logging.WARNING)


def test_avec_debug_sql_les_requetes_restent_visibles(journalisation):
    logging_config.setup_logging(debug_sql=True)
    assert logging.getLogger("sqlalchemy.engine.Engine").isEnabledFor(logging.INFO)


def test_les_logs_de_l_application_ne_changent_pas(journalisation):
    logging_config.setup_logging(debug_sql=False)
    assert logging.getLogger("src.routers.zen_flex").isEnabledFor(logging.DEBUG)
