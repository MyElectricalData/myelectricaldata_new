---
sidebar_position: 1
---

# Comparateur de Tarifs

## Vue d'ensemble

Le comparateur de tarifs permet de récupérer automatiquement les grilles tarifaires des principaux fournisseurs d'électricité français et de les stocker en base de données.

## Fournisseurs Intégrés

Lus automatiquement, à la demande d'un administrateur :

- **EDF** - Tarif Bleu (réglementé), Zen Week-End, Zen Week-End Plus, Vert électrique, Zen Online et Zen Fixe - 118 offres
- **TotalEnergies** - dix offres, dont Essentielle, Verte Fixe et Standard Fixe - 616 offres
- **Mint Énergie** - Online, Classic et Smart & Green - 51 offres
- **Alterna** - Mon électricité française (fixe et indexée) et Mon électricité du coin - 54 offres
- **ALPIQ** - Électricité Sérénité - 63 offres

Enercoop, Priméo Énergie, Vattenfall, Ekwateur, Engie, Octopus et les autres fournisseurs sont tenus à jour par les
contributions.

Pour plus de détails, voir la [documentation des scrapers](../offers/README.md).

## Architecture

### Modèles de Données

```
EnergyProvider (Fournisseur)
  ├─ id: UUID
  ├─ name: Nom du fournisseur
  ├─ logo_url: URL du logo
  ├─ website: Site web
  └─ is_active: Actif/Inactif

EnergyOffer (Offre tarifaire)
  ├─ id: UUID
  ├─ provider_id: Référence au fournisseur
  ├─ name: Nom de l'offre
  ├─ offer_type: BASE, HC_HP, TEMPO, EJP
  ├─ description: Description
  ├─ subscription_price: Abonnement mensuel (€)
  ├─ base_price: Prix kWh BASE (€)
  ├─ hc_price: Prix kWh Heures Creuses (€)
  ├─ hp_price: Prix kWh Heures Pleines (€)
  ├─ tempo_*: Prix Tempo (6 tarifs)
  ├─ power_kva: Puissance (3, 6, 9, 12, 15, 18, 24, 30, 36)
  ├─ valid_from: Date de début de validité
  ├─ valid_to: Date de fin de validité
  ├─ price_updated_at: Dernière mise à jour
  ├─ source_url: Adresse du document où le prix a été lu (facultatif)
  ├─ source_read_on: Jour de cette lecture (facultatif)
  └─ source_sha256: Empreinte du fichier lu (facultatif)
```

Les trois champs de source vont ensemble et ne survivent pas à un prix qui change : voir
[Source de chaque prix](../offers/README.md#source-de-chaque-prix).

### Scrapers

Un scraper par fournisseur lu, dans `apps/api/src/services/price_scrapers/`. La classe de base `BasePriceScraper`
télécharge les documents, les lit et contrôle les prix ; chaque scraper n'écrit que l'analyse de ses grilles :

```python
class BasePriceScraper(ABC):
    DEFAULT_URLS: tuple[str, ...]
    unread: list[str]  # Documents et puissances non lus
    unread_powers: set[tuple[str, str, int]]  # Puissances illisibles d'une grille lue : (nom, type, kVA)

    def parse_document(self, pages: list[list[str]]) -> List[OfferData]
    async def scrape(self) -> List[OfferData]
```

Aucun prix n'est codé en dur : une grille qui n'a pas la forme attendue est refusée, et ce qui manque est nommé dans
l'aperçu.

## Utilisation

### 1. Initialisation des Fournisseurs

Rien à faire : les fournisseurs lus automatiquement sont créés à l'ouverture de l'écran `/admin/offers`.

### 2. Mise à Jour des Tarifs

#### Via l'API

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
- Une offre dont la grille n'a pas été lue est « non suivie » (`offers_untracked`) : elle ne peut pas être fermée.
- Ce qui n'a pas pu être lu est nommé dans `unread`, sans bloquer le reste.
- Un aperçu périmé est refusé (`PREVIEW_STALE`) : le relancer.

**Réponse :**

```json
{
  "success": true,
  "data": {
    "message": "Successfully updated EDF (from cache)",
    "result": {
      "success": true,
      "provider": "EDF",
      "offers_created": 25,
      "offers_updated": 0,
      "offers_closed": 25,
      "updated_at": "2026-12-24T10:00:00Z"
    },
    "used_cache": true
  }
}
```

#### Via l'Interface Admin

La page `/admin/offers` permet de :
- Prévisualiser les changements avant application (bouton "Prévisualiser")
- Appliquer l'aperçu, en cochant les offres à créer ou à fermer
- Modifier les URLs des scrapers si nécessaire
- Voir les dates des tarifs dans chaque tuile fournisseur

### 3. Consultation des Offres

**Lister toutes les offres actives :**

```bash
GET /api/admin/offers
```

**Filtrer par fournisseur :**

```bash
GET /api/admin/offers?provider=EDF
```

**Inclure les offres inactives :**

```bash
GET /api/admin/offers?active_only=false
```

### 4. Liste des Fournisseurs

```bash
GET /api/admin/providers
```

**Réponse :**

```json
{
  "success": true,
  "data": {
    "providers": [
      {
        "id": "uuid",
        "name": "EDF",
        "logo_url": "https://logo.clearbit.com/edf.fr",
        "website": "https://particulier.edf.fr",
        "is_active": true,
        "active_offers_count": 49,
        "created_at": "2025-11-22T09:00:00Z",
        "updated_at": "2025-11-22T10:00:00Z"
      },
      {
        "id": "uuid",
        "name": "Ekwateur",
        "logo_url": "https://logo.clearbit.com/ekwateur.fr",
        "website": "https://ekwateur.fr",
        "is_active": true,
        "active_offers_count": 18,
        "created_at": "2025-11-22T09:00:00Z",
        "updated_at": "2025-11-22T10:00:00Z"
      }
    ],
    "total": 8
  }
}
```

## Permissions

Les endpoints de gestion des offres nécessitent la permission `offers` :

- `admin.offers.view` - Voir les offres et fournisseurs
- `admin.offers.edit` - Rafraîchir les tarifs
- `admin.offers.delete` - Supprimer des offres

Par défaut, seuls les administrateurs ont accès à ces endpoints.

## Gestion de l'Historique

Le système conserve un historique des tarifs :

- **Nouvelle grille** → `valid_from` = minuit (heure de Paris) du jour lu chez le fournisseur, du jour courant si la lecture n'est pas datée
- **Grille remplacée** → `valid_to` = la veille à 23:59:59, elle reste `is_active`
- **Offre absente du site et cochée** → `valid_to` = fin du jour, elle reste `is_active`
- **Prix inchangés** → aucune écriture

Cela permet de :
- Comparer l'évolution des prix dans le temps
- Recalculer des simulations historiques
- Analyser les tendances tarifaires

## Tests

Les tests unitaires vérifient :

1. **Scraping** - Les scrapers retournent des données valides
2. **Validation** - Les tarifs respectent les règles métier
3. **Cohérence** - HC < HP, Blue < White < Red (Tempo), etc.

Exécuter les tests :

```bash
cd apps/api
uv run pytest tests/services/test_price_scrapers/ -v
```

## Maintenance

### Ajout d'un Nouveau Fournisseur

Voir [Ajouter un fournisseur](../offers/README.md#ajouter-un-fournisseur).

## Limitations

- **Mise en page des grilles** - Un document remanié est refusé tant que son lecteur n'est pas adapté, les autres restent lus
- **Tarifs dynamiques** - Certains fournisseurs ont des prix variables non capturés
- **Zones tarifaires** - Pas de distinction géographique (à implémenter si nécessaire)

## Évolutions Futures

- [x] Interface admin pour visualiser et comparer les offres ✅
- [x] Prévisualisation des changements avant application ✅
- [x] Modification des URLs de scraping via l'interface ✅
- [x] Affichage des dates de tarifs ✅
- [ ] Notifications lors de changements tarifaires
- [ ] API publique RTE pour tarifs réglementés
- [ ] Calcul automatique de recommandations personnalisées
- [ ] Export des grilles tarifaires (CSV, PDF)
- [ ] Graphiques d'évolution des prix dans le temps
- [ ] Alertes email lors de changements de tarifs
