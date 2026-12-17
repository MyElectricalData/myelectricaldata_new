"""Rapport de debug du client (MED-251).

Le rapport est fait pour être collé dans une issue GitHub, donc PUBLIQUE : tout ce qui en sort passe
par `mask_secrets` (secrets, jetons, mots de passe, identifiants d'URL, numéros de PDL). Le masquage
garde le reste de la ligne intact, puisque c'est lui qui sert au diagnostic.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MASK = "***"

# Identifiants d'une URL : schéma://utilisateur:mot_de_passe@hôte (utilisateur éventuellement vide)
# Gourmand jusqu'au DERNIER « @ » du mot (« / », « ? » et « # » compris) : un mot de passe qui contient
# l'un de ces caractères ne doit pas laisser sa fin lisible (un analyseur d'URL strict la lirait comme
# hôte, chemin ou requête). Au prix d'un « @ » de requête qui masque un peu plus : mieux vaut trop que pas assez.
_URL_CREDENTIALS = re.compile(r"(?P<scheme>\b[a-zA-Z][\w+.-]*://)[^\s]*@")

# Jeton porteur : « Bearer <jeton> » (en-tête Authorization), casse indifférente
_BEARER = re.compile(r"(?i)\b(?P<word>bearer)[ \t]+[A-Za-z0-9\-_.~+/=]+")

# Paire clé/valeur dont la clé désigne un secret : la valeur seule est masquée, le nom du champ reste.
# Valeur entre guillemets : jusqu'au guillemet fermant de LA MÊME sorte (elle peut contenir des espaces,
# l'autre sorte de guillemet et un guillemet échappé par « \ ») ; sinon jusqu'à un blanc ou un séparateur,
# sans que le premier caractère soit un guillemet (un « ' » au milieu d'un mot de passe nu en fait partie).
# Guillemet jamais refermé (ligne coupée) : tout le reste de la ligne est masqué, par prudence.
# `[ \t]*` et jamais `\s*` : la paire ne traverse pas les lignes.
_SECRET_KV = re.compile(
    r"""(?ix)
    (?P<key>\b[\w.-]*(?:secret|password|passwd|token|api[_-]?key)[\w.-]*)
    (?P<sep>["']?[ \t]*[:=][ \t]*)
    (?:
        "(?P<double>(?:\\.|[^"\\\n])*)"
        |
        '(?P<single>(?:\\.|[^'\\\n])*)'
        |
        (?P<bare>[^\s"'&;,})\]][^\s&;,})\]]*)
        |
        ["'](?P<open>[^\n]*)
    )
    """
)

# Numéro de PDL : 14 chiffres qui ne sont pas collés à d'autres chiffres
_PDL = re.compile(r"(?<!\d)\d{14}(?!\d)")

# En-tête d'une entrée de log du client : « 2026-12-16 09:12:03 -   ERROR   - module - message »
_LOG_HEADER = re.compile(r"^\d{4}-\d{2}-\d{2}[ T][\d:.,]+\s+-\s+(?P<level>[A-Z]+)\s+-")
_PROBLEM_LEVELS = {"ERROR", "WARNING", "CRITICAL"}
# Une trace plus longue que ça garde son en-tête et ses dernières lignes (celles qui nomment l'erreur)
_MAX_RECORD_LINES = 20
_MAX_LINE_CHARS = 1000

# Clés de configuration d'export qui portent un hôte (jamais d'identifiant), et leur port associé
_HOST_KEYS = {"broker": "port", "mqtt_broker": "mqtt_port", "host": "port"}
_URL_KEYS = ("url", "ha_url")


def mask_pdl(pdl: str) -> str:
    """0122…9129 : assez pour reconnaître son PDL, pas assez pour l'identifier."""
    return f"{pdl[:4]}…{pdl[-4:]}"


# Priorité du remplacement quand des zones se chevauchent : l'URL garde sa forme « ***:*** », puis les
# paires clé/valeur et les jetons, puis les valeurs connues, enfin le PDL (qui garde ses extrémités).
_P_URL, _P_KV, _P_LITERAL, _P_PDL = 0, 1, 2, 3


def _spans(text: str, extra_secrets: Iterable[str]) -> list[tuple[int, int, int, str]]:
    """Zones à masquer, toutes cherchées sur le texte d'ORIGINE : (début, fin, priorité, remplacement)."""
    found: list[tuple[int, int, int, str]] = []
    for m in _URL_CREDENTIALS.finditer(text):
        found.append((m.end("scheme"), m.end() - 1, _P_URL, f"{MASK}:{MASK}"))  # tout sauf le « @ » final
    for m in _BEARER.finditer(text):
        word_end = m.end("word")
        start = word_end + len(text[word_end : m.end()]) - len(text[word_end : m.end()].lstrip(" \t"))
        found.append((start, m.end(), _P_KV, MASK))
    for m in _SECRET_KV.finditer(text):
        group = next(name for name in ("double", "single", "bare", "open") if m.group(name) is not None)
        found.append((m.start(group), m.end(group), _P_KV, MASK))
    for m in _PDL.finditer(text):
        found.append((m.start(), m.end(), _P_PDL, mask_pdl(m.group(0))))
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            start = text.find(secret)
            while start != -1:
                found.append((start, start + len(secret), _P_LITERAL, MASK))
                start = text.find(secret, start + 1)
    return found


def mask_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Masque les secrets d'un texte (multiligne compris), idempotent.

    Motifs (identifiants d'URL, jetons porteurs, clés « secret/password/token… », PDL) ET valeurs connues
    (`extra_secrets` : client_secret, mots de passe de la base et des exports…, 4 caractères au moins) sont
    cherchés sur le texte d'origine ; les zones qui se chevauchent sont fusionnées et masquées d'un bloc.
    Ainsi une valeur connue qui contient une virgule ou un guillemet n'est jamais masquée à moitié, et un
    morceau de PDL retiré comme secret n'empêche pas de reconnaître le PDL.
    """
    if not text:
        return text
    spans = sorted(_spans(text, list(extra_secrets)), key=lambda z: (z[0], z[1]))
    if not spans:
        return text
    merged: list[list[Any]] = []  # [début, fin, priorité retenue, remplacement, nombre de zones]
    for start, end, priority, replacement in spans:
        if merged and start < merged[-1][1]:
            last = merged[-1]
            last[1] = max(last[1], end)
            last[4] += 1
            if priority < last[2]:
                last[2], last[3] = priority, replacement
        else:
            merged.append([start, end, priority, replacement, 1])
    out: list[str] = []
    cursor = 0
    for start, end, _priority, replacement, _count in merged:
        out.append(text[cursor:start])
        out.append(replacement)
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def mask_value(value: Any, extra_secrets: Sequence[str] = ()) -> Any:
    """Masque toutes les chaînes d'une structure JSON (dict, liste), clés comprises."""
    if isinstance(value, str):
        return mask_secrets(value, extra_secrets)
    if isinstance(value, dict):
        return {mask_value(k, extra_secrets): mask_value(v, extra_secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_value(v, extra_secrets) for v in value]
    return value


def read_log_tail(path: Path | str, max_bytes: int = 512_000) -> list[str]:
    """Dernières lignes ENTIÈRES d'un fichier de log, au plus `max_bytes` octets lus depuis la fin.

    Fichier absent ou illisible : liste vide. Octets invalides : remplacés, jamais d'exception.
    """
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            offset = max(0, size - max_bytes)
            if offset:
                # L'octet juste avant la borne dit si la première ligne lue est entière
                handle.seek(offset - 1)
                starts_clean = handle.read(1) == b"\n"
            else:
                starts_clean = True
            handle.seek(offset)
            raw = handle.read(size - offset)
    except OSError:
        return []
    lines = raw.decode("utf-8", errors="replace").split("\n")
    if not starts_clean:
        lines = lines[1:]
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return [line.rstrip("\r") for line in lines]


def recent_problems(lines: Sequence[str], limit: int = 40, extra_secrets: Sequence[str] = ()) -> list[str]:
    """Erreurs, alertes et critiques du log, avec la trace qui les suit, les `limit` lignes les plus récentes.

    Une ligne sans en-tête daté (trace Python) appartient à l'entrée qui la précède ; une trace qui suit
    un INFO ou un DEBUG est donc écartée avec lui. Lignes masquées EN ENTIER avant d'être tronquées
    (une coupe avant le masquage laisserait la moitié d'un secret sans le motif qui le reconnaît).
    """
    records: list[list[str]] = []
    keep_current = False
    for line in lines:
        header = _LOG_HEADER.match(line)
        if header:
            keep_current = header.group("level") in _PROBLEM_LEVELS
            if keep_current:
                records.append([line])
        elif keep_current and records:
            records[-1].append(line)

    kept: list[str] = []
    for record in records:
        if len(record) > _MAX_RECORD_LINES:
            tail = record[-(_MAX_RECORD_LINES - 2):]
            omitted = len(record) - 1 - len(tail)
            record = [record[0], f"  ... ({omitted} lignes de trace omises)", *tail]
        kept.extend(record)

    recent = kept[-limit:] if limit > 0 else []
    return [mask_secrets(line, extra_secrets)[:_MAX_LINE_CHARS] for line in recent]


def _host_of_url(value: str) -> str | None:
    try:
        parts = urlsplit(value)
        hostname, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not hostname:
        return None
    # hostname et port, jamais netloc : il porte « utilisateur:mot_de_passe@ »
    host = f"{hostname}:{port}" if port else hostname
    return f"{parts.scheme}://{host}" if parts.scheme else host


def _hosts(config: dict[str, Any]) -> list[str]:
    hosts: list[str] = []
    for key, port_key in _HOST_KEYS.items():
        value = config.get(key)
        if isinstance(value, str) and value.strip():
            host = value.strip()
            if "://" in host:
                host = _host_of_url(host) or ""
            elif "@" in host:
                host = host.rsplit("@", 1)[1]
            port = config.get(port_key)
            if host and port not in (None, "") and f":{port}" not in host:
                host = f"{host}:{port}"
            if host:
                hosts.append(host)
    for key in _URL_KEYS:
        value = config.get(key)
        if isinstance(value, str) and value.strip():
            host = _host_of_url(value.strip())
            if host:
                hosts.append(host)
    return [mask_secrets(h) for h in hosts]


def export_summary(configs: Iterable[Any]) -> list[dict[str, Any]]:
    """Exports configurés : type, nom, état et hôtes visés. Jamais d'identifiant, de mot de passe ni de jeton."""
    summary: list[dict[str, Any]] = []
    for item in configs:
        export_type = getattr(item, "export_type", None)
        config = getattr(item, "config", None)
        summary.append(
            {
                "type": getattr(export_type, "value", export_type),
                "name": mask_secrets(str(getattr(item, "name", "") or "")),
                "enabled": bool(getattr(item, "is_enabled", False)),
                "hosts": _hosts(config) if isinstance(config, dict) else [],
            }
        )
    return summary


_SECRET_CONFIG_KEY = re.compile(r"(?i)secret|password|passwd|token|api[_-]?key")


def known_secrets(database_url: str, *values: str, configs: Iterable[Any] = ()) -> list[str]:
    """Valeurs secrètes connues du client : mot de passe de la base, secrets de la config, identifiants des exports."""
    found: list[str] = [v for v in values if v]
    try:
        password = urlsplit(database_url).password
    except ValueError:
        password = None
    if password:
        found.append(password)
    for item in configs:
        config = getattr(item, "config", None)
        if not isinstance(config, dict):
            continue
        for key, value in config.items():
            if isinstance(value, str) and value and _SECRET_CONFIG_KEY.search(str(key)):
                found.append(value)
            elif isinstance(value, str) and "://" in value and "@" in value:
                # Tout ce qui sépare « :// » du dernier « @ » : identifiant, mot de passe et morceaux
                userinfo = value.split("://", 1)[1].rsplit("@", 1)[0]
                found.append(userinfo)
                found.extend(part for part in userinfo.split(":") if part)
    return found


def _or_none(value: Any, none: str = "aucune") -> str:
    return none if value in (None, "") else str(value)


def _sync_lines(sync_statuses: Sequence[dict[str, Any]], last_scheduled_sync: dict[str, Any] | None) -> list[str]:
    lines: list[str] = []
    if last_scheduled_sync:
        state = "réussi" if last_scheduled_sync.get("success") else "en échec"
        lines.append(
            f"Dernier passage du planificateur : {state}, fini le "
            f"{_or_none(last_scheduled_sync.get('finished_at'), 'pas encore fini')}"
            + (f", erreur : {last_scheduled_sync['error']}" if last_scheduled_sync.get("error") else "")
        )
    else:
        lines.append("Dernier passage du planificateur : aucun depuis le démarrage")
    if not sync_statuses:
        lines.append("Aucun PDL synchronisé")
    for pdl in sync_statuses:
        lines.append(f"PDL {pdl.get('usage_point_id')}")
        for kind, status in sorted((pdl.get("sync_types") or {}).items()):
            detail = (
                f"  {kind} : {status.get('status')}, dernière synchro {_or_none(status.get('last_sync_at'))}, "
                f"données {_or_none(status.get('oldest_data_date'))} à {_or_none(status.get('newest_data_date'))} "
                f"({status.get('total_records') or 0} relevés)"
            )
            if status.get("error_message"):
                detail += f", erreur : {status['error_message']}"
            lines.append(detail)
    return lines


def build_report(
    version: str,
    environment: dict[str, Any],
    sync_statuses: Sequence[dict[str, Any]],
    last_scheduled_sync: dict[str, Any] | None,
    exports: Sequence[dict[str, Any]],
    problems: Sequence[str],
    generated_at: datetime,
    extra_secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Rapport structuré + `text` prêt à coller, le tout masqué."""
    sync = {"pdls": list(sync_statuses), "last_scheduled_sync": last_scheduled_sync}
    report: dict[str, Any] = {
        "generated_at": generated_at.isoformat(),
        "versions": {"app": version},
        "environment": dict(environment),
        "sync": sync,
        "exports": list(exports),
        "problems": list(problems),
    }
    report = mask_value(report, extra_secrets)

    lines = [
        "Rapport de debug MyElectricalData (client)",
        f"Généré le : {report['generated_at']}",
        "",
        "== Versions et environnement ==",
        f"Application : {version}",
        *(f"{key} : {_or_none(value, 'inconnu')}" for key, value in environment.items()),
        "",
        "== Synchronisation ==",
        *_sync_lines(sync_statuses, last_scheduled_sync),
        "",
        "== Exports ==",
    ]
    if exports:
        for item in exports:
            hosts = ", ".join(item.get("hosts") or []) or "aucun hôte"
            state = "actif" if item.get("enabled") else "désactivé"
            lines.append(f"- {item.get('type')} « {item.get('name')} » : {state}, {hosts}")
    else:
        lines.append("Aucun export configuré")
    lines += ["", "== Dernières erreurs et alertes (app.log) =="]
    lines += list(problems) if problems else ["Aucune erreur ni alerte récente"]

    report["text"] = mask_secrets("\n".join(lines) + "\n", extra_secrets)
    return report
