# Intégration Home Assistant

## Vue d'ensemble

L'exporteur Home Assistant du mode client fonctionne selon deux modes, utilisables ensemble :

- **MQTT Discovery** : les capteurs (Linky, Tempo, EcoWatt) sont publiés sur un broker MQTT et créés
  automatiquement par l'intégration MQTT de Home Assistant.
- **Statistiques (API WebSocket)** : l'historique de consommation, de coût et de production est
  importé dans le recorder de Home Assistant pour le **panneau Énergie**.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                     INTÉGRATION HOME ASSISTANT                              │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  MyElectricalData Client          Home Assistant                            │
│  ━━━━━━━━━━━━━━━━━━━━━━           ━━━━━━━━━━━━━━                            │
│                                                                             │
│  ┌─────────────┐   MQTT Discovery   ┌─────────────────────────────────┐     │
│  │ PostgreSQL  │──── (broker) ────▶ │ sensor.myelectricaldata_linky_* │     │
│  │             │                    │ sensor.myelectricaldata_tempo_* │     │
│  │ consumption │                    │ sensor.myelectricaldata_ecowatt*│     │
│  │ production  │   API WebSocket    ├─────────────────────────────────┤     │
│  │ tempo       │──────────────────▶ │ Panneau Énergie (statistiques)  │     │
│  │ ecowatt     │                    │ myelectricaldata:consumption_*  │     │
│  └─────────────┘                    └─────────────────────────────────┘     │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Prérequis

- **MQTT Discovery** : un broker MQTT (par exemple l'add-on Mosquitto) et l'intégration MQTT de Home
  Assistant configurée sur ce broker.
- **Statistiques** : un token d'accès longue durée et un accès réseau à Home Assistant.

Les deux modes sont indépendants : le **panneau Énergie seul** ne demande aucun broker MQTT, et
MQTT Discovery seul ne demande ni URL ni token.

:::tip Home Assistant OS sans Docker
Le mode client tourne d'ordinaire dans Docker, à côté de Home Assistant. Sur Home Assistant OS, l'[add-on communautaire et non officiel d'alexbelgium](https://github.com/alexbelgium/hassio-addons/tree/master/enedisgateway2mqtt) (« MyElectricalData ») l'installe depuis la boutique des add-ons, après ajout du dépôt `https://github.com/alexbelgium/hassio-addons`. Il est maintenu par son auteur, pas par le projet.
:::

### Créer un token d'accès

1. Dans Home Assistant, aller dans votre **Profil** (clic sur votre nom en bas à gauche)
2. Onglet **Sécurité**, section **Tokens d'accès longue durée**
3. Cliquer sur **Créer un token**, le nommer (ex. « MyElectricalData »)
4. **Copier immédiatement** le token (il ne sera plus affiché)

---

## Configuration

Dans l'interface web : **Exporter** > **Home Assistant**.

| Champ | Défaut | Description |
|-------|--------|-------------|
| `mqtt_broker`, `mqtt_port` | `1883` | Broker MQTT (ex. `core-mosquitto`). Facultatif si seul le panneau Énergie est utilisé |
| `mqtt_username`, `mqtt_password` | | Identifiants du broker (facultatifs) |
| `mqtt_use_tls` | `false` | Connexion TLS au broker |
| `discovery_prefix` | `homeassistant` | Préfixe de discovery de **votre** intégration MQTT |
| `entity_prefix` | `myelectricaldata` | Préfixe des topics, `unique_id` et `entity_id` suggérés (minuscules, chiffres et `_`). Permet à deux instances de publier sur le même Home Assistant ; le changer crée de nouvelles entités, sans l'historique des anciennes |
| `entity_language` | `fr` | Langue des noms affichés des entités : `fr` (« Consommation », « Prix bleu HC », « Infos Tempo »…) ou `en` (noms historiques : « consumption », « Price Blue HC », « Tempo Info »…). Seuls les noms changent : `unique_id`, `entity_id` et états restent identiques, les cartes et automatisations continuent de fonctionner. Un nom renommé dans Home Assistant reste prioritaire |
| `export_rte_tempo` | `true` | Capteurs **RTE Tempo** : couleur du jour et du lendemain (`tempo_today`, `tempo_tomorrow`). Case « RTE Tempo » de la page |
| `export_edf_tempo` | `true` | Capteurs **EDF Tempo** : prix courant, couleur en vigueur, jours restants et prix du kWh (`tempo_info`, `tempo_color_current`, `tempo_days_*`, `tempo_price_*`). Case « EDF Tempo » |
| `export_zen_flex` | `true` | Capteurs **EDF Zen Flex** : jour Éco, Sobriété ou Bonus et jours restants de l'année (`zen_flex_today`, `zen_flex_tomorrow`, `zen_flex_remaining_*`). Case « EDF Zen Flex » |
| `ha_url`, `ha_token` | | Home Assistant et token, pour les statistiques. Facultatifs si seul MQTT Discovery est utilisé |
| `mqtt_enabled`, `energy_enabled` | `true` | Interrupteurs « Activer MQTT Discovery » et « Activer Energy Dashboard » de la page |
| `statistic_id_prefix` | `myelectricaldata` | Préfixe des statistiques du panneau Énergie |
| `energy_zen_flex_day_types` | `false` | Offre EDF Zen Flex : six séries type de jour × HC/HP dans le panneau Énergie au lieu de `hc` et `hp` (voir [Zen Flex par type de jour](#zen-flex-par-type-de-jour)). Case « EDF Zen Flex : une série par type de jour » |

### Panneau Énergie sans broker MQTT

MQTT Discovery n'est actif que si son interrupteur est allumé **et** qu'un broker est renseigné.
L'interrupteur étant allumé par défaut, un utilisateur qui n'a besoin que du panneau Énergie peut le
laisser tel quel avec un broker vide : la page prévient à l'enregistrement (« MQTT Discovery est
coché sans broker : seul l'Energy Dashboard sera exporté »), l'export MQTT est simplement ignoré, et
les passes planifiées et manuelles importent les statistiques. Décocher l'interrupteur évite cet
avertissement. L'enregistrement est refusé si aucun des deux modes n'est exploitable (ni broker, ni
URL et token).

### Tester la connexion

Le bouton **Tester la connexion** ne teste que ce qui est configuré :

| Configuration | Test réalisé |
|---------------|--------------|
| MQTT Discovery avec broker | Connexion au broker et publication de `<entity_prefix>/status` (retenu) |
| Energy Dashboard avec `ha_url` et `ha_token` | Authentification sur l'API WebSocket de Home Assistant (délai de 30 s) |
| Les deux | Les deux tests, chacun doit réussir |
| Aucun des deux | Erreur « Rien à tester » |

Un broker saisi alors que l'interrupteur MQTT est éteint n'est pas testé.

### Capteurs à créer (Tempo, Zen Flex)

Les groupes **RTE Tempo**, **EDF Tempo** et **EDF Zen Flex** se décochent dans **Exporter** >
**Home Assistant** > **Capteurs à créer** (options `export_rte_tempo`, `export_edf_tempo`,
`export_zen_flex`). Avec un contrat Base ou heures creuses / heures pleines, ils ne servent à rien.

Au prochain export, l'export publie une configuration de découverte vide pour chaque capteur du groupe
décoché : Home Assistant supprime les entités, qui ne sont plus enregistrées dans son historique (inutile
de les exclure du `recorder`). Les topics d'état et d'attributs sont vidés aussi. Recocher un groupe
recrée ses entités au prochain export, avec les mêmes `entity_id`.

Les options sont activées par défaut : une installation existante continue de tout exporter. Les
capteurs EcoWatt et Linky ne sont pas concernés. Les cartes qui affichent la couleur ou les prix Tempo
peuvent avoir besoin des groupes Tempo.

Décocher les trois groupes arrête aussi la synchronisation planifiée de ces calendriers avec la passerelle,
si rien d'autre ne les lit (export MQTT ou VictoriaMetrics, PDL en Tempo ou sur l'offre Zen Flex, dont
l'Energy Dashboard a besoin). Les pages du client se mettent alors à jour à leur ouverture :
voir [Calendriers à la demande](../configuration.md#scheduler).

### Préfixe de discovery personnalisé

`discovery_prefix` doit être celui de l'intégration MQTT de Home Assistant (Paramètres > Appareils et
services > MQTT > Configurer > Options). S'il ne correspond pas, les messages sont bien publiés mais
Home Assistant ne crée aucune entité.

Avec un préfixe autre que `homeassistant`, les versions précédentes publiaient aussi une copie de chaque
configuration sous `homeassistant/`. Cette copie n'est plus publiée, et l'export vide celle qui était
restée retenue sur le broker.

> **Avant la mise à jour**, si vous avez changé `discovery_prefix` : vérifiez qu'il est bien celui de
> l'intégration MQTT de Home Assistant. Si Home Assistant écoute encore `homeassistant/`, ses entités
> MyElectricalData n'existaient que grâce à la copie : le premier export les supprime (avec leurs
> personnalisations). Alignez `discovery_prefix` sur Home Assistant, et elles sont recréées.

---

## Entités créées

### PDL en production seule

Un PDL sans consommation (`has_consumption` à faux, par exemple un point de production seule) n'est ni
synchronisé en consommation, ni exporté en consommation :

- aucun capteur de consommation, d'heures pleines / creuses, de puissance max ni de coût n'est publié ;
  seuls ses capteurs de production le sont ;
- les capteurs de consommation créés avant cette version sont retirés à chaque export (message de
  découverte vide retenu, sans effet s'ils n'existent plus) ;
- l'import vers le panneau Énergie n'écrit ni série de consommation ni série de coût pour ce PDL. Les
  statistiques déjà présentes dans Home Assistant restent : rien n'est supprimé, et l'import **Complet**
  les épargne aussi quand il efface le préfixe (leur historique s'arrête à la dernière heure importée).

Un PDL absent de la base locale garde le comportement par défaut : consommation active.

### Identifiant des entités (`entity_id`)

Chaque entité est créée avec l'`entity_id` `sensor.<unique_id>`, par exemple
`sensor.myelectricaldata_linky_12345678901234_consumption`. Ce sont les identifiants listés ci-dessous
et affichés par la page Home Assistant de l'interface.

> **Installation antérieure.** Home Assistant ne fixe l'`entity_id` qu'à la première découverte.
> Les entités créées avant cette version gardent l'identifiant que Home Assistant avait dérivé du nom
> de l'appareil et du capteur, par exemple `sensor.linky_12345678901234_consumption`. Pour les aligner,
> renommez-les dans Paramètres > Entités (l'historique est conservé), ou supprimez-les puis relancez
> un export.

L'identifiant suggéré passe par `default_entity_id` (Home Assistant 2025.10 et plus) et par
`object_id` (versions antérieures).

### Linky (appareil « Linky {pdl} »)

| Entity ID | Unité | Description |
|-----------|-------|-------------|
| `sensor.myelectricaldata_linky_{pdl}_consumption` | kWh | Consommation de la veille, historique en attributs (compatible content-card-linky) |
| `sensor.myelectricaldata_linky_{pdl}_consumption_last7day` | kWh | Total des 7 derniers jours |
| `sensor.myelectricaldata_linky_{pdl}_consumption_last14day` | kWh | Total des 14 derniers jours |
| `sensor.myelectricaldata_linky_{pdl}_consumption_last30day` | kWh | Total des 30 derniers jours |
| `sensor.myelectricaldata_linky_{pdl}_production` | kWh | Production de la veille, historique en attributs |
| `sensor.myelectricaldata_linky_{pdl}_production_last{7,14,30}day` | kWh | Totaux de production |
| `sensor.myelectricaldata_linky_{pdl}_cost` | EUR | Coût de la veille, selon l'offre sélectionnée sur le PDL (tarif réglementé : [prix en vigueur ce jour-là](#tarif-réglementé-le-prix-de-chaque-jour)) |
| `sensor.myelectricaldata_linky_{pdl}_cost_{tarif}` | EUR | Coût de la veille par tarif (`hp`, `hc`), uniquement avec le détail horaire de la veille |
| `sensor.myelectricaldata_linky_{pdl}_max_power` | VA | Puissance maximale atteinte (jour le plus récent des 31 derniers), historique en attributs |
| `binary_sensor.myelectricaldata_linky_{pdl}_max_power_over` | - | Allumé quand cette puissance dépasse la puissance souscrite (absent sans puissance souscrite connue) |

La valeur d'un jour vient du relevé quotidien d'Enedis. Quand il n'est pas encore arrivé (la veille
n'est souvent disponible que par la courbe de charge), l'export additionne la courbe de ce jour, à
condition qu'elle soit complète : un jour dont il manque des créneaux n'est pas pris pour la veille,
l'export reste alors sur le dernier jour connu plutôt que de publier un total trop bas. Les cumuls de
la semaine, du mois et de l'année suivent la même règle.

Les capteurs de coût n'ont pas de `state_class` : leur état est le coût de la veille, qui monte et
descend, et le recorder en déduirait une somme fausse. L'historique long terme du coût passe par les
statistiques du panneau Énergie (voir plus bas), qui portent leur propre somme. Sans offre
sélectionnée sur le PDL, le capteur utilise les prix de la configuration de l'export, à défaut un
prix par défaut (0,2516 EUR/kWh en Base, grille par défaut en Tempo) : c'est une estimation, alors
que l'import des statistiques n'invente aucun prix.

La puissance maximale est comparée à la puissance souscrite que vous avez saisie sur la carte du PDL
(cf. [interface](../interface.md)), sinon à celle du contrat Enedis, à défaut à celle du PDL. Elle expose en attributs `value_kva`, `subscribed_power_kva`, `is_over_subscribed`,
`load_ratio_percent`, `history_va` et `history_kva`. Sans historique de puissance maximale, aucun
capteur n'est créé.

Les attributs `dailyweek_MP`, `dailyweek_MP_time` et `dailyweek_MP_over` de la carte linky lisent la
même puissance maximale atteinte (PMA) que ce capteur, jour par jour : valeur en kVA, heure de la PMA
et dépassement de la puissance souscrite (comparé en VA). Un jour sans PMA relevée retombe sur la
courbe de charge, dont les créneaux de 30 min sont des puissances **moyennes** et donnent donc une
valeur plus basse. Une PMA sans heure publie `-1` comme heure, et un PDL sans courbe de charge
affiche tout de même sa PMA.

Les attributs annuels du capteur `consumption` suivent le vocabulaire de la carte content-card-linky :
`current_year` (année en cours), `current_year_last_year` (même période l'an dernier),
`yearly_evolution` (écart en %) et `last_year` (année précédente complète, en kWh).

L'« année » suit la **période d'analyse** choisie dans **Préférences** (année Tempo, glissante, calendaire
ou date personnalisée) : avec une date personnalisée au 13 octobre, `current_year` va du 13 octobre
dernier à hier et `last_year` du 13 octobre au 12 octobre précédents. Tant qu'aucune période n'a été
choisie dans Préférences, c'est l'année civile (du 1er janvier, et `last_year` du 1er janvier au
31 décembre de l'an dernier). Les capteurs `this_year_hp` / `this_year_hc` et le pourcentage heures
pleines de l'année suivent la même période ; les jours Tempo restants gardent la saison Tempo
(1er septembre au 31 août).
Préférences affiche la période que les exports appliquent réellement ; si elle diffère du choix affiché
(par exemple un choix fait avant la version qui l'enregistre côté serveur), le bouton **Appliquer ce choix
aux exports** l'enregistre.

Les attributs mensuels et hebdomadaires comparent toujours des périodes de même longueur, arrêtées
au dernier jour qui a des données :

- `current_month` : du 1er du mois en cours au dernier jour connu ; `current_month_last_year` : la
  même période l'an dernier (le 2 décembre, le seul 1er décembre de l'an dernier, et non tout le
  mois) ; `current_month_evolution` : écart en %. Le 1er du mois, aucun jour n'est encore écoulé :
  les deux valeurs et l'évolution valent 0.
- `last_month` et `last_month_last_year` : le mois précédent complet et le même mois l'an dernier ;
  `monthly_evolution` : écart en %.
- `current_week` : du lundi au dernier jour connu ; `last_week` : la semaine précédente complète ;
  `current_week_evolution` : écart en % avec les mêmes jours de la semaine précédente (un mardi, les
  données vont jusqu'au lundi : le lundi contre le lundi de la semaine d'avant), pas avec `last_week`.

### Heures pleines / heures creuses

Pour un contrat à heures creuses, l'export publie en plus 8 capteurs (`kWh`, classe `energy`, `total`),
calculés à partir des données détaillées (courbe de charge, 30 min ou 15 min selon le compteur) :

| Entity ID | Description |
|-----------|-------------|
| `sensor.myelectricaldata_linky_{pdl}_consumption_{periode}_hp` | Consommation en heures pleines |
| `sensor.myelectricaldata_linky_{pdl}_consumption_{periode}_hc` | Consommation en heures creuses |

`{periode}` vaut `yesterday`, `this_week`, `this_month` ou `this_year`. Seule l'« année » suit la période
d'analyse : `this_month` est toujours le mois civil entier (depuis le 1er du mois), même quand la période
d'analyse commence en cours de mois.

Les offres suivantes sont ventilées en heures pleines / heures creuses : `HC_HP`, `HC_WEEKEND`,
`HC_NUIT_WEEKEND`, `WEEKEND`, `EJP` (heures normales et pointe, cf. [EJP](#ejp)), `SEASONAL`, `ZEN_FLEX`. Certaines ont des jours entiers en heures creuses ou
leurs propres horaires, cf. [Règles propres à une offre](#règles-propres-à-une-offre). `TEMPO` garde ses 6 séries (couleur x période) et `BASE` une
seule série. Les plages d'heures creuses sont celles que vous avez saisies sur la carte du PDL
(cf. [interface](../interface.md)), sinon celles du contrat Enedis. Aucun capteur HP/HC n'est publié
pour une offre BASE.

Sans aucune plage connue, les exports suivent la même règle que les pages Consommation. Tempo, Zen Flex, EJP et les
FlexiWatt d'Enercoop gardent leurs propres horaires, ce tableau ne les concerne pas :

| Carte du PDL | Panneau Énergie | Capteurs, carte linky et MQTT |
|--------------|-----------------|-------------------------------|
| Des jours cochés entièrement HC | ces jours en HC, ainsi que les jours réduits d'une offre de week-end, le reste en HP | pareil |
| Aucun jour coché, offre de week-end aux heures creuses du compteur (OHM Week-end, EDF Zen Week-End HC/HP) | 22h-6h en semaine, jours réduits de l'offre en HC | pareil |
| Aucun jour coché, offre HC/HP ordinaire | 22h-6h | aucune ventilation |

Il en va de même pour une saison laissée vide, ou avant la date de début des heures creuses saisonnières, quand aucune
plage habituelle ne prend le relais (22h-6h partout si aucun jour n'est coché).

> **À la mise à jour qui apporte cette règle**, les capteurs la suivent tout de suite. Dans le panneau Énergie, seules les
> nouvelles heures la suivent : celles déjà importées gardent leur ancienne ventilation, et aucune n'est comptée deux fois.

Les **jours entièrement HC** cochés sur la carte du PDL (cf. [interface](../interface.md)) comptent toute la
journée en heures creuses, quelle que soit la saison, y compris pour un PDL qui n'a aucune plage (HP le
reste du temps). Les capteurs et les nouvelles heures importées les suivent dès la saisie ; les heures
déjà importées dans le panneau Énergie gardent leur ancienne ventilation.

Si vous avez saisi des **heures creuses saisonnières** sur la carte du PDL (plages d'hiver et d'été de
la réforme des heures creuses, cf. [interface](../interface.md)), chaque relevé est ventilé avec les
plages de sa saison, au jour de Paris : hiver du 1er novembre au 31 mars, été du 1er avril au
31 octobre, à partir de la date saisie. Avant cette date, les heures creuses habituelles restent
appliquées. Tempo et Zen Flex gardent leur propre grille. Les capteurs et les nouvelles heures
importées suivent les plages saisonnières dès la saisie ; les heures déjà importées dans le panneau
Énergie gardent leur ancienne ventilation. Si la date de début est antérieure aux statistiques déjà
importées, un import **complet** les recalcule, mais il réécrit tout depuis la base locale (cf.
[Mode d'import](#mode-dimport)) : l'historique présent dans Home Assistant et absent de la base locale
serait perdu.

L'option tarifaire du PDL est choisie dans cet ordre :

1. le type de l'**offre sélectionnée** sur le PDL dans le client (`TEMPO`, `HC_HP`…). Elle l'emporte sur
   l'option de la passerelle, qui vient d'un choix fait sur le site de la passerelle et peut être périmée ;
2. sans offre, l'option transmise par la passerelle ;
3. à défaut, l'option portée par le contrat Enedis. En mode client, c'est en général le code
   d'acheminement (ex. `BTINFMUDT`), qui n'est pas une option fournisseur : le PDL est alors exporté
   en `BASE`, avec un avertissement `[TARIFF] Option tarifaire non reconnue` dans les logs.

Exception : une offre à prix unique (`BASE`, `BASE_WEEKEND`) ne retire pas une ventilation HC/HP ou Tempo
donnée par la passerelle. Les séries et les capteurs HC/HP restent, et chaque période est comptée au prix
unique de l'offre. Une offre à **vos propres prix** impose toujours son type.

Avec une offre **Tempo** sélectionnée, les heures creuses des exports sont celles de Tempo, 22h-6h, quelles
que soient les plages du PDL ; les plages enregistrées ne sont pas modifiées. Un PDL en option Tempo sans
offre Tempo sélectionnée garde ses plages sur la carte linky (22h-6h s'il n'en a pas) ; ses six séries du
panneau Énergie sont toujours découpées à 22h-6h. Une offre HC/HP ordinaire sans plage connue ni jour
coché n'en affiche aucune sur la carte linky, alors que le panneau Énergie prend 22h-6h. Une offre de type inconnu garde l'option HC/HP ou
Tempo de la passerelle ; sans elle, le PDL est exporté en `BASE`, avec l'avertissement ci-dessus.

> **Jusqu'à la version 2.68.3 (issue #294)**, l'option de la passerelle passait avant l'offre : une offre
> Tempo sélectionnée sur un PDL en `BASE` donnait des capteurs HC/HP et des coûts à `-1`, et aucun coût dans le
> panneau Énergie. À la mise à jour, les séries d'un tel PDL changent, cf.
> [Changement de séries](#changement-de-séries).

Quand une plage d'heures creuses commence ou finit au milieu d'un créneau de 30 min (par exemple
23h32-5h32), ce créneau est réparti au prorata des minutes : 23h30-0h00 compte pour 28/30 en heures
creuses et 2/30 en heures pleines. Les plages calées sur la demi-heure (22h00-6h00, 22h30-6h30) ne
changent pas.

Le pas de la courbe est lu relevé par relevé (champ `interval_length` d'Enedis) : une journée qui
mélange des créneaux de 30 min et de 15 min, ou un relevé isolé à 15 min, est comptée au pas réel
de chaque relevé. Un relevé sans pas déclaré prend le pas déduit des seuls relevés dans ce cas.

Exception : avec l'offre EDF Zen Flex sélectionnée sur le PDL, les heures creuses suivent la grille
du fournisseur, 17 h par jour, tous les jours (13h-18h et 20h-8h), et non les plages du contrat
Enedis. Si l'offre définit ses propres plages (`hc_schedules`), ce sont elles qui s'appliquent.

#### EJP

Avec une offre **EJP** sélectionnée ou, sans offre, une option de compteur EJP, il n'y a pas d'heures creuses :
la série `hc` porte les **heures normales** et la série `hp` la **pointe**, de 7 h à 1 h le lendemain les
jours EJP publiés par EDF. Les identifiants des capteurs et des statistiques ne changent pas. Les heures
creuses, les saisons et les jours cochés de la carte du PDL ne sont pas utilisés.

Un jour d'hiver absent du calendrier (ou dont la veille l'est) n'est jamais deviné : les statistiques
s'arrêtent avant lui et reprennent à l'import suivant, la carte Linky affiche `-1`, et les totaux de la période
ne sont pas publiés. EDF ne publie rien avant novembre 2019 : les jours d'hiver antérieurs sont sautés.

Les heures déjà importées dans le panneau Énergie gardent leur ancienne ventilation heures creuses / pleines,
jusqu'à un import **Complet**. Cet import n'efface et n'écrit rien pour un PDL dont le calendrier a un trou à
plus de 2 jours du dernier relevé : l'historique est conservé, avec un avertissement. L'import planifié, lui,
écrit jusqu'à la veille du trou. Tant qu'un tel trou reste, le constat des
[jours manquants](#jours-manquants) ne conseille pas d'import Complet pour ce PDL.

#### Règles propres à une offre

Quand l'offre est **sélectionnée** sur le PDL, les exports (Home Assistant, MQTT, VictoriaMetrics et InfluxDB)
appliquent les règles de son fournisseur, comme la page Consommation (€) et le simulateur :

| Offre | Jours entièrement au prix réduit | Heures creuses des autres jours |
|-------|----------------------------------|---------------------------------|
| EDF Zen Week-End et Zen Week-End Plus | samedi, dimanche et jours fériés | celles du PDL (offre HC/HP) |
| Engie Happy Week-end | samedi, dimanche et jours fériés | sans objet (prix unique) |
| Enercoop FlexiWatt Nuit & Week-end | samedi, dimanche et jours fériés | 23h-6h |
| Enercoop FlexiWatt 2 saisons, avec ou sans Pointe Mobile | samedi, dimanche et jours fériés | 0h-7h et 13h-16h de novembre à mars, 11h-17h d'avril à octobre |
| OHM Week-end | samedi et dimanche | celles du PDL |
| Autre fournisseur, `HC_WEEKEND` | samedi et dimanche | celles du PDL |
| Autre fournisseur, `HC_NUIT_WEEKEND` ou `WEEKEND` | samedi et dimanche | 23h-6h |

- Un jour entièrement au prix réduit compte en heures creuses de 0h à 24h pour une offre à heures creuses.
- Les jours fériés sont les 11 jours nationaux, sans les deux jours propres à l'Alsace-Moselle.
- Quand l'offre fixe ses horaires, les plages du PDL et les jours entièrement HC cochés ne comptent pas.
- **Pointe Mobile** : le prix de pointe s'applique aux heures pleines des jours de pointe. Enercoop ne publie pas
  ces jours : ils sont **estimés** d'après les jours rouges Tempo, les 15 premiers de chaque hiver (novembre à
  mars). Le coût peut donc différer de votre facture.
- Sans offre sélectionnée, le fournisseur n'est pas connu : l'option du PDL et ses plages s'appliquent.

> **Mise à jour : ce qui change.** Avant la version qui apporte ces règles, les exports ignoraient les jours fériés, les
> horaires d'Enercoop et le prix de pointe. Le coût exporté sur un an s'écartait d'environ 0,5 % pour EDF et Engie, et de **7 à
> 8 % en trop** pour FlexiWatt 2 saisons (courbe d'essai, 9 kVA). À la mise à jour :
>
> - les capteurs et la carte linky suivent tout de suite les nouvelles règles, sur toute leur période ;
> - dans le panneau Énergie, seules les **nouvelles heures** sont corrigées. Le passé garde l'ancien calcul, et
>   aucune heure n'est comptée deux fois. Les capteurs du mois ou de l'année et le panneau Énergie peuvent donc
>   différer tant que la période contient des jours d'avant la mise à jour ;
> - pour recalculer aussi le passé, lancer un import **Complet** : il efface les statistiques puis les réécrit depuis
>   la base locale. Ce qui est dans Home Assistant et plus dans la base locale est perdu ;
> - la carte linky affiche désormais un coût pour toutes les offres saisonnières (Octopus, LLUM, Enercoop).

> **Mise à jour depuis une version antérieure.** Un contrat à heures creuses était auparavant exporté
> en une seule série (`<prefix>:consumption_<pdl>_base`). Il l'est désormais en deux séries
> (`<prefix>:consumption_<pdl>_hc` et `_hp`). Lancez un import complet des statistiques, puis
> reconfigurez le panneau Énergie avec ces deux séries : l'ancienne série `_base` n'est plus alimentée.

### Tempo (appareils « RTE Tempo » et « EDF Tempo »)

| Entity ID | Valeurs | Description |
|-----------|---------|-------------|
| `sensor.myelectricaldata_tempo_today` | `BLUE` / `WHITE` / `RED` / `Inconnu` | Couleur de la journée Tempo en cours (`color_fr` en attribut) |
| `sensor.myelectricaldata_tempo_tomorrow` | `BLUE` / `WHITE` / `RED` / `Inconnu` | Couleur de la journée Tempo suivante |
| `sensor.myelectricaldata_tempo_days_{blue,white,red}` | jours | Jours consommés dans la saison |
| `sensor.myelectricaldata_tempo_info` | EUR/kWh | Prix du kWh en vigueur (couleur en cours × HP/HC), synthèse de la saison en attributs |
| `sensor.myelectricaldata_tempo_color_current` | `BLUE` / `WHITE` / `RED` | Couleur en vigueur, de 6 h à 6 h |
| `sensor.myelectricaldata_tempo_price_{couleur}_{hc,hp}` | EUR/kWh | Prix Tempo (ex. `price_red_hp`) |

Les prix `tempo_price_*` suivent, dans cet ordre : l'offre Tempo sélectionnée sur un PDL exporté (pour le
Tempo d'EDF, la grille en vigueur aujourd'hui, même si le PDL est resté sur une ancienne), puis
l'offre EDF Tempo en vigueur du catalogue (`valid_from` passé, `valid_to` absent ou futur,
les six prix renseignés), puis, en dernier repli, la grille réglementée codée dans l'application. L'attribut
`source` des capteurs le dit : `selected_offer`, `regulated_offer` (avec `offer_name`) ou `default`. Un
PDL Tempo sans offre sélectionnée publie donc la grille EDF du catalogue, plus une grille figée.

Une journée Tempo va de **6 h à 6 h** (heure de Paris) et les heures creuses de 22 h à 6 h. Entre
minuit et 6 h, `tempo_today`, `tempo_color_current` et le prix de `tempo_info` restent donc ceux de
la veille, en heures creuses ; `tempo_tomorrow` passe à la couleur suivante à 6 h. Le client republie
les capteurs Tempo à 6 h et à 22 h, sans attendre l'export MQTT planifié, et une minute après son
démarrage (une bascule manquée pendant un arrêt est ainsi rattrapée). Le décompte des jours et la
saison (1er septembre au 31 août) suivent la même journée.

`tempo_info` vaut le **prix courant** en EUR/kWh, comme en V1 : le prix `tempo_price_*` de la couleur
en cours et de la période (`HP` de 6 h à 22 h, `HC` sinon). Ses attributs `color`, `period` et
`tempo_day` disent quelle couleur, quelle période et quelle journée Tempo il applique ; `price_source`
reprend la source des prix ci-dessus. Couleur pas encore connue : `tempo_info` et
`tempo_color_current` valent `unknown` (aucun prix deviné).

> **Migration depuis une V2 antérieure (issue #261)** : `tempo_info` valait la couleur du jour
> (`BLUE`…). Une automatisation ou une carte qui lisait cette couleur dans son état doit lire
> `sensor.myelectricaldata_tempo_color_current` (couleur en vigueur, bascule à 6 h) ou l'attribut
> `color` de `tempo_info`. Les attributs utilisés par content-card-linky ne changent pas.

Les attributs `days_blue`, `days_white` et `days_red` de `tempo_info` suivent le format de la carte
content-card-linky : jours restants sur le quota de la saison, en texte (`288 / 300`). Les
attributs `days_{couleur}_detail` donnent les valeurs numériques (`used`, `remaining`,
`reserved_known_days`, `quota`).

### Zen Flex (appareil « EDF Zen Flex »)

Calendrier de l'offre EDF Zen Week-End Option Flex, publié pour tous (comme Tempo), que le PDL ait
cette offre ou non.

| Entity ID | Valeurs | Description |
|-----------|---------|-------------|
| `sensor.myelectricaldata_zen_flex_today` | `ECO` / `SOBRIETE` / `BONUS` / `unknown` | Type du jour (`day_type_fr` et `date` en attributs) |
| `sensor.myelectricaldata_zen_flex_tomorrow` | `ECO` / `SOBRIETE` / `BONUS` / `unknown` | Type du lendemain, `unknown` tant qu'EDF ne l'a pas publié |
| `sensor.myelectricaldata_zen_flex_remaining_sobriete` | jours | Jours Sobriété restants de l'année civile, sur 20 |
| `sensor.myelectricaldata_zen_flex_remaining_eco` | jours | Jours Éco restants de l'année civile, sur 345 (346 les années bissextiles) |

`unknown` signale un jour absent du calendrier : il n'est jamais supposé Éco.

Règles de l'offre (conditions générales d'EDF, annexe « Option Flex ») :

- 20 jours Sobriété au maximum par **année civile** : le décompte repart le 1er janvier, contrairement à la saison
  Tempo (1er septembre au 31 août) ;
- entre le 1er janvier et le 15 avril ou entre le 15 octobre et le 31 décembre, jamais le week-end ni un jour férié,
  5 jours de suite au plus, annoncés la veille à 16 h au plus tard ;
- les jours Bonus sont des jours Éco, en nombre variable : ils n'ont donc pas de compteur de jours restants.

Un jour déjà annoncé (aujourd'hui ou demain) est déduit des jours restants. Comme 20 est un maximum, le nombre de jours
Éco restants est un minimum. Les attributs donnent `used` (jours passés), `reserved_known_days` (aujourd'hui et demain,
s'ils sont connus), `quota`, `year` et `missing_days` ; le capteur Éco a en plus `bonus_days`, les jours Bonus de l'année.
Si un jour passé de l'année manque au calendrier (`missing_days` supérieur à 0), les deux capteurs valent `unknown`
jusqu'à la synchronisation complète.

### EcoWatt (appareil « RTE EcoWatt »)

| Entity ID | Valeurs | Description |
|-----------|---------|-------------|
| `sensor.myelectricaldata_ecowatt_j0` | 1 / 2 / 3 | Signal du jour, valeurs horaires en attributs |
| `sensor.myelectricaldata_ecowatt_j1` | 1 / 2 / 3 | Signal du lendemain |
| `sensor.myelectricaldata_ecowatt_j2` | 1 / 2 / 3 | Signal du surlendemain |

L'attribut `forecast` suit le format de la carte content-card-linky : une clé par heure, de `00 h`
à `23 h`. L'attribut `hourly_values` donne les mêmes valeurs sous forme de liste de 24 éléments.

---

## Panneau Énergie (statistiques)

L'import WebSocket alimente des statistiques externes, à sélectionner dans Paramètres > Tableaux de
bord > Énergie :

| Statistique | Description |
|-------------|-------------|
| `<prefix>:consumption_<pdl>_<série>` | Consommation par série (`base`, `hc`/`hp`, les 6 séries Tempo ou, en option, les 6 séries Zen Flex) |
| `<prefix>:cost_<pdl>_<série>` | Coût de la série, en EUR |
| `<prefix>:cost_<pdl>` | Coût total, toutes séries confondues, en EUR (entité « coûts totaux » du panneau Énergie) |
| `<prefix>:production_<pdl>` | Production |

Le coût utilise l'offre sélectionnée sur le PDL :

- `SEASONAL` : prix d'hiver de novembre à mars, prix d'été d'avril à octobre, et prix de pointe de l'option Pointe
  Mobile d'Enercoop aux heures pleines des jours de pointe ;
- offres à tarif de week-end (`BASE_WEEKEND`, `HC_WEEKEND`, `HC_NUIT_WEEKEND`, `WEEKEND`) : prix de week-end le samedi,
  le dimanche et, selon le fournisseur, les jours fériés. Sans prix de week-end, c'est le prix unique ou le prix des
  heures creuses (cf. [Règles propres à une offre](#règles-propres-à-une-offre)) ;
- `TEMPO` : prix de la couleur et de la période, ceux de l'offre sélectionnée ou, sans offre complète,
  ceux de l'offre EDF Tempo du catalogue en vigueur le jour du coût (midi, heure de Paris) ;
- EDF Zen Flex (`ZEN_FLEX`, ou offre nommée « Option Flex ») : prix Sobriété les jours Sobriété, prix
  Éco les jours Éco et Bonus, d'après le calendrier synchronisé (la remise éventuelle des jours Bonus
  n'est pas modélisée). Les prix Éco et Sobriété sont rangés dans les champs d'hiver et d'été de
  l'offre : la saison au prix HP le plus élevé est la Sobriété. Les heures d'un jour absent du
  calendrier (avant le lancement de l'offre en novembre 2023, ou pendant le rattrapage de l'historique)
  restent sans coût, avec un avertissement dans les logs ; des prix HP identiques laissent la série
  sans coût plutôt qu'avec un coût faux ;
- `EJP` : prix « normal » pour la série `hc`, prix « pointe » pour la série `hp`. Sans offre EJP chiffrée ni
  prix saisis, aucun coût n'est calculé ;
- autres offres : prix unique de la série.

#### Tarif réglementé : le prix de chaque jour

Pour le **Tarif Bleu** d'EDF (Base, Heures Creuses) et **Tempo**, chaque jour est compté au prix en vigueur ce
jour-là, sans rien changer au PDL quand le tarif évolue. Le client suit les grilles successives du catalogue, de
même option et de même puissance que l'offre sélectionnée. La règle vaut pour les statistiques du panneau Énergie,
les capteurs de coût, les coûts de la carte Linky et les prix Tempo publiés.

- Le prix change à minuit, heure de Paris. Pour Tempo, la couleur suit la journée de 6 h à 6 h : le 1er août à 3 h,
  c'est la couleur du 31 juillet au prix du 1er août.
- Un jour dont la grille manque au catalogue est compté au prix de l'offre sélectionnée.
- Les offres de marché et les offres saisies à la main ne changent pas : leur prix vaut pour tous les jours.
- **EJP** (limite connue) : bien que ce soit une option du Tarif Bleu, son prix ne suit pas les grilles successives.
  Le prix de l'offre sélectionnée vaut pour tous les jours, y compris ceux d'avant sa grille (avant le 1er août 2026
  pour la grille actuelle).
- L'abonnement n'est pas exporté vers Home Assistant.

**Coûts déjà importés.** L'import différentiel ne réécrit jamais une heure déjà présente : après la mise à jour, les
nouveaux jours sont justes et les anciens gardent leur ancien prix. Pour les corriger, un import **Complet** est
possible, jamais obligatoire. Il efface d'abord les statistiques du préfixe et ne reconstruit que l'historique présent
dans la base locale : ne le lancez que si celle-ci couvre toute la période à garder.

### Zen Flex par type de jour

Par défaut, un PDL à l'offre EDF Zen Flex est exporté en deux séries, `hc` et `hp`. Avec l'option
`energy_zen_flex_day_types`, il l'est en six séries de consommation et six de coût, comme Tempo :
`eco_hc`, `eco_hp`, `sobriete_hc`, `sobriete_hp`, `bonus_hc`, `bonus_hp`. Le type vaut pour le jour civil
entier (0 h à 24 h), comme le prix. L'option est sans effet sur les PDL à une autre offre.

La case « EDF Zen Flex : une série par type de jour » n'apparaît dans la page **Home Assistant** que si elle peut
servir : l'offre choisie d'au moins un PDL, même inactif, est Zen Flex, ou l'option est déjà enregistrée. Elle reste
aussi visible quand les PDL ou leurs offres n'ont pas pu être lus. Vous ne la voyez pas ? Choisissez d'abord l'offre
Zen Flex sur le PDL. Masquer la case ne change pas la valeur enregistrée.

- Les jours antérieurs au lancement de l'offre (novembre 2023) sont rangés en Éco, sans coût.
- L'export de la consommation et du coût s'arrête avant un jour absent du calendrier synchronisé, avec un
  avertissement dans le résultat de l'import. Il reprend, sans rien perdre, à l'import qui suit l'arrivée de ce
  jour. Si un jour manque durablement, décochez l'option : la consommation en attente part alors dans `hc` et
  `hp`, qui ne dépendent pas du calendrier, au prochain import différentiel. Le coût, lui, attend ce jour.
- Une fois l'option activée, les séries `hc` et `hp` ne sont plus alimentées : sélectionnez les six
  nouvelles séries dans le panneau Énergie. En mode différentiel, elles démarrent juste après la dernière
  heure exportée en `hc` et `hp`, sans l'historique antérieur ; un import **Complet** le reconstruit, mais supprime d'abord toutes les
  statistiques du préfixe, y compris celles qu'il ne sait pas réécrire.
- Une fois l'option désactivée, `hc` et `hp` reprennent là où elles s'étaient arrêtées, donc rattrapent la
  période exportée par type de jour. Si elles n'ont jamais été alimentées (premier import déjà fait en six
  séries), elles reçoivent tout l'historique. Les six séries restent telles quelles : retirez-les du panneau
  Énergie, sinon cette période y est comptée deux fois.
- Pour essayer les six séries sans toucher aux anciennes, changez d'abord `statistic_id_prefix` (par exemple
  `myelectricaldata_flex`) : l'import n'écrit et n'efface que les statistiques du préfixe configuré.

### Courbe de charge ou relevé quotidien, jour par jour

Chaque jour exporté (consommation et production) vient de la courbe de charge quand elle couvre la
journée (23 heures au moins, pour le jour court du passage à l'heure d'été ; le pas de chaque relevé,
30 min, 15 min…, est pris en compte). Sinon, le relevé quotidien d'Enedis du même jour est réparti à
parts égales sur les heures de la journée (23 le jour du passage à l'heure d'été, 25 le jour du
passage à l'heure d'hiver, 02:00 comptant deux fois), et classé heure par heure en HC/HP ou en couleur
Tempo comme la courbe.

Une courbe incomplète (trous, publication partielle) garde ses heures mesurées : seul le **reste** du
relevé quotidien (quotidien moins courbe) est réparti sur les heures sans courbe, de sorte que le total
du jour vaut le relevé quotidien, en import Complet comme en différentiel. Sans relevé quotidien, la
courbe incomplète est exportée telle quelle, sans rien perdre. Si la courbe incomplète atteint ou
dépasse déjà le relevé quotidien (arrondis, relevé corrigé après coup), elle est exportée seule : aucune
valeur négative n'est envoyée, le cumul de Home Assistant ne recule jamais, et le journal du client le
signale (`partial curve at or above the daily reading`).

Cela couvre le client dont la courbe s'arrête quelques jours avant le relevé quotidien (quota Enedis,
courbe pas encore publiée ou non souscrite) : ces jours sont exportés par le quotidien au lieu d'être
absents de l'Energy Dashboard. Sur un jour issu du quotidien, le découpage HC/HP ou Tempo est
approché (consommation supposée constante dans la journée), le total du jour est exact.

Un import **Complet** exporte donc aussi l'historique quotidien antérieur au premier jour de courbe
de charge, qui était ignoré jusqu'ici dès qu'une courbe existait.

### Mode d'import

- **Complet (réinitialise)** : supprime les statistiques du préfixe, puis réimporte tout l'historique
  présent dans la base locale, chaque série partant de 0. Un échec de la suppression n'interrompt pas
  l'import (avertissement dans les logs). Les séries de consommation et de coût d'un PDL en production
  seule ne sont pas supprimées : l'import ne les réécrit plus
  (voir [PDL en production seule](#pdl-en-production-seule)). Celles d'un PDL Tempo ne le sont pas non plus
  tant que le calendrier Tempo local est vide, ni celles d'un PDL Zen Flex exporté par type de jour dont le
  premier relevé manque au calendrier (voir ci-dessous).
- **Différentiel (rapide)** : lit dans Home Assistant la dernière heure et la dernière somme de chaque
  série (consommation, coût et production, séparément), puis n'importe que les heures plus récentes,
  en prolongeant cette somme. Une série sans point sur les 30 derniers jours (Tempo rouge d'avril à
  octobre, PDL dont la synchronisation s'est arrêtée) est retrouvée sur l'historique mensuel de Home
  Assistant. Sans aucune statistique existante pour les PDL importés, l'import différentiel devient un
  import complet, sans aucune suppression. Si aucune heure de consommation d'un PDL n'est encore dans Home
  Assistant alors que la base locale contient ses relevés (calendrier Tempo ou Zen Flex pas encore synchronisé
  au premier import), tout son historique de consommation est importé. Si la lecture des statistiques échoue, l'import
  différentiel s'arrête en erreur, sans rien écrire.

L'export s'arrête à la première heure qu'il ne sait pas encore classer, et la reprend à l'import
suivant : un jour Tempo postérieur au dernier jour connu du calendrier (couleur pas encore publiée),
pour le coût Zen Flex, un jour absent du calendrier après son premier jour connu (rattrapage en cours) ou,
pour la consommation Zen Flex exportée par type de jour, tout jour absent du calendrier depuis le lancement
de l'offre. Un jour Tempo manquant au milieu du calendrier est compté en bleu, avec un avertissement
dans le résultat de l'import ; les jours antérieurs au calendrier sont aussi comptés en bleu.

Avec l'option **Pointe Mobile**, seul le coût dépend du calendrier Tempo : il s'arrête au premier jour d'hiver
postérieur au dernier jour connu (ou au premier jour d'hiver si le calendrier est vide), et l'import différentiel
suivant le rattrape. La consommation n'est jamais retenue. Un jour d'hiver manquant au milieu du calendrier est
compté sans pointe, avec un avertissement.

**Calendrier Tempo vide.** Juste après l'installation, le passage d'un PDL en Tempo ou une panne de la
passerelle, le client peut ne connaître encore aucune couleur. Ni la consommation ni le coût du PDL Tempo ne
sont alors importés, avec un avertissement dans le résultat de l'import (et dans les logs pour un export
planifié) ; la production l'est normalement. L'historique de consommation et de coût déjà présent dans Home
Assistant est conservé, même par un import Complet. Une fois le calendrier synchronisé, l'import différentiel
suivant importe tout ce qui manque si Home Assistant ne contient encore aucune consommation du PDL, ou déjà ses
séries Tempo. Après un changement d'option (`base` ou `hc` / `hp` vers Tempo), un import **Complet** est
nécessaire une fois le calendrier synchronisé : sinon l'historique reste dans les anciennes séries.

La même protection vaut pour Zen Flex par type de jour (`energy_zen_flex_day_types`) quand le jour du premier
relevé, postérieur au lancement de l'offre, manque au calendrier : l'import n'aurait rien écrit à la place de
l'historique. Si le calendrier n'a qu'un trou plus loin, ou si la base contient des relevés antérieurs à
l'offre, un import Complet efface puis réécrit les séries jusqu'au premier jour manquant. Si l'option vient d'être
activée, relancer là aussi un import **Complet** une fois le calendrier synchronisé : sinon l'historique reste
dans `hc` / `hp`, sans les coûts qui n'avaient pas encore pu être calculés.

#### Changement de séries

Sélectionner une offre d'une autre option (Base vers Tempo, HC/HP vers Tempo…) change le nom des séries du
panneau Énergie. Au premier import qui écrit les nouvelles, planifié ou non, un encadré apparaît dans la page
**Home Assistant** du client, avec les noms à choisir. Il reste jusqu'à ce que vous le fermiez.

Dans Home Assistant, Paramètres > Tableaux de bord > Énergie, **remplacez** les anciennes séries par les
nouvelles. En différentiel, les nouvelles commencent là où les anciennes s'arrêtent : aucune heure n'est comptée
deux fois. Deux cas à connaître :

- pour retrouver tout l'historique et ses coûts dans les nouvelles séries, lancer un import **Complet**, qui
  efface les anciennes (et les reconstruit depuis la base locale seulement) ;
- au retour à une option déjà exportée, ses séries rattrapent la période passée dans l'autre option : garder
  les deux jeux dans le panneau Énergie compterait cette période deux fois.

Limites du mode différentiel (un import **Complet** les rattrape) :

- une heure déjà importée n'est jamais réécrite : une correction d'Enedis sur des données déjà
  exportées (relevés quotidiens de J-1 ou J-2) n'est pas reprise, un coût calculé avec un ancien prix non plus ;
- une série qui apparaît après coup (offre choisie plus tard pour le coût, production démarrée après
  la consommation) commence à la date de reprise des autres séries du PDL, sans l'historique antérieur ;
  c'est aussi le cas quand l'option tarifaire du PDL change (par exemple un PDL exporté en `BASE`
  faute d'option, qui passe en Tempo ou en HC/HP une fois l'offre sélectionnée) : les nouvelles
  séries démarrent à la date de reprise et la série `_base` n'est plus alimentée. Cette date n'est
  jamais postérieure à la dernière heure de consommation exportée avec l'ancienne option : aucun jour
  n'est sauté, même quand la production est plus avancée, et aucune heure n'est écrite dans les deux
  découpages. Seul un import Complet reconstruit l'historique des nouvelles séries, en effaçant d'abord
  toutes les statistiques du préfixe (cf. [Changement de séries](#changement-de-séries)) ;
- un jour exporté depuis le relevé quotidien (courbe pas encore disponible) n'est pas réécrit quand
  sa courbe arrive plus tard : le cumul reste juste, seul le découpage HC/HP ou Tempo de ce jour reste
  approché ;
- des plages d'heures creuses modifiées ne valent que pour les nouvelles heures : une heure déjà comptée en heures
  pleines n'est pas ajoutée aux heures creuses, ni l'inverse ;
- un jour absent au moment d'un import, avec des jours plus récents déjà importés, n'est pas repris par le
  Différentiel, même quand ses relevés arrivent ensuite en base : seul un import Complet comble ce trou, et
  l'import le signale (cf. [Jours manquants](#jours-manquants)) ;
- une série qui n'est plus alimentée (offre retirée, production arrêtée) fait relire la base locale
  depuis sa dernière heure à chaque import, ce qui ralentit l'import sans fausser les sommes.

#### Jours manquants

Après chaque import, le client compare la base locale et Home Assistant, du premier jour en base (3 ans au plus)
jusqu'à hier, pour chaque PDL, consommation et production séparément. La page **Home Assistant** affiche le dernier
constat, même après un export planifié : un encadré s'il y a des jours à traiter, une ligne à déplier s'il n'y a que des
jours expliqués. Il n'a pas de bouton Fermer : l'import suivant le met à jour, ou le retire s'il n'y a plus rien à signaler.
Changer l'adresse de Home Assistant ou le préfixe des statistiques le retire aussi : il ne dit rien de la nouvelle
destination, que le prochain import vérifiera. Export Énergie désactivé, seul s'affiche le constat d'un import lancé à la
main, jusqu'au rechargement de la page, et le statut n'en tient pas compte.
Retirer un [PDL partagé](../architecture.md#pdl-partagés-avec-ladmin) efface ses lignes du constat, celles des autres PDL
restent.

| Message | Ce qui se passe | Que faire | Statut |
| --- | --- | --- | --- |
| Il manque des jours | Absents de la base locale et de Home Assistant | Laisser la synchronisation les récupérer | Incomplet |
| En base mais absents de Home Assistant | Arrivés après l'import de jours plus récents, ou production apparue après coup | Lancer un import **Complet** | Incomplet |
| En base mais pas enregistrés par Home Assistant | Home Assistant a refusé une partie de l'import | Relancer un import, puis lire les journaux du client si le message revient | Incomplet |
| En attente chez Enedis | Trois derniers jours, pas encore publiés | Rien | Succès |
| Sans mesure chez Enedis | Enedis a confirmé qu'il n'a rien pour ce jour | Rien | Succès |
| Faute de calendrier | Jour en base, couleur Tempo, type Zen Flex ou jour EJP encore inconnu, ou trou du calendrier qui empêcherait un import Complet d'écrire | Rien : repris ensuite, ou un import suivant demande un Complet | Succès |

L'import **Complet** n'est jamais lancé automatiquement : il efface toutes les séries du préfixe, puis les reconstruit
depuis la base locale. Quand Home Assistant a des jours que la base ne peut pas reconstruire, le message dit combien
seraient perdus. S'il manque encore des jours en base, attendez la synchronisation pour n'en lancer qu'un seul.

À savoir :

- un jour compte comme présent dès qu'une heure se trouve dans une série du PDL, même d'un ancien découpage : un jour
  importé en partie n'est pas signalé, les coûts manquants non plus ;
- tant qu'un jour ancien en base manque dans Home Assistant, chaque import relit toute la base locale pour ce
  contrôle, ce qui le ralentit (quelques secondes par PDL avec 3 ans de courbe) ; un import Complet y met fin ;
- la production n'est contrôlée que pour un PDL qui en a, la consommation que pour un PDL qui n'est pas en production
  seule ;
- si l'historique de Home Assistant ou la base locale ne peut pas être relu, l'import se fait quand même, avec le statut
  Incomplet et un message : l'import suivant refait la vérification.

---

## Exemples

### Carte d'entités

```yaml
type: entities
title: MyElectricalData
entities:
  - entity: sensor.myelectricaldata_linky_12345678901234_consumption
    name: Consommation d'hier
  - entity: sensor.myelectricaldata_linky_12345678901234_consumption_this_month_hc
    name: Heures creuses du mois
  - entity: sensor.myelectricaldata_tempo_today
    name: Tempo
  - entity: sensor.myelectricaldata_ecowatt_j0
    name: EcoWatt
```

### Notification Tempo rouge

```yaml
automation:
  - alias: "Alerte Tempo rouge"
    trigger:
      - platform: state
        entity_id: sensor.myelectricaldata_tempo_tomorrow
        to: "RED"
    action:
      - service: notify.mobile_app
        data:
          title: "Tempo rouge demain"
          message: "Pensez à réduire votre consommation."
```

### Signal EcoWatt rouge

```yaml
automation:
  - alias: "EcoWatt rouge : réduire le chauffage"
    trigger:
      - platform: state
        entity_id: sensor.myelectricaldata_ecowatt_j0
        to: "3"
    action:
      - service: climate.set_temperature
        target:
          entity_id: climate.chauffage_salon
        data:
          temperature: 18
```

### Carte Lovelace communautaire

Pour un affichage plus riche que la carte d'entités, [@Marlboro62](https://github.com/Marlboro62) maintient une carte Lovelace dédiée, [content-card-linky-new](https://github.com/Marlboro62/content-card-linky-new), avec une [démo en ligne](https://marlboro62.github.io/content-card-linky-new/docs/demo.html). Carte et démo sont non officielles, la démo affiche des données fictives : l'installation et la configuration sont décrites dans le dépôt de la carte.

---

## Dépannage

### « Rien à tester » ou broker MQTT manquant

- « Rien à tester » : ni MQTT Discovery (interrupteur allumé et broker) ni l'Energy Dashboard
  (interrupteur allumé, URL et token) n'est exploitable : renseigner l'un des deux
- Page Home Assistant sans métriques MQTT alors que le panneau Énergie fonctionne : normal sans
  broker, la lecture des métriques MQTT n'est tentée que si MQTT Discovery est actif

### Aucune entité créée

- Vérifier que `discovery_prefix` est celui de l'intégration MQTT de Home Assistant
- Écouter le broker : `mosquitto_sub -v -t '<discovery_prefix>/sensor/#'` doit montrer les
  configurations `.../config` retenues
- Vérifier que l'intégration MQTT de Home Assistant est connectée au même broker

### Les identifiants ne correspondent pas à la documentation

Les entités créées par une version antérieure gardent leur ancien `entity_id` (voir
[Identifiant des entités](#identifiant-des-entités-entity_id)).

### Panneau Énergie vide ou sans coût

- Vérifier `ha_url` et `ha_token` (erreur 401 : token invalide ou expiré)
- Dans les logs, une passe Energy Dashboard affiche `[HA-WS] Lancement de l'import vers Energy Dashboard`
  puis le nombre de statistiques importées. Si l'import n'a pas lieu, la raison est indiquée :
  `[HA-WS] Import Energy Dashboard ignoré : URL et jeton Home Assistant manquants dans la configuration de l'export`
  (ou `jeton … manquant`, ou `Energy Dashboard désactivé`). Une passe planifiée sans URL ou sans jeton
  est alors en statut partiel, avec cette raison comme erreur
- Sans offre sélectionnée sur le PDL, aucune statistique de coût n'est importée
- Après un changement d'offre qui change les séries, les sélectionner à nouveau dans le panneau Énergie (cf.
  [Changement de séries](#changement-de-séries))

### Consommation négative ou totaux doublés dans le panneau Énergie

Avant la version qui corrige l'import différentiel, chaque import différentiel faisait repartir les
séries de 0 (une chute de plusieurs milliers de kWh, vue comme une consommation négative) et
réimportait des heures déjà présentes (totaux annuels deux à trois fois trop élevés). Les séries
touchées gardent ces valeurs : lancer **une fois** un import en mode **Complet (réinitialise)**, qui les
supprime et les reconstruit, puis revenir au mode différentiel. Seules les heures encore présentes
dans la base locale sont réimportées.

### Consommation Tempo entièrement en bleu

Jusqu'à la version 2.68.1, un import lancé alors que le calendrier Tempo local était encore vide rangeait
toute la consommation dans les séries bleues, sans avertissement. Le coût était faux, et quelques heures
pouvaient être comptées deux fois à l'import différentiel suivant, qui ne corrige jamais une heure déjà
importée. Pour réparer :

1. ouvrir la page **Tempo** du client et vérifier que les couleurs des jours passés s'affichent : tant que le
   calendrier est vide, l'import conserve l'historique, donc aussi les valeurs fausses ;
2. lancer **une fois** un import en mode **Complet (réinitialise)**, puis revenir au mode différentiel.

L'import Complet reconstruit les séries depuis la base locale : un historique présent dans Home Assistant et
absent de la base locale serait perdu.

### Consommation ou production divisée par deux (client sans courbe de charge)

Quand le client ne dispose que des relevés **journaliers** (pas de courbe de charge, par exemple parce que
Enedis refuse la courbe), l'ancien export divisait ces relevés par deux avant de les répartir sur les
24 heures : le panneau Énergie affichait la moitié de la consommation (ou de la production) Enedis,
sur les séries `base`, `hc`, `hp` et sur la production. Les relevés journaliers sont déjà en Wh : ils
sont désormais pris tels quels. La courbe de charge (30 min, 15 min…) n'est pas concernée.

Les heures déjà importées gardent l'ancienne valeur :

- **Complet (réinitialise)** : supprime les séries et les reconstruit depuis la base locale, tout
  l'historique est corrigé. Les journaliers étant synchronisés sur 3 ans, la base locale couvre en général
  tout l'historique d'un client sans courbe. L'historique présent dans Home Assistant et absent de la base
  locale serait en revanche perdu ;
- **Différentiel** : les nouvelles heures sont justes et le cumul reste continu, mais l'historique déjà
  importé reste divisé par deux.

Choisissez selon que vous préférez un historique entièrement corrigé ou conserver ce qui précède la
base locale.

---

## Code source

```
apps/api/src/services/exporters/home_assistant.py
```
