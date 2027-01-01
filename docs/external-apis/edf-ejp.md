---
sidebar_position: 5
title: API EDF EJP
description: Calendrier des jours EJP (pointe mobile) de l'option EJP d'EDF
---

# API EDF EJP (calendrier-jours-effacement)

L'option EJP d'EDF (issue #299) n'a pas d'heures creuses : tout est en **heures normales**, sauf la
**pointe mobile**, de 7 h à 1 h le lendemain, les jours EJP. Il y en a 22 au plus par saison, du
1er novembre au 31 mars, annoncés la veille.

MyElectricalData lit ce calendrier dans l'API utilisée par le site d'EDF. Elle n'est pas documentée et
peut changer sans préavis.

## Requête

```http
GET https://api-commerce.edf.fr/commerce/activet/v1/calendrier-jours-effacement?option=EJP&dateApplicationBorneInf=2026-11-01&dateApplicationBorneSup=2027-03-31&identifiantConsommateur=src
Accept: application/json
application-origine-controlee: site_RC
situation-usage: Jours Effacement
```

Sans les en-têtes `application-origine-controlee` et `situation-usage`, EDF répond 400.

## Réponse et pièges (mesurés le 31/12/2026)

Chaque jour de la plage porte un `statut` : `EJP`, `NON_EJP` ou `HORS_PERIODE_EJP`.

- **Un jour futur pas encore annoncé est rendu `NON_EJP`** (vu jusqu'à la fin de la saison) : rien n'est
  enregistré au-delà d'aujourd'hui, heure de Paris.
- `HORS_PERIODE_EJP` est normal d'avril à octobre, mais veut dire « inconnu » pour les hivers d'avant la
  saison 2019-2020, qu'EDF ne publie pas.
- Une saison par requête : une plage de 14 mois est refusée (500).
- Les 22 jours sont un maximum (15 en 2019-2020) : le compte n'est jamais complété.

Comme pour [Zen Flex](./edf-zen-flex.md), seule une réponse `application/json` est acceptée, et la première
erreur arrête la passe.

## Utilisation dans MyElectricalData

- **Mode serveur** : `services/edf_ejp.py`, au plus une lecture par heure : la saison en cours, et les
  saisons passées encore incomplètes (une requête chacune). Un refus est signalé une seule fois dans les
  logs tant qu'il dure. Table `ejp_days`.
- **Route publique** : `GET /ejp/days?start=&end=` (`date`, `is_peak`). Un jour d'hiver absent est inconnu,
  jamais normal par défaut.
- **Mode client** : synchronisation depuis la passerelle, jamais d'appel direct à EDF. Synchro complète tant
  que le calendrier local a des trous, puis seulement les 7 derniers jours. Une passerelle qui n'a pas
  encore la route (404) est tolérée.
- **Règle unique** : `services/exporters/ejp_rule.py` (exports) et `apps/web/src/utils/ejp.ts` (pages),
  vérifiées par la même table `apps/api/tests/fixtures/ejp_rule.json`. Elle s'applique quand l'offre choisie
  est EJP ou, sans offre, quand l'option du compteur est EJP.
