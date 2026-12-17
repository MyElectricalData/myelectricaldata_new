"""Rapport de debug (MED-251) : contenu, bornes et route GET /debug/report (mode client seul).

Le rapport part dans une issue GitHub publique : chaque test qui construit un rapport y plante
un secret et vérifie qu'il n'en ressort nulle part, ni dans les sections, ni dans le texte.
"""

import json
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models.client_mode import DataGranularity, ExportConfig, ExportType, SyncStatus, SyncStatusType
from src.models.database import get_db
from src.services.debug_report import (
    build_report,
    export_summary,
    read_log_tail,
    recent_problems,
)

PDL = "01220001239129"
SECRETS = ["mqtt-pass-ZZ1", "ha-token-ZZ2", "vm-pass-ZZ3", "leak-client-secret-ZZ4", "util-ZZ5"]

ERREUR = "2026-12-16 09:12:03 -   ERROR   - src.services.sync - Échec de la synchro"
ALERTE = "2026-12-16 09:13:00 -  WARNING  - src.adapters.myelectricaldata - Quota atteint"
INFO = "2026-12-16 09:14:00 -   INFO    - src.services.sync - Synchro terminée"


def ligne(niveau: str, n: int, message: str = "message") -> str:
    return f"2026-12-16 10:{n // 60:02d}:{n % 60:02d} - {niveau:^10} - src.module - {message} {n}"


class TestReadLogTail:
    def test_fichier_absent(self, tmp_path):
        assert read_log_tail(tmp_path / "absent.log") == []

    def test_fichier_vide(self, tmp_path):
        vide = tmp_path / "app.log"
        vide.write_text("")
        assert read_log_tail(vide) == []

    def test_petit_fichier_lu_en_entier(self, tmp_path):
        journal = tmp_path / "app.log"
        journal.write_text(f"{ERREUR}\n{INFO}\n", encoding="utf-8")
        assert read_log_tail(journal) == [ERREUR, INFO]

    def test_gros_fichier_ne_lit_que_la_fin_et_jamais_une_ligne_coupee(self, tmp_path):
        journal = tmp_path / "app.log"
        lignes = [ligne("INFO", n, "x" * 80) for n in range(20000)]  # ~2 Mo
        journal.write_text("\n".join(lignes) + "\n", encoding="utf-8")

        lu = read_log_tail(journal, max_bytes=50_000)

        assert 0 < len(lu) < 1000
        assert lu[-1] == lignes[-1]
        assert all(entree in set(lignes[-1000:]) for entree in lu), "une ligne coupée par la borne a été rendue"
        assert sum(len(entree) + 1 for entree in lu) <= 50_000

    def test_octets_invalides_ne_font_pas_planter(self, tmp_path):
        journal = tmp_path / "app.log"
        journal.write_bytes(b"\xff\xfe" + ERREUR.encode() + b"\n")
        assert any("Échec de la synchro" in entree for entree in read_log_tail(journal))


class TestRecentProblems:
    def test_ne_garde_que_erreurs_et_avertissements(self):
        sortie = recent_problems([INFO, ERREUR, ligne("DEBUG", 1), ALERTE, ligne("CRITICAL", 2)])
        assert [entree.split(" - ")[1].strip() for entree in sortie] == ["ERROR", "WARNING", "CRITICAL"]

    def test_garde_la_trace_qui_suit_une_erreur_mais_pas_celle_d_un_info(self):
        lignes = [
            INFO,
            "Traceback (most recent call last):",  # rattachée à un INFO : écartée
            ERREUR,
            "Traceback (most recent call last):",
            '  File "/app/src/services/sync.py", line 10, in run',
            "ValueError: boom",
            ligne("INFO", 3),
        ]
        sortie = recent_problems(lignes)
        assert sortie == [ERREUR, "Traceback (most recent call last):", '  File "/app/src/services/sync.py", line 10, in run', "ValueError: boom"]

    def test_borne_au_plus_recent(self):
        lignes = [ligne("ERROR", n) for n in range(100)]
        sortie = recent_problems(lignes, limit=10)
        assert len(sortie) == 10
        assert sortie[-1] == lignes[-1]
        assert sortie[0] == lignes[90]

    def test_borne_aussi_les_traces_tres_longues(self):
        lignes = [ERREUR] + [f'  File "/app/x.py", line {n}' for n in range(500)]
        assert len(recent_problems(lignes, limit=40)) <= 40

    def test_masque_les_secrets_et_pdl(self):
        sortie = recent_problems([ligne("ERROR", 1, f"401 client_secret=leak-client-secret-ZZ4 PDL {PDL}")])
        texte = "\n".join(sortie)
        assert "leak-client-secret-ZZ4" not in texte
        assert PDL not in texte
        assert "0122…9129" in texte

    def test_masque_avant_de_tronquer_une_ligne_tres_longue(self):
        # un secret à cheval sur la borne de troncature ne doit pas rester à moitié lisible
        secret = "SECRET-A-CHEVAL-ZZ"
        longue = ligne("ERROR", 1, "x" * 980 + f" mot de passe {secret} fin")
        texte = "\n".join(recent_problems([longue], extra_secrets=[secret]))
        assert secret not in texte
        assert "SECRET-A" not in texte

    def test_rien_a_signaler(self):
        assert recent_problems([INFO, ligne("DEBUG", 1)]) == []
        assert recent_problems([]) == []


def export(type_, name, config, enabled=True):
    return SimpleNamespace(name=name, export_type=type_, is_enabled=enabled, config=config, usage_point_ids=None)


class TestExportSummary:
    def test_ni_mot_de_passe_ni_jeton_ni_identifiant(self):
        exports = [
            export(ExportType.HOME_ASSISTANT, "Maison", {
                "mqtt_broker": "mosquitto.local", "mqtt_port": 1883, "mqtt_username": "util-ZZ5",
                "mqtt_password": "mqtt-pass-ZZ1", "ha_url": "https://ha.local:8123", "ha_token": "ha-token-ZZ2",
                "entity_prefix": "linky",
            }),
            export(ExportType.VICTORIAMETRICS, "Metrics", {
                "url": "https://util-ZZ5:vm-pass-ZZ3@vm.local:8428", "database": "med", "password": "vm-pass-ZZ3",
            }, enabled=False),
        ]

        resume = export_summary(exports)
        texte = json.dumps(resume)

        for secret in SECRETS:
            assert secret not in texte
        assert [(e["type"], e["name"], e["enabled"]) for e in resume] == [
            ("home_assistant", "Maison", True), ("victoriametrics", "Metrics", False),
        ]
        # les hôtes aident au diagnostic, sans identifiants
        assert "mosquitto.local" in texte and "vm.local" in texte

    def test_aucun_export(self):
        assert export_summary([]) == []

    def test_config_vide_ou_inattendue(self):
        resume = export_summary([export(ExportType.MQTT, "Brut", {}), export(ExportType.MQTT, "Nul", None)])
        assert [e["name"] for e in resume] == ["Brut", "Nul"]


MAINTENANT = datetime(2026, 12, 16, 9, 30, tzinfo=UTC)


def rapport(**kw):
    base = dict(
        version="2.11.0",
        environment={"mode": "client", "python": "3.12.3", "database": "sqlite", "timezone": "Europe/Paris"},
        sync_statuses=[{
            "usage_point_id": PDL,
            "sync_types": {
                "consumption_daily": {
                    "status": "failed", "last_sync_at": "2026-12-16T05:00:00+00:00", "next_sync_at": None,
                    "oldest_data_date": "2025-01-01", "newest_data_date": "2026-12-12", "total_records": 700,
                    "error_message": "401 client_secret=leak-client-secret-ZZ4",
                },
            },
        }],
        last_scheduled_sync={"success": False, "error": f"PDL {PDL} : timeout", "finished_at": "2026-12-16T05:00:07+00:00"},
        exports=[{"type": "mqtt", "name": "Maison", "enabled": True, "hosts": ["mosquitto.local:1883"]}],
        problems=[ERREUR, ALERTE],
        generated_at=MAINTENANT,
    )
    base.update(kw)
    return build_report(**base)


class TestBuildReport:
    def test_sections_et_texte(self):
        r = rapport()
        for cle in ("generated_at", "versions", "environment", "sync", "exports", "problems", "text"):
            assert cle in r
        assert r["versions"]["app"] == "2.11.0"
        assert "2.11.0" in r["text"]
        assert "sqlite" in r["text"]
        assert "Échec de la synchro" in r["text"]
        assert "Quota atteint" in r["text"]

    def test_aucun_secret_ni_pdl_en_clair_dans_aucune_section(self):
        r = rapport()
        texte = json.dumps(r, default=str) + r["text"]
        assert "leak-client-secret-ZZ4" not in texte
        assert PDL not in texte
        assert "0122…9129" in r["text"]

    def test_etat_des_synchros_et_dernier_passage_du_planificateur(self):
        texte = rapport()["text"]
        assert "failed" in texte
        assert "2026-12-12" in texte  # dernière donnée reçue
        assert "timeout" in texte  # erreur du planificateur

    def test_sans_pdl_ni_erreur(self):
        r = rapport(sync_statuses=[], last_scheduled_sync=None, exports=[], problems=[])
        assert r["sync"] == [] or r["sync"]["pdls"] == []
        assert r["text"].strip()  # un texte lisible, pas une chaîne vide
        assert "None" not in r["text"] or "aucun" in r["text"].lower()

    def test_texte_reste_dans_une_taille_collable(self):
        gros = [ligne("ERROR", n, "y" * 300) for n in range(500)]
        assert len(rapport(problems=gros[:40])["text"]) < 60_000


# --- Route GET /debug/report -------------------------------------------------------------------


@pytest.fixture
async def client(tmp_path, monkeypatch) -> AsyncIterator[httpx.AsyncClient]:
    from src.config import settings
    from src.routers import debug as debug_router
    from src.scheduler import scheduler

    journal = tmp_path / "app.log"
    journal.write_text(
        f"{INFO}\n{ligne('ERROR', 1, f'401 client_secret=leak-client-secret-ZZ4 PDL {PDL}')}\n", encoding="utf-8"
    )
    monkeypatch.setattr(debug_router, "LOG_FILE", journal)
    monkeypatch.setattr(scheduler, "last_sync_run", {"success": True, "error": None, "finished_at": "2026-12-16T05:00:07+00:00"})
    monkeypatch.setattr(settings, "MED_CLIENT_SECRET", "leak-client-secret-ZZ4")
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://med:vm-pass-ZZ3@db.local:5432/med")

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(SyncStatus.__table__.create)
        await conn.run_sync(ExportConfig.__table__.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        db.add(SyncStatus(
            usage_point_id=PDL, data_type="consumption", granularity=DataGranularity.DAILY,
            status=SyncStatusType.FAILED, error_message="401 client_secret=leak-client-secret-ZZ4", total_records=3,
        ))
        db.add(ExportConfig(
            name="Maison", export_type=ExportType.MQTT, is_enabled=True,
            config={"broker": "mosquitto.local", "port": 1883, "username": "util-ZZ5", "password": "mqtt-pass-ZZ1"},
        ))
        await db.commit()

        app = FastAPI()
        app.include_router(debug_router.router)

        async def database():
            yield db

        app.dependency_overrides[get_db] = database
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            yield http
    await engine.dispose()


async def test_route_rend_le_rapport_sans_aucun_secret(client):
    reponse = await client.get("/debug/report")

    assert reponse.status_code == 200
    corps = reponse.json()
    assert corps["success"] is True
    donnees = corps["data"]
    assert donnees["environment"]["mode"] == "client"
    assert donnees["environment"]["database"] == "postgresql"
    assert donnees["text"].strip()
    brut = reponse.text
    for secret in [*SECRETS, "med:vm-pass-ZZ3@"]:
        assert secret not in brut, f"{secret} fuit dans la réponse"
    assert PDL not in brut
    assert "0122…9129" in donnees["text"]
    assert "Maison" in donnees["text"]


async def test_route_ne_plante_pas_sans_fichier_de_log(client, monkeypatch, tmp_path):
    from src.routers import debug as debug_router

    monkeypatch.setattr(debug_router, "LOG_FILE", tmp_path / "absent.log")

    reponse = await client.get("/debug/report")

    assert reponse.status_code == 200
    assert reponse.json()["success"] is True


# --- Montage : jamais en mode serveur (la route exposerait les logs de la passerelle) -------------

API_DIR = Path(__file__).resolve().parents[2]


def chemins_montes(server_mode: str) -> list[str]:
    # -I ignore PYTHONPATH : sans ce chemin, une install éditable du venv importerait un AUTRE src
    # (celui du dépôt principal quand le test tourne dans une copie de travail)
    code = f"import sys; sys.path.insert(0, {str(API_DIR)!r}); from src.main import app; print('\\n'.join(sorted(app.openapi()['paths'])))"
    env = {
        "PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "SERVER_MODE": server_mode,
        "SECRET_KEY": "test-secret-key-not-used-in-prod", "DEBUG": "true",
        "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
    }
    sortie = subprocess.run(
        [sys.executable, "-I", "-c", code], cwd=API_DIR, env={**env, "PYTHONPATH": str(API_DIR)},
        capture_output=True, text=True, timeout=120,
    )
    assert sortie.returncode == 0, sortie.stderr[-2000:]
    return sortie.stdout.split("\n")


def test_route_montee_en_mode_client_seulement():
    assert "/debug/report" in chemins_montes("false")
    assert "/debug/report" not in chemins_montes("true")
