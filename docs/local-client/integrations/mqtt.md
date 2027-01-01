# Intégration MQTT

## Vue d'ensemble

L'intégration MQTT permet de publier vos données vers n'importe quel broker MQTT compatible. Idéal pour l'intégration avec des systèmes domotiques, Node-RED, ou d'autres applications IoT.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        INTÉGRATION MQTT                                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  MyElectricalData Client          Broker MQTT                               │
│  ━━━━━━━━━━━━━━━━━━━━━━           ━━━━━━━━━━━━                              │
│                                                                             │
│  ┌─────────────┐                  ┌─────────────────────────┐               │
│  │ PostgreSQL  │                  │  Topics                 │               │
│  │             │                  │                         │               │
│  │ consumption │───────────────▶  │  med/pdl/consumption/*  │               │
│  │ production  │  PUBLISH         │  med/pdl/production/*   │               │
│  │ tempo       │                  │  med/tempo/today        │               │
│  │ ecowatt     │                  │  med/ecowatt/today      │               │
│  └─────────────┘                  └─────────────────────────┘               │
│                                          │                                  │
│                                          ▼                                  │
│                                   ┌─────────────┐                           │
│                                   │ Subscribers │                           │
│                                   │ HA/NR/...   │                           │
│                                   └─────────────┘                           │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Prérequis

1. Broker MQTT accessible (Mosquitto, EMQX, HiveMQ, etc.)
2. Accès réseau entre le client MyElectricalData et le broker

### Brokers recommandés

| Broker | Type | Notes |
|--------|------|-------|
| **Mosquitto** | Open-source | Léger, idéal pour Raspberry Pi |
| **EMQX** | Open-source | Scalable, UI admin |
| **HiveMQ** | Commercial | Cloud ou self-hosted |

---

## Configuration

Dans l'interface web : **Exporter** > **MQTT**, puis **Tester la connexion** et **Sauvegarder**.
L'export se lance à la main depuis cette page, ou automatiquement : la section **Planification automatique** prend un intervalle en minutes (15 minimum, vide = manuel). Un export planifié publie les mêmes topics que l'export manuel ; il se relance aussi après chaque synchronisation des PDL, et son dernier statut s'affiche sur la page.

| Champ | Défaut | Description |
|-------|--------|-------------|
| `broker` | | Nom d'hôte ou IP du broker (ex. `mosquitto`, `192.168.1.10`), sans `mqtt://` |
| `port` | `1883` | Port du broker (8883 en TLS en général) |
| `username`, `password` | | Identifiants (facultatifs) |
| `use_tls` | `false` | Connexion TLS |
| `topic_prefix` | `myelectricaldata` | Préfixe des topics |
| `qos` | `0` | Niveau de QoS (0, 1 ou 2) |
| `retain` | `true` | Messages retenus par le broker |

### Données à exporter

Trois cases choisissent ce qui est publié **en plus** des statistiques, de Tempo, de Zen Flex et d'EcoWatt
(toujours publiés) :

| Case | Défaut | Topics |
|------|--------|--------|
| **Quotidien consommation** | cochée | `{prefix}/{pdl}/consumption/daily` |
| **Quotidien production** | cochée | `{prefix}/{pdl}/production/daily` |
| **Courbe de charge** | décochée | `{prefix}/{pdl}/consumption/detailed` et `{prefix}/{pdl}/production/detailed` |

Une case décochée **vide** ses topics à chaque export : message vide retenu, même avec l'option Retain
désactivée, pour effacer sur le broker la dernière valeur retenue.

Les trois cases sont **indépendantes** : **Courbe de charge** publie les courbes de consommation et de
production même quand **Quotidien consommation** ou **Quotidien production** est décochée. C'est un écart
assumé par rapport à l'export planifié [VictoriaMetrics / InfluxDB](victoriametrics.md), où la courbe détaillée d'une
direction exige aussi la case de cette direction (consommation ou production). Ici, chaque case gouverne
ses topics, et eux seuls : les statistiques (`stats`), Tempo, Zen Flex et EcoWatt ne dépendent d'aucune case.

Une configuration MQTT créée avant cette version garde les valeurs déjà enregistrées (par défaut : quotidien
coché, courbe décochée) : elle publie le quotidien dès la mise à jour, et la courbe seulement si la case
**Courbe de charge** est cochée. Une configuration enregistrée autrefois avec les données détaillées
(case présente jusqu'à la version 2.22) publie donc la courbe dès la mise à jour : décocher la case si ce
n'est pas voulu.

---

## Topics publiés

### Structure des topics

```
{prefix}/{pdl}/consumption/stats
{prefix}/{pdl}/consumption/daily      (case Quotidien consommation)
{prefix}/{pdl}/consumption/detailed   (case Courbe de charge)
{prefix}/{pdl}/production/stats
{prefix}/{pdl}/production/daily       (case Quotidien production)
{prefix}/{pdl}/production/detailed    (case Courbe de charge)
{prefix}/{pdl}/power/stats
{prefix}/tempo/today
{prefix}/tempo/tomorrow
{prefix}/tempo/remaining
{prefix}/zen_flex/today
{prefix}/zen_flex/tomorrow
{prefix}/zen_flex/remaining
{prefix}/ecowatt/today
{prefix}/status
```

### Totaux et ventilation HP/HC

Le topic `{prefix}/{pdl}/consumption/stats` publie les totaux de consommation en kWh :
`yesterday_kwh`, `this_week_kwh`, `this_month_kwh` et `this_year_kwh`.

Pour un contrat à heures creuses disposant de données détaillées (30 min), il contient aussi
`{periode}_hp_kwh` et `{periode}_hc_kwh`, avec `{periode}` valant `yesterday`, `this_week`,
`this_month` ou `this_year` (par exemple `this_month_hp_kwh`). Seule l'année suit la période d'analyse :
`this_month_*` est toujours le mois civil entier, même quand la période d'analyse commence en cours de mois.
L'offre sélectionnée dans le client décide de l'option (Heures Creuses, Tempo...), avant celle de la passerelle ;
une offre à prix unique garde une ventilation HC/HP existante, et une offre Tempo compte ses heures creuses de
22h à 6h (détail : [Home Assistant](home-assistant.md)).
Une offre sélectionnée qui a ses propres règles les suit aussi : jours fériés chez EDF et Enercoop, horaires fixés par
Enercoop, week-end entièrement creux (tableau :
[Règles propres à une offre](home-assistant.md#règles-propres-à-une-offre)). Ces totaux sont recalculés à chaque
export : après la mise à jour qui apporte ces règles, ils les suivent sur toute leur période, sans rien à refaire.
Un créneau à cheval sur une limite d'heures creuses (plage 23h32-5h32, par exemple) est réparti au
prorata des minutes.

Pour un PDL en **EJP**, `{periode}_hc_kwh` porte les heures normales et `{periode}_hp_kwh` la pointe
(cf. [EJP](home-assistant.md#ejp)) ; ces clés sont absentes tant qu'un jour de la période manque au calendrier.

Les clés HP/HC sont **absentes** du topic pour un contrat Base, pour une offre HC/HP ordinaire sans plage d'heures
creuses ni jour entièrement HC renseigné (Tempo, OHM Week-end et EDF Zen Week-End HC/HP :
22h-6h par défaut), ou tant que la courbe de charge 30 min n'a pas été collectée : la ventilation
est calculée à partir de la courbe, jamais des seuls totaux journaliers.

`this_week_*` couvre du lundi à la veille : le lundi, les valeurs de la semaine valent donc 0, HP/HC compris.
Comme Enedis livre la courbe avant le relevé quotidien, `this_week_hp_kwh` + `this_week_hc_kwh` peut compter
un jour de plus que `this_week_kwh` tant que le relevé quotidien de la veille n'est pas arrivé.

`{prefix}/{pdl}/production/stats` publie `yesterday_kwh`, `this_month_kwh` et `this_year_kwh` pour la production.

Les valeurs `this_year_*` partent du début de la **période d'analyse** choisie dans **Préférences** (année
Tempo, glissante, calendaire ou date personnalisée). Tant qu'aucune période n'y a été choisie, c'est le
1er janvier (année civile).

`{prefix}/{pdl}/power/stats` publie la puissance maximale du jour le plus récent des 31 derniers :
`date`, `event_time`, `value_va`, `value_kva`, `subscribed_power_kva` (votre saisie sur la carte du PDL, sinon la puissance du contrat Enedis),
`is_over_subscribed`, `load_ratio_percent`, ainsi que `history` (VA) et `history_kva` par jour.
Rien n'est publié sans historique de puissance maximale.

### Quotidien

`{prefix}/{pdl}/consumption/daily` et `{prefix}/{pdl}/production/daily` publient les **31 derniers jours
présents en base** (du plus ancien au plus récent, en kWh à 3 décimales) :

```json
{
  "pdl": "12345678901234",
  "unit": "kWh",
  "last_date": "2026-10-04",
  "last_value_kwh": 12.345,
  "days": [
    {"date": "2026-09-04", "value_kwh": 9.871},
    {"date": "2026-10-04", "value_kwh": 12.345}
  ]
}
```

Ce n'est pas une fenêtre calendaire : un jour absent n'est pas comblé, et un PDL qui n'a que 3 jours de
données en publie 3. Rien n'est publié tant qu'il n'y a aucun relevé quotidien.

### Courbe de charge

`{prefix}/{pdl}/consumption/detailed` et `{prefix}/{pdl}/production/detailed` publient la courbe du
**dernier jour disponible avant aujourd'hui** (jour de Paris), créneau par créneau :

```json
{
  "pdl": "12345678901234",
  "unit": "kWh",
  "date": "2026-10-04",
  "interval_minutes": 30,
  "points": [
    {"start": "00:00", "value_kwh": 0.5},
    {"start": "00:30", "value_kwh": 0.412},
    {"start": "23:30", "value_kwh": 0.75}
  ]
}
```

- `start` est le **début** du créneau (`00:00` à `23:30` pour un pas de 30 minutes).
- `value_kwh` est l'énergie du créneau : Enedis fournit une puissance moyenne (W), convertie avec le pas
  (`W x interval_minutes / 60 / 1000`).
- `interval_minutes` vient du relevé Enedis, ou à défaut de l'écart entre les horaires : il n'est pas supposé.
- Un jour de changement d'heure compte 46 créneaux (passage à l'heure d'été) au lieu de 48.
- La journée en cours n'est jamais publiée, même partielle.

Enedis livre la courbe avant le relevé quotidien : `consumption/detailed` peut déjà porter la veille
(J-1) quand `consumption/daily` s'arrête encore à l'avant-veille (J-2) : chaque topic publie ce que la base
contient, sans combler l'un par l'autre.

Chaque export republie ces messages (retenus par défaut) : avec un export toutes les 30 minutes, la courbe
d'un jour est republiée telle quelle jusqu'au lendemain.

### PDL en production seule

Un PDL sans consommation (`has_consumption` à faux, par exemple un point de production seule) ne publie
que la production (`production/stats`, `production/daily` et, case cochée, `production/detailed`) : rien sur
`consumption/stats`, `consumption/daily`, `consumption/detailed` ni `power/stats`, quelles que soient les
cases. À chaque export, ces quatre topics reçoivent un message vide **retenu**, même avec l'option Retain désactivée : c'est ce qui
efface sur le broker la dernière valeur retenue par les versions précédentes (sans effet si rien n'était
retenu). Un abonné qui se connecte ensuite ne reçoit donc plus de consommation pour ce PDL.

Un PDL absent de la base locale garde le comportement par défaut : consommation active. Voir aussi
[PDL en production seule](home-assistant.md#pdl-en-production-seule) pour Home Assistant.

### Tempo

| Topic | Payload | Description |
|-------|---------|-------------|
| `{prefix}/tempo/today` | `{"color": "BLUE", "date": "2026-10-05"}` | Couleur du jour (`BLUE`, `WHITE`, `RED` ou `UNKNOWN`) |
| `{prefix}/tempo/tomorrow` | `{"color": "WHITE", "date": "2026-10-06"}` | Couleur du lendemain |
| `{prefix}/tempo/remaining` | `{"blue": 280, "white": 43, "red": 22}` | Jours restants dans la saison (1er septembre au 31 août) |

Jours restants : un jour déjà annoncé (aujourd'hui, demain) est déduit, comme sur la page Tempo et dans Home Assistant.
Le nombre baisse donc dès l'annonce de la couleur du lendemain, pas à minuit. Le quota est de 43 jours blancs, 22 rouges
et 300 bleus (301 quand la saison contient un 29 février).

### Zen Flex

Calendrier de l'offre EDF Zen Week-End Option Flex, publié à chaque export, même quand aucun des
deux jours n'est connu (`UNKNOWN`) : un message retenu de la veille ne survit pas à une synchro en panne.

| Topic | Payload | Description |
|-------|---------|-------------|
| `{prefix}/zen_flex/today` | `{"day_type": "ECO", "date": "2026-10-05"}` | Type du jour (`ECO`, `SOBRIETE`, `BONUS` ou `UNKNOWN`) |
| `{prefix}/zen_flex/tomorrow` | `{"day_type": "UNKNOWN", "date": "2026-10-06"}` | Type du lendemain, `UNKNOWN` tant qu'EDF ne l'a pas publié |
| `{prefix}/zen_flex/remaining` | `{"sobriete": 8, "eco": 80}` | Jours restants dans l'année civile (1er janvier au 31 décembre) |

Jours restants : un jour déjà annoncé (aujourd'hui, demain) est déduit, un jour Bonus compte comme un jour Éco, et les
deux valeurs sont `null` si un jour passé de l'année manque au calendrier. Règles détaillées :
[capteurs Zen Flex de Home Assistant](home-assistant.md#zen-flex).

### EcoWatt

| Topic | Payload | Description |
|-------|---------|-------------|
| `{prefix}/ecowatt/today` | `{"date": "2026-10-05", "level": 1, "level_label": "Vert", "next_hour_level": 1, "message": "...", "timestamp": "..."}` | Niveau de l'heure courante et de l'heure suivante (1 vert, 2 orange, 3 rouge) |

### Statut

`{prefix}/status` publie `{"status": "online", "last_export": "...", "pdls_exported": 2}` à chaque export.

---

## Home Assistant

Cet exporteur publie des topics bruts, sans MQTT Discovery. Pour que les capteurs soient créés
automatiquement dans Home Assistant, utiliser l'exporteur
[Home Assistant](home-assistant.md), qui publie la discovery sur le même broker.

---

## Intégration Node-RED

### Exemple de flow

```json
[
  {
    "id": "mqtt-in",
    "type": "mqtt in",
    "topic": "myelectricaldata/+/consumption/stats",
    "qos": "0",
    "datatype": "json"
  },
  {
    "id": "function",
    "type": "function",
    "func": "msg.payload.pdl = msg.topic.split('/')[1];\nreturn msg;"
  },
  {
    "id": "influxdb-out",
    "type": "influxdb out",
    "measurement": "consumption"
  }
]
```

### Monitoring avec Node-RED

```javascript
// Coût approximatif de la veille (topic {prefix}/{pdl}/consumption/stats)
const consumption = msg.payload.yesterday_kwh;
const tempoColor = global.get('tempo_color') || 'BLUE'; // payload.color de {prefix}/tempo/today

const prices = {
  BLUE: { hp: 0.1609, hc: 0.1296 },
  WHITE: { hp: 0.1894, hc: 0.1486 },
  RED: { hp: 0.7324, hc: 0.1568 }
};

const price = prices[tempoColor].hp; // Simplification
msg.payload.cost = consumption * price;

return msg;
```

---

## QoS et Retain

| QoS | Description |
|-----|-------------|
| **0** | Au plus une fois (défaut) |
| 1 | Au moins une fois |
| 2 | Exactement une fois |

Avec `retain` activé (défaut), le broker conserve le dernier message de chaque topic : un nouvel
abonné reçoit immédiatement la dernière valeur connue. Désactiver `retain` n'efface pas les messages déjà
retenus par un export précédent : les publier sans retain ne remplace pas la valeur conservée par le broker
(à purger côté broker, par exemple `mosquitto_pub -t <topic> -n -r`).

---

## Sécurité

- **Authentification** : renseigner `username` et `password`.
- **TLS** : activer `use_tls` et utiliser le port TLS du broker (souvent 8883). Les certificats
  clients ne sont pas pris en charge.

---

## Dépannage

### Erreur "Connection refused"

- Vérifier que le broker est démarré : `docker logs mosquitto`
- Vérifier le port (1883 par défaut, 8883 pour TLS)
- Si le broker est sur l'hôte Docker, utiliser `host.docker.internal`

### Erreur "Not authorized"

- Vérifier les credentials dans l'URL
- Vérifier les ACL du broker (permissions par topic)
- Consulter les logs du broker

### Messages non reçus

- Vérifier le topic exact (attention aux `/` en début/fin)
- Utiliser un client MQTT pour débugger :
  ```bash
  mosquitto_sub -h localhost -t "myelectricaldata/#" -v
  ```

### Test avec Mosquitto

```bash
# Écouter tous les messages MyElectricalData
mosquitto_sub -h localhost -t "myelectricaldata/#" -v

# Publier un message de test
mosquitto_pub -h localhost -t "myelectricaldata/test" -m "Hello"
```

---

## Code source

L'exportateur MQTT est implémenté dans :

```
apps/api/src/services/exporters/mqtt.py
```

### Exemple de publication

```python
import aiomqtt

class MQTTExporter:
    async def publish(self, topic: str, payload: dict):
        async with aiomqtt.Client(
            hostname=self.host,
            port=self.port,
            username=self.username,
            password=self.password,
        ) as client:
            await client.publish(
                topic=f"{self.prefix}/{topic}",
                payload=json.dumps(payload),
                qos=self.qos,
                retain=self.retain,
            )
```
