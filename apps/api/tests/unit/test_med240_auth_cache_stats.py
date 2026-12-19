"""MED-240 étape 16 : compteur des issues du cache d'authentification client_secret.

Hypothèse à prouver sur la prod : les requêtes lentes de la rafale de 07:30Z sont celles de clients froids
(copie partagée absente, plus de 35 min sans appel). Le compteur dit, par minute UTC et sans aucune donnée
de compte, combien d'authentifications ont été servies par chaque niveau, pourquoi les autres sont allées
en SQL, et combien de temps elles ont pris.
"""

import logging
from datetime import UTC, datetime

import pytest
from fastapi import BackgroundTasks

from src.routers import accounts
from src.services import auth_cache_stats as stats
from src.services.cache import cache_service

from .test_med240_auth_cache_partage import autre_session, authentifier, octets
from .test_med240_auth_cache_partage import contexte as _contexte_c3  # noqa: F401  (fixture réutilisée)
from src.services import auth_cache as module

MINUTE = int(datetime(2026, 12, 19, 7, 30, tzinfo=UTC).timestamp()) // 60
CLE_0730 = "auth_cache:stats:202612190730"


class FauxPipeline:
    def __init__(self, faux):
        self.faux = faux
        self.ops = []

    def hincrby(self, cle, champ, n):
        self.ops.append(("hincrby", cle, champ, n))
        return self

    def expire(self, cle, ttl):
        self.ops.append(("expire", cle, ttl))
        return self

    async def execute(self):
        self.faux.appels_stats += 1
        if self.faux.panne_stats:
            raise ConnectionError("Valkey indisponible pendant le vidage")
        for op in self.ops:
            if op[0] == "hincrby":
                _, cle, champ, n = op
                table = self.faux.hashes.setdefault(octets(cle), {})
                table[champ] = table.get(champ, 0) + n
            else:
                self.faux.ttl_hashes[octets(op[1])] = op[2]
        return [True] * len(self.ops)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def equiper(faux):
    faux.hashes = {}
    faux.ttl_hashes = {}
    faux.appels_stats = 0
    faux.panne_stats = False
    faux.pipeline = lambda transaction=True: FauxPipeline(faux)
    return faux


@pytest.fixture
async def ctx(_contexte_c3, monkeypatch):  # noqa: F811
    session, user, faux, requetes = _contexte_c3
    equiper(faux)
    horloge = {"minute": MINUTE, "seconde": 12.0, "perf": 0.0}
    monkeypatch.setattr(stats, "_wall", lambda: horloge["minute"] * 60 + horloge["seconde"])
    monkeypatch.setattr(stats, "_perf", lambda: horloge["perf"])
    stats.reset()
    yield session, user, faux, requetes, horloge
    await stats.drain()
    stats.reset()


def courants():
    """Compteurs de la minute en cours, encore en mémoire du worker."""
    return dict(stats.pending().get(MINUTE, {}))


async def test_client_froid_puis_hit_local_puis_hit_partage(ctx):
    """RED : rafale 1 = copie absente puis SQL ; même worker 1 s après = local ; autre worker = partagé."""
    session, user, *_ = ctx
    await authentifier(session, user.client_secret)
    await authentifier(session, user.client_secret)
    module.auth_cache.clear()
    async with autre_session(session) as autre:
        await authentifier(autre, user.client_secret)
    c = courants()
    assert c["sql_found"] == 1 and c["sql_found_absent"] == 1
    assert c["hit_local"] == 1 and c["hit_shared"] == 1
    assert sum(c[k] for k in stats.OUTCOMES if k in c) == 3


async def test_secret_regenere_compte_une_epoque_changee(ctx):
    """RED : l'ancien secret après rotation trouve une copie d'une autre époque, puis est refusé."""
    session, user, *_ = ctx
    ancien = user.client_secret
    await authentifier(session, ancien)
    assert (await accounts.regenerate_secret(BackgroundTasks(), user, session)).success
    module.auth_cache.clear()
    stats.reset()
    assert await authentifier(session, ancien) is None
    assert courants() == {"sql_none": 1, "sql_none_epoch": 1, "t_sql_none_lt100ms": 1}


async def test_secret_inconnu_compte_un_refus(ctx):
    """RED : un secret faux (cas MED-201) est un refus, pas un client froid servi."""
    session, *_ = ctx
    assert await authentifier(session, "secret-faux") is None
    c = courants()
    assert c["sql_none"] == 1 and c["sql_none_absent"] == 1 and "sql_found" not in c


async def test_ecriture_compte_la_cause_write(ctx):
    """RED : une écriture lit toujours la base, cause write, sans lecture de la copie partagée."""
    session, user, *_ = ctx
    await authentifier(session, user.client_secret, use_cache=False)
    assert courants() == {"sql_found": 1, "sql_found_write": 1, "t_sql_found_lt100ms": 1}


@pytest.mark.parametrize("panne", ["lecture", "absent"])
async def test_valkey_indisponible_compte_valkey_down(ctx, panne, monkeypatch):
    """RED : Valkey en panne (ou sans client) = cause valkey_down ; l'auth passe toujours."""
    session, user, faux, *_ = ctx
    if panne == "lecture":
        faux.panne_lecture = True
    else:
        monkeypatch.setattr(cache_service, "redis_client", None)
    assert (await authentifier(session, user.client_secret)).id == user.id
    c = courants()
    assert c["sql_found"] == 1 and c["sql_found_valkey_down"] == 1


async def test_copie_illisible_compte_unreadable(ctx):
    """RED : une copie partagée indéchiffrable est un raté distinct d'un client froid."""
    session, user, faux, *_ = ctx
    await authentifier(session, user.client_secret)
    cle, = faux.entrees_partagees()
    faux.valeurs[cle] = b"pas-du-fernet"
    module.auth_cache.clear()
    stats.reset()
    await authentifier(session, user.client_secret)
    assert courants() == {"sql_found": 1, "sql_found_unreadable": 1, "t_sql_found_lt100ms": 1}


@pytest.mark.parametrize("duree,palier", [(0.05, "lt100ms"), (0.5, "lt1s"), (3.0, "lt5s"), (6.0, "ge5s")])
async def test_duree_de_l_auth_par_palier(ctx, duree, palier, monkeypatch):
    """RED : la durée de l'étape d'auth (attente Valkey et pool PG comprises) est rangée par palier."""
    session, user, faux, requetes, horloge = ctx
    origine = faux.get
    attente = [duree]

    async def get_lent(cle):  # la première lecture Valkey de l'auth attend `duree`, les autres rien
        horloge["perf"] += attente.pop() if attente else 0.0
        return await origine(cle)

    monkeypatch.setattr(faux, "get", get_lent)
    horloge["perf"] = 100.0
    await authentifier(session, user.client_secret, use_cache=False)  # une lecture d'époque globale
    assert courants()[f"t_sql_found_{palier}"] == 1


async def test_rien_n_est_ecrit_dans_valkey_pendant_la_minute(ctx):
    """GARDE : aucun aller-retour Valkey ajouté sur le chemin chaud tant que la minute n'a pas tourné."""
    session, user, faux, *_ = ctx
    for _ in range(5):
        module.auth_cache.clear()
        await authentifier(session, user.client_secret)
    await stats.drain()
    assert faux.appels_stats == 0 and faux.hashes == {}


async def test_minute_suivante_vide_la_precedente_dans_un_hash(ctx):
    """RED : la minute suivante, passé la seconde 20, vide la précédente (HINCRBY + EXPIRE 2 jours)."""
    session, user, faux, requetes, horloge = ctx
    await authentifier(session, user.client_secret)
    await authentifier(session, user.client_secret)
    horloge["minute"] += 1
    horloge["seconde"] = 25.0
    await authentifier(session, user.client_secret)
    await stats.drain()
    table = faux.hashes[octets(CLE_0730)]
    assert table["sql_found"] == 1 and table["hit_local"] == 1 and table["sql_found_absent"] == 1
    assert faux.ttl_hashes[octets(CLE_0730)] == stats.STATS_TTL_SECONDS == 172800
    assert MINUTE not in stats.pending() and MINUTE + 1 in stats.pending()
    assert faux.appels_stats == 1


async def test_deux_workers_s_additionnent(ctx):
    """RED : HINCRBY additionne les vidages de plusieurs processus dans le même hash."""
    session, user, faux, requetes, horloge = ctx
    await authentifier(session, user.client_secret)
    await stats.flush(MINUTE)
    stats.reset()
    module.auth_cache.clear()
    await authentifier(session, user.client_secret)
    await stats.flush(MINUTE)
    table = faux.hashes[octets(CLE_0730)]
    assert table["sql_found"] == 1 and table["hit_shared"] == 1


async def test_aucune_donnee_de_compte_dans_le_hash_ni_le_log(ctx, caplog):
    """GARDE : ni id, ni e-mail, ni client_id, ni secret dans les clés, champs ou la ligne de log."""
    session, user, faux, requetes, horloge = ctx
    await authentifier(session, user.client_secret)
    caplog.set_level(logging.INFO, logger=stats.logger.name)
    await stats.flush(MINUTE)
    ligne = " ".join(r.getMessage() for r in caplog.records)
    assert "[AUTH_CACHE] stats" in ligne and "202612190730" in ligne and "sql_found=1" in ligne
    textes = [ligne] + [k.decode() for k in faux.hashes] + [c for t in faux.hashes.values() for c in t]
    for secret in (user.id, user.email, user.client_id, user.client_secret):
        assert all(secret not in t for t in textes)


async def test_panne_valkey_au_vidage_n_affecte_pas_l_auth(ctx):
    """GARDE : un vidage en échec est avalé, l'auth suivante passe et la mémoire ne grossit pas."""
    session, user, faux, requetes, horloge = ctx
    await authentifier(session, user.client_secret)
    faux.panne_stats = True
    horloge["minute"] += 1
    horloge["seconde"] = 30.0
    assert (await authentifier(session, user.client_secret)).id == user.id
    await stats.drain()
    assert faux.hashes == {} and MINUTE not in stats.pending()


async def test_memoire_bornee_sans_valkey(ctx, monkeypatch):
    """GARDE : sans client Valkey, les minutes passées sont abandonnées après la ligne de log ;
    avant la seconde 20, au plus la minute courante et la précédente restent en mémoire."""
    session, user, faux, requetes, horloge = ctx
    monkeypatch.setattr(cache_service, "redis_client", None)
    for _ in range(5):
        await authentifier(session, user.client_secret)
        horloge["minute"] += 1
    await stats.drain()
    assert sorted(stats.pending()) == [horloge["minute"] - 2, horloge["minute"] - 1]


async def test_vidage_jamais_au_pic_de_la_rafale(ctx):
    """RED (revue) : aux secondes 0 à 20 de la minute (pic de :00 et :30), la minute précédente attend ;
    une minute vieille de deux minutes part quelle que soit la seconde (mémoire bornée)."""
    session, user, faux, requetes, horloge = ctx
    await authentifier(session, user.client_secret)
    horloge["minute"] += 1
    horloge["seconde"] = 5.0
    await authentifier(session, user.client_secret)
    await stats.drain()
    assert faux.appels_stats == 0 and MINUTE in stats.pending()
    horloge["minute"] += 1
    await authentifier(session, user.client_secret)
    await stats.drain()
    assert faux.appels_stats == 1 and octets(CLE_0730) in faux.hashes
    assert MINUTE + 1 in stats.pending()


async def test_causes_croisees_avec_l_issue(ctx):
    """RED (revue) : un client froid servi et un secret faux ne se confondent pas dans les causes."""
    session, user, *_ = ctx
    await authentifier(session, user.client_secret)
    await authentifier(session, "secret-faux")
    c = courants()
    assert c["sql_found_absent"] == 1 and c["sql_none_absent"] == 1
    assert not any(k.startswith("cause_") for k in c)


async def test_arret_du_worker_vide_toutes_les_minutes(ctx):
    """RED (banc) : à l'arrêt du worker (rollout), la minute en cours et la précédente partent aussi."""
    session, user, faux, requetes, horloge = ctx
    await authentifier(session, user.client_secret)
    horloge["minute"] += 1
    horloge["seconde"] = 5.0
    await authentifier(session, user.client_secret)
    await stats.flush_all()
    assert stats.pending() == {}
    assert octets(CLE_0730) in faux.hashes and octets("auth_cache:stats:202612190731") in faux.hashes
