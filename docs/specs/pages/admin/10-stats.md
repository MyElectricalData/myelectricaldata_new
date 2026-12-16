---
name: admin_stats
id: stats
path: /admin/stats
description: Statistiques d'usage de la passerelle (outils et versions des clients)
mode_client: false
mode_server: true
menu: Administration
subMenu: Statistiques
tab: Statistiques
---

# Statistiques

Fichier : `apps/web/src/pages/Admin/Stats.tsx`

## Features

| Feature              | Statut |
| -------------------- | ------ |
| Versions des clients | FAIT   |
| Periode d'observation | FAIT  |

## Details implementation

### Versions des clients (FAIT, MED-249)

Une carte par famille d'outil (`MyElectricalData-Client`, `HomeAssistant`…), avec le nombre d'utilisateurs et la repartition par version : pastille a jour / obsolete / indeterminee / non comparable (hors `MyElectricalData-Client`) par rapport a `APP_VERSION` de la passerelle.

- **Ordre des familles** : nombre d'utilisateurs decroissant, puis nom.
- **Ordre des versions** : de la plus recente a la plus ancienne, par numero (`2.50.0` avant `2.9.0`) et non par nombre d'utilisateurs. Une preversion (`2.50.0rc1`) passe sous sa version finale, une version illisible ou absente est en dernier. Le tri est fait par l'API (`version_sort_key`, `apps/api/src/services/client_versions.py`).

- **Periode** : selecteur « Clients vus » (depuis le debut, 90, 30 ou 7 derniers jours) : ne compte que les lignes dont `last_seen` tombe dans la fenetre, pour ecarter les comptes dormants. Parametre `client_days` (1 a 365) de `GET /admin/stats`, absent = tous ; la reponse le renvoie dans `client_versions.days`. Un ancien backend ignore le parametre.

Source : `client_versions` de `GET /admin/stats`, alimente par le `User-Agent` des appels authentifies par `client_secret` en Bearer ou par un JWT envoye dans l'en-tete `Authorization` (cas de Home Assistant ; navigateurs et cookie de session exclus, capture best-effort et throttlee).

## Permissions requises

- **Role** : Administrateur
- **Permission** : `admin_dashboard`

## API utilisee

- `GET /admin/stats?client_days=<1-365>` : `client_versions` (`latest`, `days`, `families[]` avec `users` et `versions[]`)

## Notes

- Rafraichissement automatique toutes les 30 secondes, reponse partagee avec le tableau de bord (meme cle React Query)
