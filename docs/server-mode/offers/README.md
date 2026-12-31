# Scrapers de Prix des Fournisseurs d'Electricite

Ce dossier contient la documentation des scrapers de prix pour chaque fournisseur d'electricite supporte par MyElectricalData.

## Vue d'ensemble

Un scraper lit les grilles tarifaires officielles d'un fournisseur, à la demande d'un administrateur. Chaque scraper :

1. **Télécharge** les documents publics du fournisseur
2. **Lit** la date de la grille et les prix TTC, puissance par puissance
3. **Refuse** un document entier si une ligne de prix ou la date n'a pas la forme attendue ; les autres sont lus
4. **Nomme** dans `unread` ce qui manque : document indisponible ou refusé, puissance absente ou illisible

Aucun prix n'est codé en dur : un prix affiché a été lu dans un document (MED-283).

## Architecture commune

Tous les scrapers heritent de la classe de base `BasePriceScraper` (`apps/api/src/services/price_scrapers/base.py`).

### Classe OfferData

Structure de donnees pour une offre:

| Champ | Type | Description |
|-------|------|-------------|
| `name` | str | Nom commercial seul (ex: "Tarif Bleu"). La puissance est dans `power_kva` et l'option dans `offer_type`, jamais dans le nom (MED-22). Seule exception : « Zen Week-End - Option Flex », que l'export Home Assistant reconnaît à ce nom |
| `offer_type` | str | Type: BASE, HC_HP, TEMPO, SEASONAL, etc. |
| `description` | str | Description detaillee |
| `subscription_price` | float | Abonnement mensuel TTC (EUR/mois) |
| `base_price` | float | Prix kWh Base TTC |
| `hp_price` | float | Prix kWh Heures Pleines TTC |
| `hc_price` | float | Prix kWh Heures Creuses TTC |
| `power_kva` | int | Puissance souscrite : 3, 6, 9, 12, 15, 18, 24, 30, 36 kVA, et toutes de 3 à 36 chez TotalEnergies et ALPIQ |
| `valid_from` | datetime | Date de debut de validite |
| `offer_url` | str | Adresse du document lu, reportée sur l'offre comme page de l'offre |
| `source_url` | str | Adresse demandée du document lu, même si elle redirige |
| `source_read_on` | date | Jour de lecture, heure de Paris |
| `source_sha256` | str | Empreinte SHA-256 des octets téléchargés |

### Types d'offres supportes

| Type | Description |
|------|-------------|
| `BASE` | Option tarifaire Base (prix unique) |
| `HC_HP` | Option Heures Creuses / Heures Pleines |
| `TEMPO` | Option Tempo EDF (6 tarifs selon jours) |
| `SEASONAL` | Tarifs saisonniers (hiver/ete) |
| `HC_NUIT_WEEKEND` | Heures creuses nuit et week-end |
| `BASE_WEEKEND` | Base + tarif reduit week-end |
| `HC_WEEKEND` | HC/HP + tarif reduit week-end |
| `ZEN_FLEX` | EDF Zen Flex (jours Eco/Sobriete) |

Pour les trois types week-end, le coût affiché par le simulateur et la page Consommation (€) suit une règle propre au
couple fournisseur et type (jours fériés, heures creuses de semaine), décrite dans
[05-simulator](../../specs/pages/05-simulator.md). Un fournisseur absent de `PROVIDER_RULES`
(`apps/web/src/utils/simulatorWeekend.ts`), nouveau ou renommé, retombe sur la règle par défaut, sans jour férié.

### Corriger le type d'une offre au catalogue (issue #256, MED-193)

Le type d'une offre ne change pas que le catalogue : choisir une offre recopie son type dans
`pdls.pricing_option`. Les exports du client (Home Assistant, MQTT, VictoriaMetrics) lisent d'abord l'offre
choisie dans le client, puis `pdl.pricing_option` (`effective_option`, MED-293). Les exports appliquent la même règle par couple
fournisseur et type que la page Euro (`apps/api/src/services/exporters/offer_rules.py`, MED-311) : ajouter un
fournisseur se fait des deux côtés, la table `apps/api/tests/fixtures/offer_rules_web.json` échoue sinon.

- `PUT /energy/offers/{id}` et une contribution `UPDATE_OFFER` qui changent `offer_type` recalent aussi
  les PDL qui ont choisi l'offre ET portent encore l'ancien type. Un PDL passe a la main sur une autre
  option, ou sans option, n'est pas touche. Le client auto-heberge suit a la prochaine synchro des offres
  (offre choisie dans le client) ou au prochain `sync_pdl_list` (option de la passerelle).
- Une contribution de nouvelle offre est refusee (`INVALID_DATA`, avant toute ecriture, aussi en lot)
  quand son nom existe deja chez le meme fournisseur sous une option week-end (`HC_NUIT_WEEKEND`,
  `HC_WEEKEND`, `BASE_WEEKEND`, `WEEKEND`) et qu'elle n'en est pas une : la cloture d'une grille filtre
  sur le type, une grille en `HC_HP` ouvrirait une seconde grille courante sans jamais clore l'autre.
  `BASE` et `HC_HP` d'un meme nom restent permis.
- Le prix HC de week-end d'une offre `HC_NUIT_WEEKEND` est lu par l'export, le simulateur et la page Euro (a defaut, le
  prix HC) ; le prix HP de week-end ne l'est jamais. On les aligne sur `hc_price` quand l'offre n'en a pas d'autre.

## Conventions de l'API des offres

`GET /api/energy/offers` écrit, à côté de `data`, ce que tous les prix du catalogue sous-entendent (MED-298, issue #295).
Les noms et les valeurs suivent le format [OETM](https://github.com/ovarilo/open-energy-tariff-model).

```json
"conventions": {
  "currency": "EUR",
  "price_basis": "TAX_INCLUDED",
  "subscription_price_period": "MONTH",
  "energy_price_unit": "kWh",
  "time_zone": "Europe/Paris",
  "tempo": { "day_starts_at": "06:00", "off_peak_hours": "22:00-06:00" }
}
```

| Champ | Sens |
|-------|------|
| `currency` | Tous les prix sont en euros |
| `price_basis` | Prix toutes taxes comprises. C'est la règle du catalogue : les scrapers lisent la colonne TTC et les formulaires demandent des prix TTC, mais le serveur ne le contrôle pas offre par offre |
| `subscription_price_period` | `subscription_price` est un prix par mois |
| `energy_price_unit` | Les autres prix sont par kWh |
| `time_zone` | Fuseau des horaires et des jours tarifaires. `valid_from` et `valid_to` restent des instants ISO |
| `tempo.day_starts_at` | Un jour Tempo va de 6 h à 6 h le lendemain et garde sa couleur la nuit |
| `tempo.off_peak_hours` | Heures creuses de toutes les offres `TEMPO`, les mêmes pour les trois couleurs. Elles l'emportent sur un `hc_schedules` rempli par erreur : ni le site ni les exports ne le lisent pour une offre Tempo |

Les heures creuses des autres offres n'y sont pas. Ce sont celles du compteur, sauf quand l'offre fixe les siennes :

- `HC_NUIT_WEEKEND` : tout le week-end, et de 23 h à 6 h en semaine dans le simulateur ;
- « Zen Week-End - Option Flex » : 13 h à 18 h et 20 h à 8 h ;
- « FlexiWatt 2 saisons » (Enercoop) : des plages différentes en hiver et en été.

`hc_schedules` est prévu pour porter ces horaires, mais aucune offre du catalogue ne le remplit encore. Vide, il ne veut
donc pas dire que l'offre suit le compteur.

Les offres de `data` ne changent pas : un client plus ancien ignore `conventions`.

### Compression et cache

Sans `provider_id`, la liste (avec ou sans `include_history`) est calculée une fois, puis gardée compressée dans Valkey
(MED-74). Avec le catalogue du 1er janvier 2027 :

| Appel                  | Offres | JSON   | Gzip    |
| ---------------------- | ------ | ------ | ------- |
| `include_history=true` | 4 622  | 4,8 Mo | 0,27 Mo |
| sans historique        | 2 009  | 2,1 Mo | 0,12 Mo |

- **Compression** : un client qui envoie `Accept-Encoding: gzip` reçoit `Content-Encoding: gzip`. Les autres reçoivent le
  même JSON, non compressé. Les navigateurs et la plupart des bibliothèques HTTP s'en chargent seuls ; avec curl, ajouter
  `--compressed`.
- **Fraîcheur** : une offre créée, modifiée ou supprimée par l'API se voit à l'appel suivant, sur tous les serveurs.
- **Délai de 300 s au plus** : une écriture faite hors de l'API (SQL, script, migration, offres EDF par défaut recréées
  au démarrage), une offre qui atteint son `valid_to`, ou une écriture faite pendant que Valkey est injoignable.
- **`timestamp`** : heure à laquelle la liste a été lue dans le catalogue, et non heure de l'appel.
- **Hors cache** : la liste filtrée par `provider_id` n'est ni gardée ni compressée. En mode client, l'API n'applique ni
  cache ni compression : le nginx de son image compresse déjà les réponses.

Tout nouveau code qui écrit dans `energy_offers` appelle `invalidate_offers_cache()`
(`apps/api/src/services/offer_list_cache.py`) juste après son `commit()`, jamais avant : une lecture entre les deux
remettrait l'ancienne liste en cache.

## Licence des données

Les données du catalogue (prix, abonnements, dates) sont sous licence CC BY 4.0. Pour les réutiliser, citez
MyElectricalData avec un lien vers le site :

```markdown
Source : [MyElectricalData](https://www.myelectricaldata.fr), données sous licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.fr).
```

Périmètre, exclusions et limites : [LICENSE-DATA.md](https://github.com/MyElectricalData/myelectricaldata_new/blob/main/LICENSE-DATA.md). La réponse de l'API ne porte pas de mention de licence.

## Source de chaque prix

Chaque offre de `data` porte trois champs, toujours présents, `null` quand la valeur est inconnue (MED-300, issue #295) :

| Champ | Type | Sens |
|-------|------|------|
| `source_url` | texte ou `null` | Adresse du document où le prix a été lu |
| `source_read_on` | `AAAA-MM-JJ` ou `null` | Jour de lecture, heure de Paris. L'heure n'est pas gardée |
| `source_sha256` | 64 caractères hexadécimaux minuscules ou `null` | Empreinte du fichier lu : une même adresse peut servir une autre édition plus tard |

Les trois décrivent une seule lecture : pas d'empreinte sans date, pas de date sans adresse. La source prouve un prix,
elle ne survit donc jamais à un prix qui change :

| Geste | Source |
|-------|--------|
| Synchronisation d'un fournisseur : création, correction, remplacement | celle de la lecture, jamais reprise de l'ancienne grille |
| Synchronisation d'un fournisseur : prix inchangés | rien n'est écrit |
| Contribution : nouvelle grille ou prix corrigé | la fiche des prix, avec la date et l'empreinte si le contributeur les déclare |
| Contribution identique du même jour | complète une source entièrement vide, sinon la garde |
| Mise à jour (`UPDATE_OFFER`, `PUT /energy/offers/{id}`) | remplacée si un prix change ou si une lecture est fournie ; vidée si le prix change sans elle |
| `PUT` qui renvoie la source déjà enregistrée | pas une nouvelle lecture : gardée à prix égal, vidée si un prix change |
| Clôture sans changement de prix, renommage, réactivation | gardée |
| Prix saisis dans le client | `null` |

- La date et l'empreinte d'une contribution sont **déclarées** par son auteur : le serveur n'ouvre pas le document.
- `offer_url` est définie comme la page de l'offre, mais beaucoup d'offres y portent encore l'adresse d'un PDF : ne pas
  la supposer toujours page de vente.
- Les grilles d'avant MED-300 restent à `null` jusqu'à leur prochain changement de prix, sauf Tarif Bleu et Tempo
  (voir [EDF](./edf.md#source-des-grilles-réglementées)).
- Un client suit la passerelle : un champ `null` s'efface chez lui, un champ absent (passerelle plus ancienne) garde la
  valeur locale tant que les prix ne changent pas, et la vide avec eux.
- Une mise à jour par contribution (`UPDATE_OFFER`) se déclare par `pricing_data` : avec `power_variants`,
  l'approbation est refusée, la grille n'est pas touchée.

## Fournisseurs lus

| Fournisseur | Fichier | Source | Offres lues |
|-------------|---------|--------|-------------|
| [EDF](./edf.md) | `edf_scraper.py` | 6 PDF | 118 |
| [TotalEnergies](./totalenergies.md) | `totalenergies_scraper.py` | 10 PDF | 616 |
| [Mint Énergie](./mint.md) | `mint_scraper.py` | 3 PDF | 51 |
| [Alterna](./alterna.md) | `alterna_scraper.py` | 3 PDF | 54 |
| [ALPIQ](./alpiq.md) | `alpiq_scraper.py` | 1 PDF | 63 |

### Fournisseurs sans scraper

Un scraper n'existe que si une source publique et stable du fournisseur se lit pour de vrai. Ces six fournisseurs restent
au catalogue avec leurs offres, tenues à jour par les contributions (relevé du 26/12/2026) :

| Fournisseur | Raison du retrait |
|-------------|-------------------|
| Enercoop | document introuvable (404), page des tarifs fermée aux robots, adresses de PDF changeantes |
| Priméo Énergie | document introuvable (404), nouvelle grille en image |
| Vattenfall | plus d'offre depuis le 01/07/2026, clients repris par Alterna |
| Ekwateur | aucun prix dans la page servie |
| Engie | site officiel fermé aux robots ; l'ancienne source était un comparateur |
| Octopus Energy | site officiel fermé aux robots ; l'ancienne source était un comparateur |

## Contrôle hebdomadaire des grilles

Un second outil surveille tout le catalogue, fournisseurs sans scraper compris, et **ne corrige rien** (MED-315).
Chaque lundi, le workflow `catalogue-watch.yml` compare le catalogue public aux grilles publiées. Quand la variable de
dépôt `CATALOGUE_WATCH_OUTPUT` vaut `issue`, il tient à jour une seule issue GitHub (label `catalogue-grilles`) et ne la
commente que si la liste change.

Il signale les offres retirées de la vente, les nouvelles éditions et les nouvelles grilles, et liste les pages à lire à
la main. Chaque ligne se vérifie avant d'être corrigée : par un scraper pour les fournisseurs qui en ont un, sinon par
une contribution ou l'administration.

Règles, limites et lancement à la main :
[scripts/catalogue_watch](https://github.com/MyElectricalData/myelectricaldata_new/tree/main/scripts/catalogue_watch).

## Mise a jour des tarifs

Les tarifs se mettent à jour un fournisseur à la fois, en deux temps (MED-282) :

```bash
# 1. Aperçu, sans écriture : rend l'empreinte (fingerprint), les clés et les identifiants
GET /api/admin/offers/preview?provider=EDF

# 2. Application de cet aperçu
POST /api/admin/offers/apply?provider=EDF
{ "fingerprint": "...", "create": [], "close": [] }
```

- Sans choix, seules les mises à jour de prix annoncées sont écrites.
- Une nouvelle offre n'est créée que si sa clé est dans `create`.
- Une offre absente du site n'est fermée que si son identifiant est dans `close`.
- Une offre dont la grille ou la puissance n'a pas été lue est dans `offers_untracked` : la fermer est refusé
  (`INVALID_CHOICE`).
- Ce qui n'a pas pu être lu est nommé dans `unread`, sans bloquer le reste.
- Un aperçu périmé est refusé (`PREVIEW_STALE`) : le relancer.

Règles détaillées : `docs/specs/pages/admin/07-offers.md`.

## Utilisation

### Executer un scraper manuellement

```python
from src.services.price_scrapers import EDFPriceScraper

scraper = EDFPriceScraper()
offers = await scraper.scrape()

for offer in offers:
    print(f"{offer.name}: {offer.base_price} EUR/kWh")
```

### Avec des URLs personnalisées

```python
# Adresses enregistrées en base (champ scraper_urls du fournisseur) ; NULL = adresses par défaut du code
scraper = EDFPriceScraper(scraper_urls=["https://example.com/tarifs.pdf"])
offers = await scraper.scrape()
print(scraper.unread, scraper.failure_reason)
```

Un document est reconnu à son contenu, jamais au rang de son adresse. Les adresses par défaut ne sont pas enregistrées
en base : changer celles du code suffit, sauf pour une liste modifiée à la main.

## Téléchargement

`safe_download.py` est le seul point de téléchargement. L'adresse vient d'un écran d'administration, donc :

- seuls `http` et `https` sont acceptés, sans identifiants ;
- toutes les IP du site doivent être publiques, sinon l'adresse est refusée ;
- la connexion se fait à l'IP contrôlée, et chaque redirection (5 au plus) repasse par le même contrôle ;
- un document dépasse 20 Mo ou 60 secondes : il est abandonné.

`PUT /api/energy/providers/{id}` applique le même contrôle et répond `INVALID_URL` sans rien écrire.

## Lecture d'une grille

- `pdf_lines.py` rend les lignes d'après la **position** des caractères. Le texte brut d'un PDF suit l'ordre d'écriture et
  mélange les colonnes : un prix changeait de puissance.
- `grid_rows.py` lit ces lignes. Une ligne qui ressemble à une ligne de prix est lue en entier, ou la grille est refusée
  (`GrilleInattendueError`).
- Un prix est lu d'après son rang : les intitulés des colonnes doivent être ceux attendus, et le prix du kWh plausible
  (entre 0,03 et 2 €), sinon rien n'est repris.
- Deux dates de grille différentes dans un document le font refuser. Deux adresses qui servent la même grille : la seconde
  est nommée « non lue » dans l'aperçu.
- Un document refusé ne rend aucun prix et n'arrête pas les autres. Ses offres deviennent « non suivies », jamais
  « absentes » (MED-290). La lecture n'échoue que si aucun document n'est exploitable, ou sur une panne du lecteur
  lui-même (processus de lecture tué).
- Les documents d'un fournisseur sont lus deux à la fois (`PARALLEL_DOCUMENTS`), puis triés dans l'ordre des adresses :
  l'ordre d'arrivée ne change rien au résultat. L'aperçu doit tenir sous le délai du proxy (60 s par défaut).
- Le nom rendu est celui du catalogue : sous un autre nom, une offre connue serait proposée en création.

### Prix en cellule fusionnée (Mint, ALPIQ, Zen Fixe)

Quand un prix vaut pour plusieurs puissances, il n'est écrit qu'une fois, au milieu de leurs lignes. Le lecteur cherche le
découpage des puissances qui place chaque prix au milieu de son groupe, et refuse s'il n'y en a pas exactement un. Une
ligne manquante décalerait ce milieu : toute l'échelle des puissances est donc exigée d'abord.

## Ajouter un fournisseur

1. Vérifier que la source est publique, stable, datée et permise par le `robots.txt` du site
2. Relever la place des caractères du PDF, sans l'ajouter au dépôt (`uv run python -m tests.grilles_pdf ~/grille.pdf`,
   depuis `apps/api`), et transcrire ses valeurs à la main dans `apps/api/tests/fixtures/grilles_2026/attendus.json` :
   les tests de lecture, de perte de ligne, d'unité et de date s'y appliquent d'office
3. Créer `nouveau_scraper.py` dans `apps/api/src/services/price_scrapers/` : `DEFAULT_URLS` et `parse_document()`
4. L'exporter dans `__init__.py` et l'ajouter à `SCRAPERS` et `PROVIDER_DEFAULTS` (`price_update_service.py`)
5. Ajouter sa page ici et dans `apps/docs/sidebars.ts`

```python
class NouveauScraper(BasePriceScraper):
    DEFAULT_URLS = ("https://www.exemple.fr/grille.pdf",)

    def __init__(self, scraper_urls: list[str] | None = None):
        super().__init__("Nouveau Fournisseur", scraper_urls)

    def parse_document(self, pages: list[list[str]]) -> list[OfferData]:
        valid_from = find_day(pages[0], "applicable au")
        require_headings(pages[0], "Abonnement Heures Pleines Heures Creuses$")  # Ordre des colonnes
        ...  # GrilleInattendueError au moindre doute, self._report_missing() pour une puissance absente
```
