"""Avertissements d'un import hors contrôle des jours manquants (MED-328)."""

from typing import Any


def hors_jours(resultat: dict[str, Any]) -> list[str]:
    """Les relevés fictifs d'un test s'arrêtent souvent avant hier : ces jours manquent vraiment, et l'import le dit.

    Un test qui porte sur un AUTRE avertissement compare donc le reste.
    """
    constat = resultat["day_report"]["warnings"]
    return [message for message in resultat["warnings"] if message not in constat]
