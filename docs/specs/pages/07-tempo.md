---
name: tempo
id: tempo
path: /tempo
description: Calendrier TEMPO EDF avec couleurs des jours et statistiques
mode_client: true
mode_server: true
menu: Tempo
---

# Tempo

Page affichant le **calendrier TEMPO** d'EDF avec les couleurs des jours et statistiques.

## Features

| Feature               | Statut |
| --------------------- | ------ |
| Calendrier mensuel    | FAIT   |
| Navigation mois/annee | FAIT   |
| Statistiques couleurs | FAIT   |
| Jours restants        | FAIT   |
| Legende               | FAIT   |
| Informations TEMPO    | FAIT   |

## Fichiers

| Type    | Fichier                            |
| ------- | ---------------------------------- |
| Page    | `apps/web/src/pages/Tempo.tsx`     |
| API     | `apps/web/src/api/tempo.ts`        |
| Backend | `apps/api/src/routers/tempo.py`    |
| Service | `apps/api/src/services/tempo_forecast.py`, `tempo_forecast_history.py` |

## Details implementation

### Calendrier TEMPO (FAIT)
- Affichage mensuel des jours
- Couleurs par jour :
  - 🔵 Bleu : moins chers (300 jours/an, 301 si la saison contient un 29 février)
  - ⚪ Blanc : intermédiaires (43 jours/an)
  - 🔴 Rouge : plus chers (22 jours/an)
- Navigation mois/années
- Jour actuel mis en évidence

### Statistiques (FAIT)
- Compteur par couleur pour l'année
- Jours restants par couleur : quota de la saison moins les jours connus, demain déduit dès son annonce, jamais sous zéro (même règle dans les exports)
- Progression visuelle avec barres

### Legende (FAIT)
- Explication des couleurs
- Nombre de jours autorisés par couleur

### Informations (FAIT)
- Explication du tarif TEMPO
- Avantages et contraintes
- Lien vers documentation EDF

### Prévisions (FAIT, MED-235 / #278)
- Route `GET /api/tempo/forecast?days=1..6` (publique), liste affichée sous le calendrier
- **La couleur publiée par RTE prime** : un jour déjà publié (le lendemain, vers 10 h 40) sort à 100 % de
  la couleur réelle, `forecast_type` = `RTE_PUBLISHED`, confiance `high`. Cette couleur décrémente aussi
  le stock de jours restants des jours suivants
- Sans publication : estimation d'après les seuils RTE (consommation nette moins solaire et éolien,
  stock restant), probabilités **calibrées** sur les couleurs réelles de la saison 2025-2026, mesurées hors
  échantillon sur 2026-2027
  (`CALIBRATION_NON_BLUE`, `CALIBRATION_RED_SHARE` de `apps/api/src/services/tempo_forecast.py`), plus de
  barème écrit à la main ni de plafond fictif à 95 %
- Confiance : `high` = jour publié ou dimanche ; `medium` si la probabilité la plus forte atteint 80 % (J+1)
  ou 90 % (J+2 à J+6) ; sinon `low` (toujours `low` sans donnée de consommation)
- Cache Valkey 4 h, clé `tempo:forecast:<MODEL_VERSION>:<date>:<n>` (une montée de version du modèle
  invalide le cache sans purge), contrôlé à la lecture : une prévision calculée avant
  une publication est recalculée. Mode client : la prévision vient de la passerelle, la couleur réelle déjà
  synchronisée la recouvre côté API et côté page
- La page affiche un avertissement « prévision indicative » (justesse mesurée) et une légende
  Publié par RTE / Fiable / Modéré / Estimé
- Mesure rejouable en lecture seule : `apps/api/scripts/tempo_backtest.py` (sources publiques : API
  `/tempo/days`, ODRE éCO2mix). Limites : l'historique des prévisions RTE n'est pas public, donc J+1 est
  rejoué avec `prevision_j1` d'éCO2mix et la production réalisée, J+2 à J+6 avec la consommation réalisée :
  bornes hautes de la justesse. Hors échantillon 2026-2027, J+1 : justesse 0,894, Brier 0,134 (0,304 avant)
- MED-238 (`MODEL_VERSION` 2026.12.13) : normalisation officielle RTE 2016, `(conso_nette - 46050) / 2160`,
  calibrations réajustées sur 2025-2026 (`scripts/tempo_fit.py`) ; éolien terrestre et en mer additionnés
  (ils étaient moyennés ensemble, soit environ la moitié de l'éolien) ; consommation moyennée sur la
  journée Tempo 6 h-6 h (heures 0-6 h de J+2 prises dans la prévision D-2, production en jour civil) ;
  une journée n'est calculée que si ses valeurs couvrent au moins 12 heures de son propre jour
  (6 h-24 h, durée lue sur `end_date`, au quart d'heure) ou si elle a une valeur journalière (MED-238 : la nuit, avant publication RTE, D-1 n'a qu'un point et D-2 est vide,
  J+2 était moyenné sur les seules heures 0-6 h du lendemain) ; sinon prévision estimée par le stock ;
  jamais de rouge un jour férié ni,
  depuis le 1er novembre 2026 (CRE), le 24 ou le 31 décembre. Rejeu hors échantillon 2026-2027 :
  J+1 0,942 / Brier 0,105 (n 104), hiver J+1 0,864 / 0,242 (n 44), J+2..6 0,881 / 0,155 (n 505), hiver
  J+2..6 0,727 / 0,354 (n 220), contre 0,894 / 0,134, 0,750 / 0,316, 0,822 / 0,209 et 0,591 / 0,481 pour la
  2.42.0. Sur 2025-2026 (apprentissage), légèrement en dessous de la 2.42.0 (J+1 0,868 contre 0,879) : le gain hors échantillon repose sur 6 semaines d'hiver, la justesse mesurée
  par version (`/tempo/forecast/accuracy`) tranchera. La règle des 5 rouges d'affilée est sans objet (le
  week-end, jamais rouge, remet le compteur à zéro). Le rejeu ne peut pas mesurer le gain de la journée
  6 h-6 h à J+1 (heures 0-6 h de J+2 par persistance, pour éviter toute fuite du réalisé)
- MED-270 (`MODEL_VERSION` 2026.12.21, #278) : tunnel mensuel des rouges de la délibération CRE 2026-189
  (21/10/2026, figure 1 p. 6), à partir du 1er novembre 2026 (`RED_TUNNEL_START`). Cumul de rouges de la
  saison à la fin de chaque mois, minimum et maximum (`RED_TUNNEL`) : novembre 0-3, décembre 6, janvier
  13-19, février 20-22, mars 22. Candidats d'un mois (`red_candidates`) : jours ouvrés hors fériés et 24/31
  décembre, après la date de référence, hors jours publiés. Le cumul ne compte que les rouges CERTAINS
  (comptés, publiés même plus loin dans le mois, forcés plus tôt dans la prévision), jamais un rouge
  seulement prédit. Quand l'horizon franchit une fin de mois, la borne de ce mois encadre le cumul du
  suivant : le maximum se compare à la borne basse, le minimum à la borne haute. États par jour
  (`factors.red_tunnel_state`) : `excluded` (maximum du mois atteint, 0 % de rouge), `forced` (il faut un
  rouge sur chacun des candidats restants, 100 %, confiance haute ; c'est aussi l'apurement du dernier
  candidat quand il est le seul restant), `open` (un rouge seulement prédit plus tôt ne vide pas le stock
  du jour : au moins 1), `not_candidate`, `published` (la couleur publiée prime).
  Dans le tunnel, le stock du seuil rouge RTE est le stock autorisé du mois au taux ramené à la saison
  (`red_threshold_stock` = autorisé x candidats de la saison / candidats du mois, plafonné au stock de la
  saison) : le mois ne pèse que s'il est plus rare que la saison. Facteurs ajoutés : `red_required_month`,
  `red_allowed_month`, `red_candidates_month`, `red_last_candidate`, `red_threshold_stock` (null hors
  tunnel). Rejeu 2026-09-01..2026-12-21 : aucune violation du tunnel, métriques de l'hiver J+1 identiques au
  modèle précédent (0,882 / Brier 0,243, rappel rouge 0,5) ; 19 lignes sur 432 bougent de 2,7 points au plus
  (novembre et décembre), la saison 2025-2026 est inchangée ; la saison est trop courte pour calibrer.
  La courbe guide (1/6/16/21/22) et les seuils RTE publiés restent à intégrer (lot 2)
- MED-271 (`MODEL_VERSION` 2026.12.21.2, #278 suite) : invariant de somme des P(rouge) en fin de mois.
  Quand le cumul de fin de mois est fixé (rouges requis = rouges autorisés > 0, ex. décembre = 6) et que
  TOUS les candidats restants du mois sont des jours `open` de l'horizon, la somme de leurs P(rouge) vaut
  exactement 100 x rouges requis, quelle que soit la consommation (`red_sum_overrides`). Répartition au
  prorata de la part rouge NON arrondie du modèle (`distribute_reds`, uniforme si elle est nulle, plafond
  100 % avec report), le reste allant au bleu et au blanc au prorata (`rebalance_red`) ; arrondi au
  dixième au plus fort reste (`round_tenths_keeping_sum`), donc 100,0 % pile. Le classement relatif des
  jours reste celui du modèle : à basse consommation le partage est presque uniforme (ex. 31,2 / 33,3 /
  35,5 % pour les 28, 29 et 30/12 à 50 GW). Mois précédent incertain (requis différent d'autorisés) ou
  candidat hors horizon : rien n'est imposé (le 23/12 vu du 21/12 ne bouge pas). Le calcul porte toujours
  sur l'horizon complet (`FORECAST_MAX_DAYS` = 6) : la probabilité d'un jour ne dépend pas du paramètre
  `days`. Le 24/12, J+6 = 30/12 : les 28, 29 et 30 entrent dans l'horizon et l'invariant s'applique

### Historique et justesse mesurée (FAIT, MED-238)
- Mode serveur : chaque calcul de `/tempo/forecast` (route et scheduler) écrit ses prévisions dans
  `tempo_forecast_records` (jour du calcul, jour visé, horizon, probabilités, entrées conso / solaire /
  éolien / normalisée / seuils / stock restant, `model_version`). Upsert sur (jour du calcul, jour visé,
  version) : le dernier calcul du jour l'emporte. Les jours déjà publiés par RTE ne sont jamais écrits
  (ils feraient sortir J+1 à 100 %). Une erreur d'écriture est journalisée, la prévision sert quand même
- `MODEL_VERSION` (`apps/api/src/services/tempo_forecast.py`) : à incrémenter à chaque changement de
  constante, pour ne pas mélanger les mesures de deux modèles
- Route publique `GET /api/tempo/forecast/accuracy` : par version et par horizon, `n`, `accuracy`, `brier`
  (somme sur les trois couleurs, comme le backtest), `reliable` (n >= `min_samples`, 30), sur l'année
  (`rows`) et de novembre à mars (`winter_rows`). Un jour sans couleur publiée n'est pas compté. Mode
  client : la route relaie la passerelle (le client n'enregistre rien)
- Route publique `GET /api/tempo/forecast/history` (mode serveur seulement, `?model_version=`) : une ligne
  par prévision émise dont la couleur réelle est publiée, au format du rejeu de `tempo_backtest.py` ;
  elle alimente `tempo_fit.py --url` (recalibrage sur l'historique réel). Données RTE publiques seulement
- Page : dès que la version courante a 30 prévisions du lendemain comparées, l'avertissement affiche la
  justesse mesurée (lendemain, hiver, J+2 à J+6, chacun soumis au même seuil) ; en dessous, il garde le
  texte du rejeu (borne haute)
- Recalibrage : `apps/api/scripts/tempo_fit.py` (voir son en-tête pour la procédure)

## Notes importantes

- Données mises à jour quotidiennement
- Couleurs futures connues veille pour lendemain
- Gestion automatique années transition (sept-août)
- Données historiques en base
