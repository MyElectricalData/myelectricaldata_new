"""Fixture Valkey isolée, ou saut si Docker et l'image locale sont indisponibles."""

import asyncio
import shutil
import socket
import subprocess
import time
import uuid

import pytest
import redis.asyncio as redis


@pytest.fixture(scope="module")
def valkey_url():
    """Démarre Valkey local et attend une réponse PING réelle."""
    if not shutil.which("docker"):
        pytest.skip("docker/valkey indisponible")
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
    except OSError:
        pytest.skip("docker/valkey indisponible")
    nom = f"med174-valkey-{uuid.uuid4().hex}"
    url = f"redis://127.0.0.1:{port}/0"
    try:
        lance = subprocess.run(["docker", "run", "-d", "--rm", "--pull=never", "--name", nom, "-p", f"127.0.0.1:{port}:6379", "valkey/valkey:8-alpine"], capture_output=True, timeout=15)
        if lance.returncode:
            pytest.skip("docker/valkey indisponible")
        async def ping():
            client = redis.from_url(url, socket_connect_timeout=0.2, socket_timeout=0.2)
            try:
                return await client.ping()
            finally:
                await client.aclose()
        limite = time.monotonic() + 10
        while time.monotonic() < limite:
            try:
                if asyncio.run(ping()):
                    break
            except Exception:
                time.sleep(0.1)
        else:
            pytest.skip("docker/valkey indisponible")
        yield url
    except (OSError, subprocess.SubprocessError):
        pytest.skip("docker/valkey indisponible")
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", nom], capture_output=True, timeout=15, check=False)
