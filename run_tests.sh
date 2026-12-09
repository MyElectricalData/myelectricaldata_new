#!/usr/bin/env bash
# Lance la suite de tests unitaires de l'API dans le conteneur backend.
# Les montages sont nécessaires : sans eux, le conteneur lit les copies
# figées dans l'image (anciens tests, ancien pyproject.toml, ancien uv.lock).
set -e
cd "$(dirname "$0")"

docker compose run --rm \
  -v "$PWD/apps/api/src:/app/src:ro" \
  -v "$PWD/apps/api/tests:/app/tests:ro" \
  -v "$PWD/apps/api/scripts:/app/scripts:ro" \
  -v "$PWD/apps/api/pyproject.toml:/app/pyproject.toml:ro" \
  -v "$PWD/apps/api/uv.lock:/app/uv.lock:ro" \
  backend sh -c "pip install -q pytest pytest-asyncio && python -m pytest ${*:-tests/unit} -q -p no:warnings" 2>&1 | tail -15
