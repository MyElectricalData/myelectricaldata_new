"""Fixture PostgreSQL isolée, ou saut si Docker et l'image locale sont indisponibles."""

import asyncio
import shutil
import socket
import subprocess
import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.fixture(scope="module")
def postgres_url():
    """Démarre PostgreSQL et attend une connexion SQLAlchemy effective."""
    if not shutil.which("docker"):
        pytest.skip("docker/postgres indisponible")
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
    except OSError:
        pytest.skip("docker/postgres indisponible")
    nom = f"med174-postgres-{uuid.uuid4().hex}"
    url = f"postgresql+asyncpg://postgres:test@127.0.0.1:{port}/postgres"
    try:
        lance = subprocess.run(["docker", "run", "-d", "--rm", "--pull=never", "--name", nom, "-e", "POSTGRES_PASSWORD=test", "-p", f"127.0.0.1:{port}:5432", "postgres:16-alpine"], capture_output=True, timeout=15)
        if lance.returncode:
            pytest.skip("docker/postgres indisponible")
        async def ping():
            engine = create_async_engine(url, connect_args={"timeout": 0.3})
            try:
                async with engine.connect() as conn:
                    await conn.execute(text("SELECT 1"))
            finally:
                await engine.dispose()
        limite = time.monotonic() + 15
        while time.monotonic() < limite:
            try:
                asyncio.run(ping())
                break
            except Exception:
                time.sleep(0.1)
        else:
            pytest.skip("docker/postgres indisponible")
        yield url
    except (OSError, subprocess.SubprocessError):
        pytest.skip("docker/postgres indisponible")
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", nom], capture_output=True, timeout=15, check=False)
