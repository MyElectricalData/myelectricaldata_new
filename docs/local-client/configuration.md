# Configuration Mode Client

## Variables d'environnement

Le mode client lit le fichier `.env` à la racine du projet, que Docker Compose charge automatiquement (`cp .env.local-client.example .env`). L'environnement de développement (`make up`, `make dev`) utilise `.env.local-client`.

---

## Configuration obligatoire

### Credentials API MyElectricalData

```bash
# Client ID de votre compte (format: cli_xxxxxxxxx)
MED_CLIENT_ID=cli_xxxxxxxxxxxxxxxxxxxxxxxxx

# Client Secret de votre compte
MED_CLIENT_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

**Où trouver ces valeurs ?**

1. Connectez-vous à [www.v2.myelectricaldata.fr](https://www.v2.myelectricaldata.fr)
2. Allez dans **Paramètres** > **API**
3. Copiez les valeurs **Client ID** et **Client Secret**

---

## Configuration optionnelle

### Réseau et ports

```bash
# Port de l'interface et de l'API (/api), docker-compose.client.yml (défaut: 8100)
CLIENT_PORT=8100

# Deux conteneurs (docker-compose.sqlite.yml, docker-compose.yml) :
# port du frontend (défaut: 8100) et du backend API (défaut: 8181)
CLIENT_FRONTEND_PORT=8100
CLIENT_BACKEND_PORT=8181

# Port PostgreSQL interne, docker-compose.yml seulement (défaut: 5433)
CLIENT_POSTGRES_PORT=5433
```

### Timezone

```bash
# Timezone pour les dates et le scheduler (défaut: Europe/Paris)
TZ=Europe/Paris
```

### Base de données

Le backend lit `DATABASE_URL`, que chaque fichier compose fixe :

| Compose | `DATABASE_URL` |
|---------|----------------|
| `docker-compose.client.yml` (recommandé) | `sqlite+aiosqlite:////app/data/myelectricaldata.db` (fichier dans le volume `myelectricaldata_data`) ; `DATABASE_URL` de `.env` à la place si elle est renseignée (PostgreSQL externe) |
| `docker-compose.sqlite.yml` | `sqlite+aiosqlite:////app/data/myelectricaldata.db` (même volume) |
| `docker-compose.yml` | `postgresql+asyncpg://…@postgres:5432/…`, construite depuis les variables ci-dessous |

En SQLite, aucune variable de base n'est à renseigner. Le backend crée le fichier et son schéma au
premier démarrage, et règle SQLite pour les écritures simultanées du scheduler et de l'interface
(journal WAL, attente de 30 s sur un verrou).

Variables propres à `docker-compose.yml` :

```bash
# Credentials PostgreSQL local (défaut: client/client)
POSTGRES_USER=client
POSTGRES_PASSWORD=client
POSTGRES_DB=client

# Tuning PostgreSQL (pour Raspberry Pi)
POSTGRES_SHARED_BUFFERS=128MB
POSTGRES_WORK_MEM=8MB
```

### Scheduler

Le planning n'est pas configurable : il suit les heures de publication d'Enedis et de RTE (heure de
`TZ`), pour une vingtaine d'appels par jour à la passerelle.

| Synchronisation | Quand |
| --- | --- |
| Données des PDL (conso, production, puissance max, contrat, adresse) | au démarrage, toutes les 30 min de 6h à 9h30 (chaque PDL à partir de son créneau du matin, de 6h à 8h30), puis 12h et 18h |
| Exports planifiés (Home Assistant, MQTT, VictoriaMetrics) | après chaque synchronisation des PDL, et à leur propre intervalle |
| Tempo | toutes les heures de 7h à 23h, tant que la couleur du lendemain est inconnue |
| Zen Flex | toutes les 15 min de 6h à 23h, tant que le lendemain est inconnu ou que l'historique a des trous |
| EJP | toutes les 15 min de 6h à 23h, tant qu'un jour de saison manque jusqu'à aujourd'hui |
| Capteurs Tempo Home Assistant (MED-195) | republiés à 6h et 22h **heure de Paris** (changement de journée Tempo et de période HP/HC), sans gigue, et une minute après le démarrage ; indépendant de `TZ` |
| EcoWatt | 17h, vendredi 12h15, et 8h30 / 20h30 si J+3 est incomplet |
| Consommation France | 8h, 14h, 20h |
| Prévisions de production | 9h, 21h |

**Calendriers à la demande** (issue #272) : Tempo, Zen Flex et EJP ne sont synchronisés par le planificateur
que si quelque chose les lit en tâche de fond :

| Calendrier | Synchronisé si au moins un de ces lecteurs est actif |
| --- | --- |
| Tempo | export Home Assistant avec MQTT et le groupe **RTE Tempo** ou **EDF Tempo** coché ; export MQTT ; export VictoriaMetrics avec `export_tempo` ; PDL actif en option Tempo (Energy Dashboard) ; PDL en Tempo, même inactif, lu par un export Home Assistant activé |
| Zen Flex | export Home Assistant avec MQTT et le groupe **EDF Zen Flex** coché ; export MQTT ; PDL actif sur une offre EDF Zen Flex ; PDL sur cette offre, même inactif, lu par un export Home Assistant activé |
| EJP | PDL actif en EJP (offre choisie ou option du compteur) ; PDL en EJP, même inactif, lu par un export Home Assistant, MQTT ou VictoriaMetrics activé |

Sinon le passage est sauté sans appel à la passerelle (`[SCHEDULER] Tempo : aucun lecteur planifié` dans
les logs, une fois en info). Les pages **Tempo**, **Zen Flex**, **Simulateur** et **Consommation en euros**
restent à jour, comme la page **Consommation (kWh)** d'un PDL en EJP : à leur ouverture, si le calendrier n'est pas
à jour (lendemain inconnu, historique Zen Flex incomplet, jour EJP manquant), le client le demande à la passerelle, au plus une fois par heure et par calendrier. La page attend
cette mise à jour 5 secondes au plus : passerelle lente ou injoignable, elle s'affiche avec les données locales
et le calendrier complété apparaît au rechargement suivant. Si la passerelle pend (délai de 60 s du client),
chaque ouverture attend ces 5 secondes pendant la minute que dure la tentative, puis plus rien jusqu'à l'heure
suivante. Le bouton d'actualisation de ces pages reste immédiat.

**Gigue** (MED-164) : chaque passage est retardé d'un tirage aléatoire de 0 à 10 minutes (0 à 5 minutes pour la synchronisation fréquente de Zen Flex), jamais en avance. Sans cela, tous les clients auto-hébergés appelaient la passerelle à la même seconde (811 appels en une minute à 21h) et la saturaient. Les créneaux ci-dessus sont donc des **débuts de fenêtre** : une synchronisation prévue à 21h peut partir jusqu'à 21h10. Elle n'agit qu'à partir de la version qui la contient. Les exports planifiés (intervalle propre, aucun appel à la passerelle) n'ont pas de gigue.

**Délai au démarrage** (MED-171) : les passages « au démarrage » (PDL, Tempo, Zen Flex, EcoWatt, Consommation France, prévisions) ne partent plus à la seconde du lancement. Chacun tire son propre délai, de 0 à 5 minutes, pour qu'un redémarrage simultané de nombreux clients (mise à jour d'image, coupure de courant) ne devienne pas une rafale. Après une première installation, les données de consommation arrivent donc dans les 5 minutes ; pour les avoir tout de suite, lancer la synchronisation à la main (bouton de l'interface ou `POST /sync/trigger`), qui reste immédiate. Elle ne concerne que les PDL : Tempo, Zen Flex, EcoWatt, Consommation France et prévisions gardent leur propre délai. La seule lecture de la liste des PDL faite au lancement du conteneur (pour remplir l'écran des PDL) reste immédiate.

**Liste des PDL** (MED-171) : le planificateur relit la liste des PDL du compte (`GET /pdl` sur la passerelle) au plus une fois par heure et réutilise sinon la dernière liste lue. Un PDL ajouté ou retiré sur la passerelle est pris en compte au premier passage planifié qui suit plus d'une heure après la dernière lecture (parfois le créneau suivant : après 12h, un PDL ajouté est vu à 18h), ou tout de suite par une synchronisation manuelle, qui relit toujours la liste. Une liste vide, illisible ou refusée par le quota n'est jamais réutilisée.

Une synchronisation des PDL encore en cours au créneau suivant n'est pas relancée en parallèle. Le
déclenchement manuel (`POST /sync/trigger`) passe sous le même verrou : si une synchronisation tourne,
il répond `already_running` au lieu d'en lancer une seconde.

Le planificateur n'a pas de fuseau propre : il suit `TZ` (voir plus haut). Avec `TZ=UTC`, les créneaux
« 6h à 9h30 » tombent de 7h à 10h30 à Paris ; le compose et le chart client fixent `Europe/Paris`.

Créneau du matin (MED-228) : à 6h, quelques centaines de clients démarraient ensemble leur synchro du jour et
dépassaient le plafond horaire d'Enedis partagé par toute la passerelle (1000 appels de mesure par heure). Chaque PDL
reçoit un créneau fixe, tiré de son numéro, parmi 6h, 6h30, 7h, 7h30, 8h et 8h30 : les passages du matin ne le
synchronisent qu'à partir de ce créneau (bilan `skipped: morning slot HH:MM` avant). Le passage du démarrage, ceux
de 12h et 18h et le déclenchement manuel synchronisent tous les PDL.

Reprise après un incident :

- un passage en retard de 25 min au plus (boucle occupée, conteneur en pause) est rattrapé, une seule
  fois, même si plusieurs créneaux ont été manqués ;
- une réponse 5xx ou un délai dépassé de la passerelle (502 ou 504 le matin, quand elle est chargée)
  arrête la synchronisation du type de données en cours, qui reprend au passage suivant (30 min plus
  tard le matin). L'erreur affichée porte le vrai statut HTTP. Quand la passerelle répond par son
  enveloppe JSON (503 de saturation, avec un en-tête `Retry-After`), l'erreur reprend son code et son
  message, suivis du délai conseillé (par exemple « SERVICE_UNAVAILABLE: … (réessayer dans 60 s) »). Ce
  délai est une indication : le client reprend de toute façon au passage planifié suivant. Une page
  HTML d'un proxy ne laisse que le statut (`HTTP 503`), sans « Expecting value » (MED-254) ;
- si la passerelle refuse les identifiants du client (HTTP 401, par exemple `MED_CLIENT_ID` ou
  `MED_CLIENT_SECRET` erroné ou révoqué), la synchronisation s'arrête dès ce premier refus : un seul
  appel est fait par passage, au lieu d'une centaine, et l'erreur affichée demande de vérifier ces deux
  variables. Il n'y a pas de blocage dans le temps : corriger le secret suffit, le passage suivant
  reprend. Un refus d'Enedis relayé par la passerelle (consentement absent, PDL refusé) n'est pas un
  401 de la passerelle et ne coupe pas la synchronisation. Parmi les autres jobs planifiés, seul EcoWatt
  appelle une route authentifiée de la passerelle (Tempo, Zen Flex, offres, consommation France et
  prévision de production passent par des routes publiques) : sur un 401, il fait un seul appel par
  passage et le message d'erreur nomme `MED_CLIENT_ID` et `MED_CLIENT_SECRET` ;
- si la liste des PDL (`GET /pdl`) est illisible, les PDL actifs de la base locale sont synchronisés
  quand même, et aucun PDL n'est purgé ni désactivé. Illisible veut dire une réponse 5xx, mais aussi
  une réponse HTTP 200 sans liste (`success` à false hors quota, `data` absent ou qui n'est pas une
  liste) : le client ne la prend jamais pour « aucun PDL » (MED-215). Une liste vide n'est valable que si
  la passerelle l'annonce (`success` à true, `data` vide). Sur une réponse 200 illisible, les PDL
  partagés ne sont ni relus ni purgés à ce passage non plus, et `GET /sync/status` montre un dernier
  passage en échec (`repli sur N PDL locaux actifs`). `POST /sync/pdl-list` répond alors 502
  (« Liste des PDL illisible chez la passerelle, réessayer plus tard ») sans toucher aux PDL, et 429
  quand le quota de la passerelle est atteint, et 502 aussi avec le message du planificateur
  (« identifiants refusés (HTTP 401), vérifier MED_CLIENT_ID et MED_CLIENT_SECRET ») quand la passerelle
  refuse les identifiants du client. Une passerelle qui répond 5xx, ne répond pas ou dépasse le délai
  donne aussi un 502 (« Passerelle indisponible, réessayer plus tard : … » suivi du message de l'erreur
  ou de `HTTP <statut>`), et non plus une erreur interne 500 ;
- quand la passerelle refuse brièvement une mesure (file pleine `queue_full`, ou trop d'appels en vol
  `user_inflight`), la synchronisation s'arrête pour ce passage et reprend au suivant. Avec
  `SYNC_SHORT_REFUSAL_RETRY=true` (coupé par défaut), le client attend la reprise annoncée si elle tombe
  dans la minute, puis réessaie une seule fois par passage (bilan `short_refusal_retry`). Le réessai reste
  coupé par défaut : au pic du matin, la file pleine et le plafond horaire d'Enedis coïncident, et
  réessayer ajouterait de la demande sans gain (MED-232) ;
- `GET /sync/status` donne `next_scheduled_sync_at` (prochain passage réel du planificateur) et
  `last_scheduled_sync` (début, fin, succès et erreur du dernier passage). `next_sync_at` d'un PDL
  suit le même prochain passage, données manquantes ou non.

### Hôtes acceptés

```bash
# Hôtes acceptés dans l'en-tête Host, séparés par des virgules (`*.domaine` accepté).
# Vide (défaut) : tous les hôtes, pour joindre l'interface par une IP du réseau local ou un domaine perso.
ALLOWED_HOSTS=med.maison.lan,192.168.1.10
```

Un nom de domaine écrit avec son point final (`med.maison.lan.`, forme absolue que certains navigateurs ou
raccourcis envoient) est accepté comme le même nom sans point, port compris (`med.maison.lan.:8443`), et
l'application voit l'hôte sans point. Une entrée de la liste écrite avec son point final est lue de la même
façon. Un hôte mal formé (`.`, `..med.maison.lan.`) reste refusé (400, MED-252).

La sonde de santé `/ping` n'est pas soumise à ce contrôle : le healthcheck Docker (`localhost`) et les
sondes Kubernetes (IP du pod) continuent de répondre.

### Valeurs par défaut des formulaires d'export

Variables du conteneur **frontend**, lues au démarrage. Elles ne servent qu'à préremplir une
**nouvelle** configuration d'export : une configuration enregistrée les remplace.

```bash
VITE_DEFAULT_MQTT_BROKER=mqtt.maison.lan
VITE_DEFAULT_MQTT_PORT=1883
VITE_DEFAULT_TOPIC_PREFIX=myelectricaldata        # MQTT générique
VITE_DEFAULT_ENTITY_PREFIX=myelectricaldata       # Home Assistant (topics et unique_id des entités)
VITE_DEFAULT_DISCOVERY_PREFIX=homeassistant
VITE_DEFAULT_HA_URL=http://homeassistant.local:8123
VITE_DEFAULT_VM_URL=http://victoriametrics:8428
```

Le préfixe d'entité Home Assistant (`entity_prefix`) permet à deux instances de publier sur le même
Home Assistant sans collision. Le changer sur une configuration existante crée de **nouvelles**
entités (sans l'historique des anciennes) et laisse les anciennes configurations retenues dans le
broker. Il ne peut contenir ni espace, ni `/`, `#` ou `+`.

### Mode debug

```bash
# Activer les logs détaillés (défaut: false)
DEBUG=true

# Logs SQL (défaut: false)
DEBUG_SQL=true
```

Avec `DEBUG_SQL=true`, les requêtes s'affichent sans leurs paramètres (MED-288), et les lignes de résultat ne sont pas écrites : un jeton ou un secret lu en base n'arrive pas dans les journaux.

Sans `DEBUG_SQL`, SQLAlchemy ne produit plus que ses avertissements et ses erreurs (MED-164) : à `DEBUG`, il fabriquait un enregistrement de log par requête, aussitôt jeté par le filtre, ce qui coûtait environ 6 % du temps actif de la passerelle en production.

---

## Configuration des exports

### Home Assistant

```bash
# URL de votre instance Home Assistant
HOMEASSISTANT_URL=http://homeassistant.local:8123

# Token d'accès longue durée
# Créer dans : Profil > Tokens d'accès longue durée
HOMEASSISTANT_TOKEN=eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9...

# Activer l'export automatique (défaut: false)
HOMEASSISTANT_ENABLED=false

# Intervalle d'export en minutes (défaut: 60)
HOMEASSISTANT_INTERVAL=60
```

### MQTT

```bash
# URL du broker MQTT
MQTT_BROKER=mqtt://localhost:1883

# Ou avec authentification
MQTT_BROKER=mqtt://user:password@localhost:1883

# Topic de base (défaut: myelectricaldata)
MQTT_TOPIC_PREFIX=myelectricaldata

# Activer l'export automatique (défaut: false)
MQTT_ENABLED=false

# QoS level (défaut: 1)
MQTT_QOS=1

# Retain messages (défaut: true)
MQTT_RETAIN=true
```

### VictoriaMetrics

Aucune variable d'environnement ne règle l'exportateur : la configuration (URL, base, identifiants) se
fait dans la page **VictoriaMetrics** de l'interface. Seule `VITE_DEFAULT_VM_URL` (conteneur frontend,
voir plus haut) préremplit l'URL d'une nouvelle configuration. Détail :
[VictoriaMetrics](integrations/victoriametrics.md).

### Jeedom

```bash
# URL de votre instance Jeedom
JEEDOM_URL=http://jeedom.local

# Clé API Jeedom
# Trouver dans : Réglages > Système > Configuration > API
JEEDOM_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx

# Activer l'export automatique (défaut: false)
JEEDOM_ENABLED=false
```

---

## Exemple complet

```bash
# === OBLIGATOIRE ===
MED_CLIENT_ID=cli_abc123def456ghi789
MED_CLIENT_SECRET=jkl012mno345pqr678stu901vwx234yz

# === RÉSEAU ===
CLIENT_PORT=8100
TZ=Europe/Paris

# === SCHEDULER ===
SYNC_HOUR=6
SYNC_MINUTE=0
SCHEDULER_ENABLED=true

# === EXPORTS ===

# Home Assistant
HOMEASSISTANT_URL=http://192.168.1.100:8123
HOMEASSISTANT_TOKEN=eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9...
HOMEASSISTANT_ENABLED=true
HOMEASSISTANT_INTERVAL=60

# MQTT
MQTT_BROKER=mqtt://mosquitto:1883
MQTT_TOPIC_PREFIX=energy
MQTT_ENABLED=true

# Jeedom (désactivé)
JEEDOM_URL=http://jeedom.local
JEEDOM_API_KEY=xxx
JEEDOM_ENABLED=false

# === DEBUG ===
DEBUG=false
DEBUG_SQL=false
```

---

## Configuration via l'interface

La plupart des paramètres d'export peuvent également être configurés depuis l'interface web :

1. Accéder à http://localhost:8100/export
2. Configurer chaque destination dans les onglets dédiés
3. Tester la connexion avant d'activer

Les configurations sauvegardées via l'interface sont stockées dans la table `export_configs` de la base locale et **prennent le pas** sur les variables d'environnement.

---

## Priorité des configurations

```
1. Interface web (export_configs)     ← Priorité haute
2. Variables d'environnement (.env)
3. Valeurs par défaut                 ← Priorité basse
```

---

## Validation de la configuration

### Vérifier les variables chargées

```bash
docker compose -f docker-compose.yml exec backend \
  python -c "from config.settings import settings; print(settings.model_dump())"
```

### Tester la connexion à l'API

```bash
docker compose -f docker-compose.yml exec backend \
  python -c "
import asyncio
from adapters.myelectricaldata import MyElectricalDataAdapter

async def test():
    adapter = MyElectricalDataAdapter()
    pdls = await adapter.get_pdls()
    print(f'PDLs trouvés: {len(pdls)}')
    for pdl in pdls:
        print(f'  - {pdl.usage_point_id}')

asyncio.run(test())
"
```

### Tester les exports

```bash
# Test Home Assistant
docker compose -f docker-compose.yml exec backend \
  python -c "
import asyncio
from services.exporters.home_assistant import HomeAssistantExporter

async def test():
    exporter = HomeAssistantExporter()
    result = await exporter.test_connection()
    print(f'Connexion: {\"OK\" if result.success else \"ERREUR\"}')
    if not result.success:
        print(f'Message: {result.error}')

asyncio.run(test())
"
```

---

## Rechargement de la configuration

Après modification de `.env`, recréer le conteneur (`restart` ne relit pas le fichier) :

```bash
docker compose -f docker-compose.client.yml up -d
# deux conteneurs : docker compose -f docker-compose.yml up -d backend
```

Les modifications de configuration via l'interface web sont prises en compte immédiatement, sans redémarrage.
