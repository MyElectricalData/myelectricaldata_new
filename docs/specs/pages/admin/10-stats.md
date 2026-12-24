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
| Historique quotidien | FAIT   |

## Details implementation

### Versions des clients (FAIT, MED-249)

Une carte par famille d'outil (`MyElectricalData-Client`, `HomeAssistant`…), avec le nombre d'utilisateurs et la repartition par version : pastille a jour / obsolete / indeterminee / non comparable (hors `MyElectricalData-Client`) par rapport a `APP_VERSION` de la passerelle.

- **Ordre des familles** : nombre d'utilisateurs decroissant, puis nom.
- **Ordre des versions** : de la plus recente a la plus ancienne, par numero (`2.50.0` avant `2.9.0`) et non par nombre d'utilisateurs. Une preversion (`2.50.0rc1`) passe sous sa version finale, une version illisible ou absente est en dernier. Le tri est fait par l'API (`version_sort_key`, `apps/api/src/services/client_versions.py`).

- **Periode** : selecteur « Clients vus » (depuis le debut, 90, 30 ou 7 derniers jours) : ne compte que les lignes dont `last_seen` tombe dans la fenetre, pour ecarter les comptes dormants. Parametre `client_days` (1 a 365) de `GET /admin/stats`, absent = tous ; la reponse le renvoie dans `client_versions.days`. Un ancien backend ignore le parametre.

### Historique quotidien (FAIT, MED-249)

Graphe en barres empilees sous les cartes (`ClientVersionsHistory.tsx`) : comptes vus chaque jour, par version, pour une famille choisie (premiere famille par defaut) sur 30, 90 ou 365 jours. Au-dela de 6 versions, les moins vues sur la periode sont regroupees dans « Autres » (`historyChart.ts`).

- **Releve** : tache de fond `snapshot_client_versions_task` (leader seul, MED-174), toutes les 10 minutes environ ; elle compte les lignes de `user_client_versions` dont `last_seen` tombe dans le jour UTC courant, par famille et version, et remplace les lignes de ce jour dans `client_version_daily`. Le dernier releve du jour fait foi.
- **Donnees** : agregats seuls (jour, famille, version, nombre de comptes), aucun identifiant de compte. Retention 400 jours (`RETENTION_DAYS`, `apps/api/src/services/client_version_history.py`).
- **Limite** : un compte qui change de version dans la journee n'est compte que dans sa derniere version ; un jour sans releve (pods arretes) manque au graphe.
- **Ancien backend** : la route repond 404, le graphe affiche « Historique indisponible » sans casser l'onglet.

Source : `client_versions` de `GET /admin/stats`, alimente par le `User-Agent` des appels authentifies par `client_secret` en Bearer ou par un JWT envoye dans l'en-tete `Authorization` (cas de Home Assistant ; navigateurs et cookie de session exclus, capture best-effort et throttlee : `last_seen` n'est reecrit que si la version change ou apres 1 h, donc la fenetre « Clients vus » et le releve quotidien ont une precision d'environ une heure). Le throttle est commun a tous les workers et pods (MED-258) : une cle Valkey `client_version:{user}:{famille}:{version}` posee en `SET NX PX` jusqu'a 1 h apres l'instant de la capture, et un seul ecrivain de fond par worker (file bornee), pour qu'une rafale d'anciens clients ne tienne pas plus d'une connexion PG par worker. Valkey injoignable = version non notee (jamais d'ecriture sans la cle) ; un echec PG supprime la cle pour que le compte soit retente. Un retour a une version anterieure dans l'heure ne se reecrit qu'apres expiration de sa cle (affichage admin perime d'1 a 2 h au plus).

## Permissions requises

- **Role** : Administrateur
- **Permission** : `admin_dashboard`

## API utilisee

- `GET /admin/stats?client_days=<1-365>` : `client_versions` (`latest`, `days`, `families[]` avec `users` et `versions[]`)
- `GET /admin/client-versions/history?family=<famille>&days=<1-400>` : `{family, days, versions[], points[{day, versions{version: comptes}}]}`, versions de la plus recente a la plus ancienne

## Notes

- Rafraichissement automatique toutes les 30 secondes, reponse partagee avec le tableau de bord (meme cle React Query)
