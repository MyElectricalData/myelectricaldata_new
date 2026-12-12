#!/bin/bash
set -e

echo "Starting MyElectricalData API..."

# Run database migrations
# Sous verrou PostgreSQL (MED-174) : avec plusieurs pods, une seule migration à la fois (sans effet en SQLite)
echo "Applying database migrations..."
python -m src.services.startup_lock --key 174001 -- alembic upgrade head
echo "Migrations applied successfully"

# Start the application
# If arguments are passed (from docker-compose command), use them
# Otherwise use default (production) settings
echo "Starting uvicorn server..."
if [ $# -gt 0 ]; then
    echo "Using custom command: $@"
    exec "$@"
else
    # MED-216 : UVICORN_WORKERS process par pod (défaut 1). Chaque process a son pool PostgreSQL
    # (DB_POOL_SIZE + DB_MAX_OVERFLOW) : pods x workers x pool doit tenir sous max_connections.
    echo "Using default production settings (workers: ${UVICORN_WORKERS:-1})"
    exec uvicorn src.main:app --host 0.0.0.0 --port 8000 --workers "${UVICORN_WORKERS:-1}"
fi
