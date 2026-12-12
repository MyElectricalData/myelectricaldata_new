---
sidebar_position: 6
---

# CI sécurité (Trivy)

## Vue d'ensemble

La CI GitHub Actions scanne le dépôt et les images Docker avec [Trivy](https://trivy.dev) pour repérer les vulnérabilités avant qu'elles n'arrivent en production.

Tous les scans sont en **rapport seul** : ils ne font jamais échouer un run, ni une PR, ni une release. Leurs résultats arrivent à deux endroits :

- l'onglet **Security › Code scanning** du dépôt GitHub (format SARIF, une catégorie par scan) ;
- le **résumé du run** GitHub Actions (nombre d'alertes, sévérités, alertes corrigeables, règles les plus fréquentes).

---

## Ce qui est scanné

| Workflow | Quand | Scan | Catégorie SARIF |
|----------|-------|------|-----------------|
| `security.yml` | PR, push sur `main` / `develop`, lundi matin, manuel | Dépendances de `apps/api`, `apps/web`, `apps/docs` et de la racine (HIGH, CRITICAL) | `trivy-fs-api`, `trivy-fs-web`, `trivy-fs-docs`, `trivy-fs-root` |
| `security.yml` | idem | Secrets commités (toutes sévérités) | `trivy-secret` |
| `security.yml` | idem | Chart Helm `helm/` (HIGH, CRITICAL) | `trivy-config-helm` |
| `security.yml` | idem | Images publiées `:latest`, par arch | `trivy-latest-<image>-<arch>` |
| `release.yml` | Après chaque release | Chaque image poussée, par digest et par arch | `trivy-release-<image>-<arch>` |
| `docker-release.yml` | Build manuel | idem | `trivy-manual-<image>-<arch>` |

Les images sont `backend`, `frontend` et `client`, en `amd64` et `arm64`.

La version de Trivy est épinglée (image `aquasec/trivy` par digest, dans la variable `TRIVY_IMAGE` de chaque workflow). La base de vulnérabilités est mise en cache une fois par jour (`actions/cache`), le bundle de règles du scan Helm dans une clé à part, et le scan de secrets n'a pas de cache (il n'utilise aucune base).

:::info Verrou Python et image
Le scan `fs-api` lit `apps/api/uv.lock`, mais les images `backend` et `client` installent leurs dépendances par `pip install .` depuis `pyproject.toml`, sans verrou : les versions réellement embarquées peuvent différer, et le verrou contient aussi les outils de développement. Pour ce qui part en production, se fier aux scans d'image, pas à `fs-api`.
:::

---

## Lire les alertes

1. Ouvrir l'onglet **Security** du dépôt, puis **Code scanning**.
2. Filtrer par outil (`Trivy`) et par catégorie (`trivy-release-backend-amd64`, `trivy-config-helm`…).
3. Chaque alerte donne le paquet, la version installée, la version corrigée quand elle existe, et un lien vers l'avis.

Sur une PR, les alertes **nouvelles** par rapport à la branche de base sont signalées dans l'onglet *Checks* de la PR.

Les PR venant d'un fork ou de Dependabot n'envoient pas de SARIF (jeton en lecture seule) : le résumé du run reste lisible.

---

## Fermer ou ignorer une alerte

| Cas | Geste |
|-----|-------|
| Vulnérabilité corrigée (dépendance montée, image reconstruite) | Rien : l'alerte se ferme seule au scan suivant de la même catégorie |
| Faux positif ou risque accepté, cas isolé | **Dismiss** dans l'onglet Security, avec la raison |
| Acceptation durable, à relire en PR | Ajouter l'identifiant (CVE, `KSV-…`, règle de secret) dans `.trivyignore` à la racine, avec la raison et une date de revue en commentaire |

`.trivyignore` s'applique à tous les scans, images comprises. `trivy.yaml` (racine) règle les scans du dépôt : sévérités, dossiers sautés (`node_modules`, `.worktrees`…).

---

## Échec technique d'un scan

Si un scan ne peut pas tourner (base Trivy injoignable, registre indisponible), le run **reste vert** mais :

- un avertissement `Trivy … : scan en échec technique` apparaît dans l'onglet *Annotations* du run ;
- le résumé du run affiche `⚠️ Trivy … : échec technique`.

Relancer le job concerné suffit en général. Un échec d'envoi SARIF est signalé de la même façon.

---

## Lancer Trivy en local

```bash
# Dépendances de l'API, mêmes réglages que la CI
docker run --rm -v "$PWD:/src" -w /src aquasec/trivy:0.76.2 fs --config trivy.yaml --scanners vuln apps/api

# Chart Helm
docker run --rm -v "$PWD:/src" -w /src aquasec/trivy:0.76.2 config --config trivy.yaml helm

# Image publiée
docker run --rm aquasec/trivy:0.76.2 image --platform linux/amd64 --severity HIGH,CRITICAL \
  ghcr.io/myelectricaldata/myelectricaldata_new/backend:latest
```

---

## Passer en bloquant (plus tard)

Les scans ne bloquent rien pour l'instant : le but est d'abord de corriger les alertes existantes. Le passage en bloquant se fera par paliers (`--exit-code 1` sur les vulnérabilités CRITICAL corrigeables, `--ignore-unfixed`), une fois le stock d'alertes résorbé.
