"""MED-216 : workers Uvicorn, chart serveur et leader entre processus."""

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.unit.postgres_reel import postgres_url  # noqa: F401

API = Path(__file__).resolve().parents[2]
CHART = API.parents[1] / "helm" / "myelectricaldata-server"


def lancer_entrypoint(tmp_path, workers):
    sortie = tmp_path / "arguments"
    for nom, contenu in (("python", "exit 0"), ("uvicorn", 'printf "%s\\n" "$@" > "$SORTIE_TEST"')):
        script = tmp_path / nom
        script.write_text("#!/bin/sh\n" + contenu + "\n")
        script.chmod(0o755)
    env = os.environ.copy()
    env.update(PATH=f"{tmp_path}:{env['PATH']}", SORTIE_TEST=str(sortie))
    env.pop("UVICORN_WORKERS", None)
    if workers is not None:
        env["UVICORN_WORKERS"] = str(workers)
    subprocess.run(["/bin/bash", str(API / "entrypoint.sh")], env=env, check=True, capture_output=True, timeout=10)
    return sortie.read_text().splitlines()


def test_entrypoint_transmet_trois_workers(tmp_path):
    """RED : UVICORN_WORKERS=3 lance Uvicorn avec trois workers."""
    arguments = lancer_entrypoint(tmp_path, 3)
    assert "--workers" in arguments
    assert arguments[arguments.index("--workers") + 1] == "3"


def test_entrypoint_sans_variable_reste_monoprocessus(tmp_path):
    """GARDE : sans variable, Uvicorn conserve un seul worker."""
    arguments = lancer_entrypoint(tmp_path, None)
    assert "--workers" not in arguments or arguments[arguments.index("--workers") + 1] == "1"


def test_values_expose_workers_et_pool_par_defaut():
    """RED : les valeurs du chart déclarent un worker et des réglages de pool vides."""
    backend = yaml.safe_load((CHART / "values.yaml").read_text())["backend"]
    assert backend.get("workers") == 1
    assert backend["dbPool"]["size"] in (None, "")
    assert backend["dbPool"]["maxOverflow"] in (None, "")


def test_chart_transmet_workers_et_pool():
    """RED : le déploiement Helm transmet les trois valeurs au conteneur backend."""
    helm = shutil.which("helm")
    if not helm:
        pytest.skip("helm indisponible")
    resultat = subprocess.run([helm, "template", "med216", str(CHART), "--set", "backend.workers=3,backend.dbPool.size=8,backend.dbPool.maxOverflow=14"], check=True, capture_output=True, text=True, timeout=30)
    documents = list(yaml.safe_load_all(resultat.stdout))
    deploiements = [doc for doc in documents if doc and doc.get("kind") == "Deployment" and "backend" in doc["metadata"]["name"]]
    assert len(deploiements) == 1
    conteneurs = deploiements[0]["spec"]["template"]["spec"]["containers"]
    envs = [{e["name"]: str(e.get("value")) for e in c.get("env", [])} for c in conteneurs]
    assert any(all(env.get(k) == v for k, v in {"UVICORN_WORKERS": "3", "DB_POOL_SIZE": "8", "DB_MAX_OVERFLOW": "14"}.items()) for env in envs)


async def test_un_seul_leader_parmi_trois_processus(postgres_url):
    """GARDE : trois processus simultanés ne peuvent élire qu'un seul leader PostgreSQL."""
    programme = '''
import asyncio, sys
from src.services.startup_lock import LeaderElection, SCHEDULER_LEADER_KEY
async def main():
    leader = LeaderElection(sys.argv[1], SCHEDULER_LEADER_KEY)
    try:
        print("RESULTAT=" + str(int(await leader.try_acquire())), flush=True)
        await asyncio.to_thread(sys.stdin.readline)
    finally:
        await leader.release()
asyncio.run(main())
'''
    processus = []
    try:
        for _ in range(3):
            processus.append(await asyncio.create_subprocess_exec(sys.executable, "-c", programme, postgres_url, cwd=str(API), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE))
        lignes = await asyncio.wait_for(asyncio.gather(*(p.stdout.readline() for p in processus)), timeout=20)
        assert sorted(ligne.decode().strip() for ligne in lignes) == ["RESULTAT=0", "RESULTAT=0", "RESULTAT=1"]
    finally:
        for p in processus:
            if p.returncode is None:
                p.stdin.write(b"fin\n")
                await p.stdin.drain()
        await asyncio.wait_for(asyncio.gather(*(p.communicate() for p in processus)), timeout=10)


def test_chart_transmet_un_depassement_nul():
    """GARDE (revue croisée) : maxOverflow=0 est rendu (0 est faux pour Helm), pas remplacé par le défaut 20."""
    helm = shutil.which("helm")
    if not helm:
        pytest.skip("helm indisponible")
    sortie = subprocess.run([helm, "template", "med216", str(CHART), "--set", "backend.dbPool.size=8,backend.dbPool.maxOverflow=0"], check=True, capture_output=True, text=True, timeout=30).stdout
    deploiement = next(d for d in yaml.safe_load_all(sortie) if d and d.get("kind") == "Deployment" and "backend" in d["metadata"]["name"])
    env = {e["name"]: str(e.get("value")) for c in deploiement["spec"]["template"]["spec"]["containers"] for e in c.get("env", [])}
    assert env.get("DB_MAX_OVERFLOW") == "0" and env.get("DB_POOL_SIZE") == "8"
