# Intégration VictoriaMetrics

## Vue d'ensemble

L'intégration VictoriaMetrics permet d'exporter vos données vers une base de données time-series, idéale pour le monitoring long terme et la visualisation avec Grafana.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                    INTÉGRATION VICTORIAMETRICS                              │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  MyElectricalData Client          VictoriaMetrics         Grafana           │
│  ━━━━━━━━━━━━━━━━━━━━━━           ━━━━━━━━━━━━━━━━        ━━━━━━━           │
│                                                                             │
│  ┌─────────────┐                  ┌─────────────┐        ┌──────────┐       │
│  │ PostgreSQL  │                  │ Time-Series │        │ Dashboards│      │
│  │             │                  │ Storage     │        │          │       │
│  │ consumption │───────────────▶  │             │───────▶│ 📊 Conso │       │
│  │ production  │  POST /write     │ Metrics     │  Query │ 📈 Prod  │       │
│  │ tempo       │                  │             │        │ 🎨 Tempo │       │
│  │ ecowatt     │                  │             │        │          │       │
│  └─────────────┘                  └─────────────┘        └──────────┘       │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Prérequis

1. VictoriaMetrics single-node ou cluster
2. Accès réseau depuis le client MyElectricalData
3. (Optionnel) Grafana pour la visualisation

### Installation VictoriaMetrics

```bash
# Docker simple (rétention 5 ans et déduplication : voir « Avant le premier export »
# et « Points réécrits et doublons » plus bas ; sans -retentionPeriod, un mois seulement est gardé)
docker run -d -p 8428:8428 \
  -v vmdata:/victoria-metrics-data \
  victoriametrics/victoria-metrics \
  -retentionPeriod=5y -dedup.minScrapeInterval=1ms

# Docker Compose (avec rétention 1 an)
# Voir docker-compose.yml
```

---

## Configuration

La configuration se fait uniquement dans l'interface web : aucune variable d'environnement ne règle
l'exportateur.

1. Ouvrir la page **VictoriaMetrics** (menu latéral)
2. Renseigner :
   - **URL VictoriaMetrics** : `http://victoriametrics:8428`
   - **Base de données** : `myelectricaldata` par défaut. VictoriaMetrics n'a pas de bases : la valeur
     est ajoutée à chaque série comme label `db` (voir [Labels](#labels))
   - **Utilisateur** / **Mot de passe** : seulement si la cible exige une authentification basique.
     Ils ne sont envoyés que si les deux sont remplis
3. **Sauvegarder**, puis cliquer sur **Tester**

## Export incrémental et rattrapage

Le bouton **Lancer** et l'export planifié (intervalle de la page, et après chaque synchronisation)
suivent le même chemin et envoient le même contenu :

- **Premier export** (ou nouvelle URL, nouvelle base) : **tout l'historique** de la base locale,
  relevés quotidiens et, si la case est cochée, courbe de charge 30 min. Une base V2 qui remplace
  la V1 reçoit donc aussi les jours de l'interruption, sans geste particulier.
- **Exports suivants** : seulement les relevés **nouveaux ou modifiés** depuis l'export précédent,
  y compris un jour ancien que la synchronisation vient de compléter. Un jour que la synchronisation
  relit avec la même valeur ne repart pas. Un export sans changement n'envoie aucun relevé brut.
- **Nouvelle série** (PDL ajouté, case Consommation, Production ou Données détaillées cochée) :
  son historique complet part à l'export suivant.
- **Heures creuses et pleines** (`electricity_hchp`, voir [plus bas](#heures-creuses-et-pleines)) : même
  suivi que la courbe de charge. Après la mise à jour qui l'ajoute, et après tout changement des plages
  d'heures creuses, la ventilation de **tout l'historique de courbe** part une fois, sans renvoyer la
  consommation brute.
- **Statistiques, Tempo et EcoWatt** : recalculés et envoyés à chaque export.
- **Cases de la page** : le bouton **Lancer** suit lui aussi les cases Consommation, Production et
  Données détaillées. Avant cette version, il envoyait toujours la courbe de charge (7 derniers jours) :
  cocher **Données détaillées** pour la garder dans Grafana.
- **Échec d'envoi** : l'export suivant renvoie les mêmes relevés. InfluxDB remplace un point réécrit
  (même série, même horodatage) ; VictoriaMetrics le garde **en double** sauf réglage (voir
  [Points réécrits et doublons](#points-réécrits-et-doublons)).

L'envoi se fait par lots de 5000 lignes, avec une pause d'un quart de seconde entre deux lots, pour
ne pas saturer la cible lors du premier export (environ 17 500 lignes par an de courbe, par PDL et
par sens). Mesuré sur 3 PDL, 3 ans de courbe en consommation et en production (322 000 lignes, 65 lots) :
30 à 55 secondes et environ 80 Mo de mémoire en plus pendant le passage. Le premier passage et un
rattrapage sans dates restent dans le délai de 300 secondes du serveur web de l'image client ; au-delà,
le navigateur affiche une erreur 504 mais l'envoi se termine quand même côté serveur.

### Avant le premier export : la rétention de la cible

**VictoriaMetrics garde par défaut un mois de données** (`-retentionPeriod`). Les relevés plus
anciens sont acceptés (réponse HTTP 204, export « succès ») puis **ignorés sans message** : un premier
export de 3 ans n'en conserve qu'un mois (mesuré : 90 relevés quotidiens et 4 455 points de courbe au lieu
de 3 285 et 157 662). Lancez VictoriaMetrics avec une rétention au moins égale à l'historique à envoyer
(par exemple `-retentionPeriod=5y`) **avant** le premier export ou le rattrapage ; rattraper après avoir
corrigé la rétention suffit, la période est simplement renvoyée. InfluxDB 1.8 (politique `autogen`) et un
bucket InfluxDB 2.x créé sans rétention gardent tout.

### Points réécrits et doublons

Un même point (série et horodatage) est renvoyé dans trois cas : une valeur modifiée par Enedis, un
rattrapage d'une période déjà exportée, et les relevés écrits dans les 5 minutes qui précèdent un
passage (le suivi garde cette marge : ils repartent au passage suivant). Mesuré avec la cible en conteneur
(un point écrit 100, rejoué 100, puis 200, puis 50) :

| Cible | Point réécrit |
| --- | --- |
| InfluxDB 1.8 et 2.x | **remplacé** : un seul point, la dernière valeur envoyée |
| VictoriaMetrics sans réglage | **ajouté en double** (5 échantillons après 5 envois, y compris après fusion) ; une requête n'en renvoie qu'un, mais pas toujours la dernière valeur |
| VictoriaMetrics avec `-dedup.minScrapeInterval=1ms` | un seul échantillon après la fusion en arrière-plan, mais c'est **la plus grande valeur**, pas la dernière envoyée |

Un doublon à valeur identique est sans effet sur un graphique, mais fausse `sum_over_time` et
`count_over_time`. Pour VictoriaMetrics, lancez-la avec `-dedup.minScrapeInterval=1ms`. Limite : une valeur
corrigée **plus basse** que l'ancienne n'est pas retenue (la plus haute gagne). Pour la corriger, supprimez
**toute** la série concernée dans VictoriaMetrics (`POST /api/v1/admin/tsdb/delete_series?match[]=<série>`,
réponse 204 : tous ses points disparaissent, pas seulement celui à corriger), puis relancez un rattrapage de
tout l'historique ; la valeur plus basse est alors retenue (mesuré).

L'état de l'export (date du dernier passage réussi, séries déjà envoyées) est tenu par le serveur dans
la configuration : l'enregistrer depuis la page le conserve, changer l'URL ou la base le remet à zéro.
Pendant une synchronisation, l'export planifié à intervalle attend la fin de celle-ci : la synchro
lance elle-même l'export en se terminant. Un clic sur **Lancer** pendant une synchronisation envoie
bien les données, mais ne déplace pas le suivi de l'export : le passage suivant renvoie aussi ces
relevés, pour ne rien perdre de ce que la synchro écrivait au même moment.

### Rattrapage d'une période

La section **Rattrapage de l'historique** de la page renvoie une période choisie (dates incluses ;
vides = tout l'historique en base) : relevés quotidiens et courbe selon les cases cochées, avec la
ventilation heures creuses / pleines de la courbe (plages actuelles), sans statistiques. Elle ne change
pas le suivi de l'export incrémental. Utile pour remplir une base vidée ou une nouvelle cible sans
changer l'URL.

```bash
# Équivalent par l'API du client (start et end facultatifs)
curl -X POST "http://localhost:8100/api/export/configs/<id>/backfill" \
  -H "Content-Type: application/json" -d '{"start": "2026-11-01", "end": "2026-11-30"}'

# Ventilation heures creuses / pleines seule, sans la courbe brute (voir Heures creuses et pleines)
curl -X POST "http://localhost:8100/api/export/configs/<id>/backfill" \
  -H "Content-Type: application/json" -d '{"hchp_only": true}'
```

### Bouton Tester

Il envoie une écriture **vide** au même endpoint que l'export (`POST {url}/write?db=<base>`, mêmes
identifiants) : la cible vérifie l'authentification et la base, sans rien enregistrer. Il obtient donc
le même statut que l'écriture réelle pour l'accès, les identifiants et la base. Il ne valide pas le
contenu des points : une cible qui refuse les données elles-mêmes (par exemple InfluxDB, mesure
existante dont un champ a un autre type) passe le test puis refuse l'export, le message d'erreur de
l'export est alors dans les journaux de l'API. En cas de refus du test, le message donne la cause :

| Statut | Cause probable | Correction |
| --- | --- | --- |
| 401 ou 403 | identifiants refusés | InfluxDB 2.x : un **jeton API** en mot de passe ; sinon vérifier utilisateur et mot de passe |
| 404 | base introuvable, ou chemin de l'URL faux | InfluxDB 1.8 : `CREATE DATABASE` ; InfluxDB 2.x : nom exact d'un bucket ; l'URL est celle du service, sans chemin |
| autre | refus de la cible | lire le statut et les journaux de la cible |

Une cible injoignable (URL ou port faux, DNS) donne une erreur de connexion.

### Écrire dans InfluxDB

L'exportateur parle le line protocol d'InfluxDB (`POST {url}/write?db=<base>`) : il écrit aussi dans
une vraie InfluxDB, sans connecteur dédié. Testé avec InfluxDB 1.8.10 et 2.10.1 (écriture puis
relecture des points côté base).

| Champ | InfluxDB 1.8 | InfluxDB 2.x |
| --- | --- | --- |
| **URL VictoriaMetrics ou InfluxDB** | `http://<hôte>:8086` | `http://<hôte>:8086` |
| **Base de données** | une base existante (voir ci-dessous) | le **nom du bucket** |
| **Utilisateur** | si l'authentification est activée | n'importe quelle valeur, **non vide** (sinon le jeton n'est pas envoyé) |
| **Mot de passe** | si l'authentification est activée | un **jeton API** InfluxDB |

- **InfluxDB 1.8** : la base doit être créée avant le premier export, sinon l'écriture échoue en 404 :

  ```bash
  curl -XPOST http://<hôte>:8086/query --data-urlencode "q=CREATE DATABASE myelectricaldata"
  ```

- **InfluxDB 2.x** : l'identifiant et le mot de passe du compte admin sont refusés (401), seul le
  jeton API passe en mot de passe. Une base qui n'est pas le nom d'un bucket donne une erreur 404.
- **Politique de rétention** : ne la mettez pas dans le champ « Base de données » (`enedis/autogen`
  donne une erreur 404 « database not found ») : saisissez le nom de la base seul (`enedis`). L'exportateur n'envoie que le paramètre
  `db`, jamais `rp` : les points partent dans la politique de rétention par défaut de la base.
- Le bouton **Tester** détecte ces deux cas (401 et 404) avant le premier export.
- Dans InfluxDB, les données gardent la forme mesure + champs (`electricity_consumption`, champ
  `value_kwh`) au lieu des noms de séries VictoriaMetrics décrits plus bas.
- La section **Métriques VictoriaMetrics** de la page relit aussi InfluxDB 1.8 et 2.x : elle reconnaît
  InfluxDB à l'en-tête `X-Influxdb-Version` et l'interroge en InfluxQL (`/query`, même base ou bucket,
  mêmes identifiants ; en 2.x, le jeton doit avoir le droit de **lecture** sur le bucket). Elle affiche
  le dernier point de chaque série, sous les mêmes noms que VictoriaMetrics (`electricity_consumption_value_kwh`).
  Un refus (jeton, base inconnue, serveur injoignable) s'affiche en erreur avec le geste à faire,
  jamais en liste vide.
- Les mesures (`electricity_*`) ne sont pas celles du client V1 (`consumption`,
  `consumption_detail`…) : les tableaux Grafana V1 ne les lisent pas. Correspondance et solutions
  dans [Migrer depuis la V1](../migration-v1.md#mqtt-influxdb-et-grafana).

---

## Métriques exportées

### Ce qui est envoyé

À chaque export, l'exportateur écrit en line protocol des **mesures** avec des **tags** et des
**champs**. VictoriaMetrics range chaque champ dans une série nommée `<mesure>_<champ>` et ajoute le
label `db` :

```text
# line protocol envoyé
electricity_consumption,granularity=daily,usage_point_id=12345678901234 value_wh=12000i,value_kwh=12.0 1733266800000000000

# séries obtenues dans VictoriaMetrics
electricity_consumption_value_wh{db="myelectricaldata",granularity="daily",usage_point_id="12345678901234"} 12000
electricity_consumption_value_kwh{db="myelectricaldata",granularity="daily",usage_point_id="12345678901234"} 12
```

### Séries

| Série (Wh et kWh) | Labels propres | Contenu |
| --- | --- | --- |
| `electricity_consumption_value_wh` / `_kwh` | `usage_point_id`, `granularity` | Consommation (tout l'historique au premier export, puis les relevés nouveaux ou modifiés, voir [Export incrémental](#export-incrémental-et-rattrapage)), horodatée à la date (ou à l'heure de début du pas de 30 min) |
| `electricity_production_value_wh` / `_kwh` | `usage_point_id`, `granularity` | Production, même découpage |
| `electricity_consumption_energy_wh` / `_energy_kwh`, `electricity_consumption_power_w` | `usage_point_id`, `granularity="detailed"` | Courbe de charge : énergie réelle du pas et puissance moyenne (voir [Courbe de charge : énergie et puissance](#courbe-de-charge--énergie-et-puissance)) |
| `electricity_production_energy_wh` / `_energy_kwh`, `electricity_production_power_w` | `usage_point_id`, `granularity="detailed"` | Courbe de production, mêmes champs |
| `electricity_stats_value_wh` / `_kwh` | `usage_point_id`, `direction`, `period` | Totaux de l'année (période d'analyse, voir plus bas), du mois et de la semaine en cours |
| `electricity_linear_value_wh` / `_kwh` | `usage_point_id`, `direction`, `offset` | Totaux sur 12 mois glissants (`year`), puis sur les 3 fenêtres de 12 mois précédentes |
| `electricity_tempo_value_wh` / `_kwh` | `usage_point_id`, `color`, `period` | Consommation par couleur Tempo, année (période d'analyse) et mois en cours |
| `electricity_hchp_hc_wh` / `_hc_kwh`, `electricity_hchp_hp_wh` / `_hp_kwh` | `usage_point_id` | Consommation en heures creuses et en heures pleines, un point par pas de la courbe de charge (voir [Heures creuses et pleines](#heures-creuses-et-pleines)) |
| `electricity_hchp_stats_hc_wh` / `_hc_kwh`, `electricity_hchp_stats_hp_wh` / `_hp_kwh` | `usage_point_id`, `period` | Totaux heures creuses et heures pleines d'hier, de la semaine, du mois et de l'année (période d'analyse) |

| Série | Labels propres | Contenu |
| --- | --- | --- |
| `tempo_color_color_value` | `day` | Couleur Tempo : 1 bleu, 2 blanc, 3 rouge, 0 inconnue |
| `tempo_days_total` | `color` | Jours de la couleur dans la saison (1er septembre au 31 août), jusqu'à aujourd'hui inclus |
| `tempo_days_remaining` | `color` | Jours restants, demain déduit dès que sa couleur est annoncée : `quota - total` vaut alors un jour de plus pour cette couleur |
| `tempo_days_quota` | `color` | Quota de la saison (300 bleus, 301 si elle contient un 29 février, 43 blancs, 22 rouges) |
| `ecowatt_level` | `day`, `date` | Niveau EcoWatt du jour (1 vert, 2 orange, 3 rouge) |
| `ecowatt_hourly_level` | `day`, `hour` | Niveau EcoWatt heure par heure |

`tempo_color_color` existe aussi mais vaut toujours 0 : VictoriaMetrics ne garde pas la valeur texte
du champ `color`. Utiliser `tempo_color_color_value`.

Les séries `tempo_*` et `ecowatt*` sont globales (sans `usage_point_id`) et horodatées au moment de
l'export, comme les `electricity_stats`, `electricity_linear` et `electricity_tempo`.

### Labels

| Label | Valeurs |
| --- | --- |
| `db` | valeur du champ **Base de données** (`myelectricaldata` par défaut), sur toutes les séries |
| `usage_point_id` | identifiant du point de livraison (PDL) |
| `granularity` | `daily` (un point par jour) ou `detailed` (un point par pas de la courbe de charge, 30 min le plus souvent) |
| `direction` | `consumption` ou `production` |
| `period` | `this_year`, `this_month`, `this_week` (`electricity_tempo` : les deux premiers ; `electricity_hchp_stats` : les trois et `yesterday`) |
| `offset` | `year`, `year_1`, `year_2`, `year_3` |
| `color` | `BLUE`, `WHITE`, `RED` |
| `day` | `today`, `tomorrow` (Tempo) ; `j0`, `j1`, `j2` (EcoWatt) |
| `date` | date du signal EcoWatt (`2026-12-04`) |
| `hour` | heure du signal EcoWatt (`0` à `23`) |

### Année en cours (`period="this_year"`)

`electricity_stats{period="this_year"}` et `electricity_tempo{period="this_year"}` partent du début de la
**période d'analyse** choisie dans **Préférences** (année Tempo, glissante, calendaire ou date personnalisée),
comme les exports Home Assistant et MQTT, jusqu'à la veille. Tant qu'aucune période n'y a été choisie, c'est le
1er janvier (année civile), comme avant.

### Jour connu par sa seule courbe

Enedis livre souvent la courbe de charge de la veille avant son relevé quotidien. Comme Home Assistant, un jour
sans relevé quotidien mais dont la courbe couvre toute la journée compte le total de sa courbe dans
`electricity_stats` (`this_year`, `this_month`, `this_week`) et `electricity_tempo` (`this_year`, `this_month`).
Dès que le relevé quotidien arrive, il remplace ce total : la valeur peut alors bouger de quelques Wh (arrondi
de la courbe). Une courbe incomplète ne compte pas. Pour Tempo, ce jour compte pour la couleur de sa date
civile, comme un relevé quotidien.

Le mois (`this_month`), la semaine (`this_week`), les fenêtres de 12 mois (`electricity_linear`) et les jours
Tempo de la saison (`tempo_days`, du 1er septembre au 31 août, fixés par la réglementation) n'en dépendent pas.

:::warning Marche dans l'historique
Choisir ou changer la période d'analyse déplace le début de `period="this_year"` : la série fait une marche à
l'export suivant, sans nouvelle série ni nouveau label. Une installation qui avait déjà enregistré une période
avant cette version voit cette marche à la mise à jour.

La prise en compte des jours connus par leur seule courbe fait aussi une marche, à la mise à jour, pour toutes
les installations (période choisie ou non) : `this_year`, `this_month` et `this_week` gagnent les jours dont seul
le relevé quotidien manquait, le plus souvent la veille.
:::

### Courbe de charge : énergie et puissance

Enedis livre la courbe de charge en **puissance moyenne** (W) sur chaque pas (30 min le plus souvent). Les
champs historiques `value_wh` et `value_kwh` de `granularity="detailed"` portent cette puissance telle quelle,
en W et en kW, et **non l'énergie du pas** : un pas de 30 min à 1000 W vaut 500 Wh, mais il est exporté
`value_wh=1000`. Les relevés `granularity="daily"` ne sont pas concernés (ils sont déjà en Wh).

Chaque point de la courbe porte donc trois champs de plus :

```text
# line protocol envoyé, pas de 30 min à 1000 W
electricity_consumption,granularity=detailed,usage_point_id=12345678901234 value_wh=1000i,value_kwh=1.0,energy_wh=500.0,energy_kwh=0.5,power_w=1000i 1733266800000000000
```

| Champ | Contenu | Type |
| --- | --- | --- |
| `energy_wh` / `energy_kwh` | Énergie réelle du pas : puissance × durée du pas / 60, le même calcul que Home Assistant, MQTT et les [heures creuses et pleines](#heures-creuses-et-pleines) | toujours décimal (0.0 compris) |
| `power_w` | Puissance moyenne du pas (W), la valeur que porte aussi `value_wh` | toujours entier |

- **Pas** : celui que déclare Enedis pour chaque relevé ; à défaut, il est déduit des horaires de la journée
  entière (30 min, 1 h…), même quand seul un pas de la journée est renvoyé par l'export incrémental.
- **`value_wh` et `value_kwh` restent** inchangés pour ne pas casser les tableaux existants. Leur retrait
  sur la courbe de charge est annoncé : passez vos tableaux sur `energy_kwh` (énergie) ou `power_w`
  (puissance).
- **Pas de rattrapage** : les nouveaux champs ne sont écrits que pour les points exportés à partir de la
  version qui les introduit (versions postérieures à la 2.59.0) : relevés nouveaux ou modifiés, ou tout
  l'historique d'une série exportée pour la première fois. Un [rattrapage](#rattrapage-dune-période) manuel les
  remplirait sur l'historique, mais sur VictoriaMetrics il **réécrit aussi `value_wh`** et crée des
  [doublons](#points-réécrits-et-doublons) ; InfluxDB, qui remplace un point réécrit, n'a pas ce souci.

### Heures creuses et pleines

Pour un PDL en heures creuses / heures pleines (ou Tempo, Zen Flex, offre à jours entièrement creux), chaque
point de la courbe de charge est ventilé en heures creuses et en heures pleines, comme dans Home Assistant et
MQTT :

```text
# line protocol envoyé, un point par pas de la courbe, au même horodatage que electricity_consumption{granularity="detailed"}
electricity_hchp,usage_point_id=12345678901234 hc_wh=500.0,hp_wh=0.0,hc_kwh=0.5,hp_kwh=0.0 1733266800000000000
```

- **Énergie du pas** : la courbe donne une puissance moyenne (W) ; `hc_wh + hp_wh` est l'énergie du pas
  (puissance × durée). Le pas est celui que déclare Enedis pour chaque relevé, comme dans Home Assistant et
  MQTT ; à défaut, il est déduit des horaires de la journée (30 min, 1 h…).
- **Au prorata** : un pas à cheval sur le début ou la fin d'une plage (23h32-5h32 sur une courbe 30 min) est
  partagé selon ses minutes creuses (28/30 et 2/30).
- **Deux champs toujours écrits**, 0 compris : `sum_over_time(electricity_hchp_hc_kwh[1d])` donne directement
  la consommation creuse du jour.
- **Agrégats** : `electricity_hchp_stats` (`period` = `yesterday`, `this_week`, `this_month`, `this_year`) porte
  les mêmes chiffres que les capteurs HC/HP de Home Assistant et de MQTT (kWh arrondis à 2 décimales,
  `this_year` = période d'analyse), recalculés à chaque export.
- **EJP** : `hc_*` porte les heures normales et `hp_*` la pointe (cf. [EJP](home-assistant.md#ejp)). Un jour
  d'hiver absent du calendrier n'est pas envoyé : il est retenu et part, une seule fois, quand le calendrier le
  connaît. Les points déjà envoyés avant la mise à jour gardent leur ancienne ventilation.
- **Une mesure à part** : la ventilation n'ajoute ni tag ni champ à `electricity_consumption` et
  `electricity_stats`, les tableaux existants ne doublent pas.

Requêtes :

```promql
# Heures creuses et pleines par jour (VictoriaMetrics)
sum by (usage_point_id) (sum_over_time(electricity_hchp_hc_kwh[1d]))
sum by (usage_point_id) (sum_over_time(electricity_hchp_hp_kwh[1d]))
```

```sql
-- InfluxDB (InfluxQL)
SELECT sum("hc_kwh") AS "HC", sum("hp_kwh") AS "HP" FROM "electricity_hchp"
WHERE time > now() - 30d GROUP BY time(1d) tz('Europe/Paris')
```

Limites :

- **Plages actuelles sur tout l'historique** : comme la V1, Home Assistant et MQTT, la ventilation suit les
  plages d'heures creuses enregistrées aujourd'hui, y compris pour les années passées.
- **Changement de plages** (ou sélection d'une offre Tempo, comptée de 22h à 6h) : toute la ventilation
  repart à l'export suivant. InfluxDB remplace les points.
  VictoriaMetrics les garde **en double** (voir [Points réécrits et doublons](#points-réécrits-et-doublons)) :
  mesuré sur la v1.158, deux échantillons par pas, une requête peut rendre l'ancienne valeur et
  `sum_over_time` compte les deux. Sur VictoriaMetrics, après avoir changé les plages :
  1. laisser passer un export (ou cliquer **Lancer**) : il envoie la nouvelle ventilation ;
  2. supprimer la ventilation de **ce PDL et de cette base** seulement (une instance VictoriaMetrics peut
     servir plusieurs clients) :
     `POST /api/v1/admin/tsdb/delete_series` avec
     `match[]={__name__=~"electricity_hchp_h.*",usage_point_id="<PDL>",db="<Base de données>"}` ;
  3. la renvoyer par le **rattrapage de la ventilation seule** (`{"hchp_only": true}`, voir
     [Rattrapage d'une période](#rattrapage-dune-période)). Le rattrapage ordinaire renverrait aussi la courbe
     brute, en double à son tour ; l'export suivant, lui, ne renverrait plus rien.

  Mesuré : nouvelle ventilation relue sur tous les pas.
- **Règles propres à une offre** : une offre sélectionnée avec ses propres jours réduits ou horaires (EDF Zen Week-End
  HC/HP, Enercoop FlexiWatt…) est ventilée comme dans Home Assistant (tableau :
  [Règles propres à une offre](home-assistant.md#règles-propres-à-une-offre)). À la mise à jour qui apporte ces règles,
  seuls les **nouveaux relevés** les suivent : l'historique n'est pas renvoyé, car VictoriaMetrics le
  garderait en double. Les agrégats `electricity_hchp_stats`, recalculés à chaque export, suivent tout de suite les
  nouvelles règles et peuvent donc différer de la somme des anciens pas. Pour ventiler aussi le passé :
  - InfluxDB : lancer le rattrapage de la ventilation seule (`{"hchp_only": true}`), les points sont remplacés ;
  - VictoriaMetrics : supprimer d'abord la ventilation de ce PDL et de cette base (étape 2 ci-dessus), puis lancer le
    même rattrapage. Il ne renvoie que ce que contient la base locale.

  Ensuite, un changement d'offre ou de plages renvoie tout l'historique, comme ci-dessus. Seule exception : passer de
  HC/HP à FlexiWatt 2 saisons, ou à Zen Week-End HC/HP, avant le premier export qui suit la mise à jour. L'ancienne
  ventilation est alors gardée, le même rattrapage la corrige.
- **Sans plage d'heures creuses habituelle** : même règle que dans Home Assistant (tableau :
  [Heures pleines / heures creuses](home-assistant.md#heures-pleines--heures-creuses)). À la mise à jour qui l'apporte,
  seuls les **nouveaux relevés** la suivent, pour la même raison. Sont concernés OHM Week-end sans plage ni jour coché, et les
  heures creuses saisonnières avec des jours cochés (relevés d'avant leur date de début, ou d'une saison laissée vide). Le
  passé se corrige par le même rattrapage que ci-dessus. Il sert aussi dans un cas que l'export ne voit pas : avec des
  heures creuses saisonnières et des jours cochés, ajouter ou retirer ensuite 22h-6h comme plage habituelle ne renvoie pas
  l'historique.
- **Sans ventilation** : contrat BASE, offre HC/HP ordinaire sans plage d'heures creuses ni jour entièrement HC (aucune
  ligne `electricity_hchp`), PDL en
  production seule, case **Données détaillées** décochée, ou jours sans courbe de charge (un relevé quotidien
  ne se ventile pas).
- **Volume** : la première ventilation envoie autant de lignes que la courbe de charge (environ 17 500 par an
  et par PDL). Vérifier la rétention de VictoriaMetrics avant (voir
  [Avant le premier export](#avant-le-premier-export--la-rétention-de-la-cible)).
- **Courbe horaire sans pas déclaré** : les agrégats `electricity_hchp_stats`, comme Home Assistant, comptent
  30 min par point dont Enedis ne déclare pas le pas, alors que `electricity_hchp` déduit le pas des horaires :
  sur une courbe horaire importée sans pas, les deux peuvent différer.

### PDL en production seule

Un PDL sans consommation (`has_consumption` à faux, par exemple un point de production seule) n'écrit
plus que sa production : ni `electricity_consumption`, ni `electricity_stats` ou `electricity_linear` de
`direction="consumption"`, ni `electricity_tempo`. La règle vaut pour l'export lancé depuis l'interface et
pour l'export périodique du planificateur, vers VictoriaMetrics comme vers InfluxDB 1.8 ou 2.x.

Les séries déjà écrites par les versions précédentes restent dans la base : l'export n'efface rien. Leur
historique s'arrête au dernier export ; pour les retirer, passer par l'API de suppression de la cible
(`/api/v1/admin/tsdb/delete_series` sur VictoriaMetrics, par exemple).

Un PDL absent de la base locale garde le comportement par défaut : consommation active.

---

## API utilisée

L'exportateur écrit en **line protocol InfluxDB** sur `POST {url}/write?db=<base>`
(`Content-Type: text/plain`, authentification basique si configurée), par lots de 5000 lignes
séparés d'une pause de 250 ms, sur une seule connexion par export.
VictoriaMetrics accepte ce format sur `/write`, sans configuration.

```bash
# Écriture manuelle, équivalente à une ligne de l'export
curl -X POST "http://localhost:8428/write?db=myelectricaldata" \
  -H "Content-Type: text/plain" \
  --data-binary 'electricity_consumption,usage_point_id=12345678901234,granularity=daily value_wh=15200i,value_kwh=15.2'
```

La page **VictoriaMetrics** relit ensuite les séries par l'API Prometheus de VictoriaMetrics
(`/api/v1/label/__name__/values`, puis `/api/v1/query`), sur une fenêtre de 30 ans (tout l'historique
exportable, même avec un `-retentionPeriod` long) : le listage part de `start` = maintenant moins 30 ans
(sans lui, VictoriaMetrics ne rend que les noms vus depuis la veille), et chaque série est lue par
`last_over_time(…[10950d])` pour la valeur et `tlast_over_time(…[10950d])` pour l'horodatage réel du
point (une requête instantanée rendrait l'heure de la requête). Un point de courbe vieux de plusieurs
jours est donc relu avec sa vraie date. La lecture des valeurs est encadrée par deux lectures des
horodatages : si un export en cours ajoute un point entre les deux, la série est relue (3 essais), et
signalée « Lecture instable (export en cours) » plutôt qu'affichée avec une valeur et une date qui ne
vont pas ensemble. Une réponse qui porte l'en-tête
`X-Influxdb-Version` désigne InfluxDB, relu en InfluxQL (`SHOW MEASUREMENTS`, puis le dernier point
de chaque série). Un listage illisible ou refusé est une erreur affichée, jamais une liste vide.

---

## Dashboards Grafana

Datasource de type Prometheus pointant sur VictoriaMetrics (`http://victoriametrics:8428`).

#### Consommation journalière (kWh)

```promql
sum by (usage_point_id) (electricity_consumption_value_kwh{granularity="daily"})
```

Les séries de consommation et de production portent la date de la mesure (hier au plus tard) : elles
s'affichent dans un panneau « Time series », mais une requête instantanée (panneau « Stat ») ne les
voit pas au-delà de 5 minutes. Pour la dernière valeur connue :

```promql
sum by (usage_point_id) (last_over_time(electricity_consumption_value_kwh{granularity="daily"}[2d]))
```

#### Consommation au pas de la courbe de charge

```promql
# Énergie de chaque pas (kWh)
electricity_consumption_energy_kwh{granularity="detailed"}
# Puissance moyenne de chaque pas (W)
electricity_consumption_power_w{granularity="detailed"}
# Énergie des 24 heures qui précèdent chaque point du graphique (kWh, fenêtre glissante)
sum by (usage_point_id) (sum_over_time(electricity_consumption_energy_kwh{granularity="detailed"}[1d]))
```

`[1d]` est une fenêtre glissante, pas une journée civile : à midi, elle additionne la fin de la veille et le
matin du jour. Pour la consommation d'un jour civil, prenez la série `granularity="daily"` (plus haut). Sur
VictoriaMetrics sans `-dedup.minScrapeInterval=1ms`, un pas réécrit compte deux fois dans `sum_over_time`
(voir [Points réécrits et doublons](#points-réécrits-et-doublons)).

`electricity_consumption_value_kwh{granularity="detailed"}` est une puissance en kW, pas une énergie : ne pas
la sommer (voir [Courbe de charge : énergie et puissance](#courbe-de-charge--énergie-et-puissance)).

#### Totaux du mois en cours

```promql
electricity_stats_value_kwh{period="this_month"}
```

#### Consommation Tempo de l'année par couleur

```promql
sum by (color) (electricity_tempo_value_kwh{period="this_year"})
```

#### Jours Tempo restants

```promql
tempo_days_remaining
```

### Alertes Grafana

#### Alerte Tempo Rouge demain

```yaml
# Grafana alerting rule
alert: TempoRouge
expr: tempo_color_color_value{day="tomorrow"} == 3
for: 0m
labels:
  severity: warning
annotations:
  summary: "Jour Tempo Rouge"
  description: "Demain est un jour Tempo Rouge, réduisez votre consommation"
```

#### Alerte EcoWatt

```yaml
alert: EcoWattAlerte
expr: ecowatt_level{day="j1"} >= 2
for: 0m
labels:
  severity: warning
annotations:
  summary: "Alerte EcoWatt niveau {{ $value }}"
```

Ces séries ne sont réécrites qu'à chaque export : une règle d'alerte doit tolérer l'intervalle entre
deux exports (par exemple `last_over_time(tempo_color_color_value{day="tomorrow"}[1d]) == 3`).

---

## Rétention des données

VictoriaMetrics supporte une rétention configurable :

```bash
# Docker avec rétention 2 ans
docker run -d -p 8428:8428 \
  -v vmdata:/victoria-metrics-data \
  victoriametrics/victoria-metrics \
  -retentionPeriod=24M
```

---

## Architecture cluster

Pour une haute disponibilité :

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                      CLUSTER VICTORIAMETRICS                                │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  MyElectricalData                   VictoriaMetrics Cluster                 │
│                                                                             │
│  ┌─────────────┐                    ┌─────────────────────┐                 │
│  │ Exporter    │                    │ vminsert (write)    │                 │
│  │             │───────────────────▶│   ↓                 │                 │
│  └─────────────┘                    │ vmstorage (x3)      │                 │
│                                     │   ↓                 │                 │
│  ┌─────────────┐                    │ vmselect (read)     │                 │
│  │ Grafana     │◀───────────────────│                     │                 │
│  └─────────────┘                    └─────────────────────┘                 │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

En cluster, l'écriture passe par vminsert, qui reçoit le line protocol sous
`/insert/<compte>/influx/write` : renseigner l'URL `http://<vminsert>:8480/insert/0/influx`
(l'exportateur y ajoute `/write`). La page VictoriaMetrics relit les séries sous `{url}/api/v1/...`,
chemin que vminsert ne sert pas : la section Métriques affiche alors une erreur qui renvoie vers
vmselect, et la relecture se fait dans Grafana, branché sur vmselect
(`http://<vmselect>:8481/select/0/prometheus`).

---

## Dépannage

### Erreur "Connection refused"

- Vérifier que VictoriaMetrics est démarré
- Vérifier le port (8428 par défaut)
- Si sur l'hôte Docker, utiliser `host.docker.internal`

### Le test échoue en 401, 403 ou 404

Voir [Bouton Tester](#bouton-tester) : identifiants ou jeton refusés (401, 403), base ou
bucket introuvable (404).

### Erreur "400 Bad Request"

- La cible a refusé le contenu du line protocol : lire ses journaux, qui citent la ligne rejetée
- Vérifier que l'URL pointe bien sur VictoriaMetrics ou InfluxDB (l'exportateur y ajoute `/write`)

### Données non visibles dans Grafana

- Vérifier que la datasource est configurée
- Attendre au moins 30 secondes après l'export : par défaut, VictoriaMetrics ne rend pas aux
  requêtes les points écrits depuis moins de 30 secondes (`-search.latencyOffset`)
- Vérifier la plage de temps dans Grafana : la consommation est horodatée à sa date, pas au moment
  de l'export
- Un trou dans l'historique : le combler par le [Rattrapage d'une période](#rattrapage-dune-période)

### Test de l'API

```bash
# Écrire une métrique test (label db=test)
curl -X POST "http://localhost:8428/write?db=test" \
  -H "Content-Type: text/plain" \
  --data-binary 'myelectricaldata_test,usage_point_id=test value=42'

# La lire (au moins 30 secondes plus tard) : la série s'appelle <mesure>_<champ>
curl "http://localhost:8428/api/v1/query" --data-urlencode 'query=myelectricaldata_test_value{db="test"}'
```

---

## Code source

L'exportateur VictoriaMetrics est implémenté dans :

```
apps/api/src/services/exporters/victoriametrics.py
```

- `test_connection` : écriture vide de contrôle (voir [Bouton Tester](#bouton-tester))
- `run_full_export` : brut incrémental (`_iter_raw_lines`, lecture par mois, curseur `export_state`),
  statistiques, Tempo et EcoWatt (`_build_*_lines`), puis `_send_lines` les envoie par lots de 5000
  sur `POST {url}/write?db=<base>`
- `run_backfill` : brut d'une période, sans toucher au curseur (route `POST /export/configs/{id}/backfill`)
- `store_export_state` : fusion de l'état dans la configuration, abandonnée si la cible a changé entre-temps
- `_to_line_protocol` : une ligne `mesure,tag=valeur champ=valeur horodatage_ns`
- `read_metrics` : relecture pour la page VictoriaMetrics ; détecte InfluxDB (`X-Influxdb-Version`),
  relit VictoriaMetrics en PromQL sur 30 ans (`last_over_time` encadré par deux `tlast_over_time`, appariés par labels) et InfluxDB en InfluxQL (`_read_influx_metrics`) ; 0 métrique avec
  une erreur = `success: false`
