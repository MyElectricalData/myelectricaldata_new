---
sidebar_position: 1
---

# Scrapers de Tarifs

## Vue d'ensemble

Le système de scraping automatique permet de maintenir à jour les tarifs des fournisseurs d'énergie en téléchargeant et analysant leurs grilles tarifaires officielles.

## Architecture

### Modèle de données

**Table `energy_providers`**
- `id`: UUID
- `name`: Nom du fournisseur
- `logo_url`: URL du logo (via Clearbit Logo API)
- `website`: Site web du fournisseur
- `scraper_urls`: JSON Array - URLs des grilles tarifaires (éditable), NULL = adresses par défaut du code
- `is_active`: Booléen
- `created_at`, `updated_at`: Timestamps

### Scrapers disponibles

| Fournisseur | Documents | Offres lues |
|-------------|-----------|-------------|
| **EDF** | Tarif Bleu, Zen Week-End, Zen Week-End Plus, Vert électrique, Zen Online, Zen Fixe | 118 |
| **TotalEnergies** | Essentielle, Online, Verte Fixe, Standard Fixe, Fixe 2 et 3 ans, Heures Eco, Spéciale, Access, Charge'Heures | 616 |
| **Mint Énergie** | Online, Classic et Smart & Green | 51 |
| **Alterna** | Mon électricité française (fixe, indexée), Mon électricité du coin | 54 |
| **ALPIQ** | Électricité Sérénité | 63 |

Les autres fournisseurs (Enercoop, Priméo Énergie, Vattenfall, Ekwateur, Engie, Octopus) n'ont pas de scraper : leurs
offres sont tenues à jour par les contributions. Raisons, sources et règles de lecture :
[documentation des scrapers](../offers/README.md).

## Service de Mise à Jour (`price_update_service.py`)

### Méthodes principales

**`preview_provider_update(provider_name)`** (DRY RUN)
- Lit les tarifs aux URLs de la base (`provider.scraper_urls`) SANS les sauvegarder
- Compare aux seules grilles ouvertes du fournisseur (`offer_sync_plan.build_plan`)
- Retourne `fingerprint`, `offers_to_create`, `offers_to_update`, `offers_to_deactivate` (absentes du site), `offers_untracked` (non suivies) et `conflicts`

**`update_provider(provider_name, fingerprint, create, close)`**
- Recalcule le même plan et refuse s'il ne correspond plus à l'empreinte de l'aperçu
- Applique les mises à jour annoncées, crée et ferme les seules offres choisies
- Une transaction par fournisseur : tout ou rien
- Écrit la source de chaque grille créée, corrigée ou remplacée : adresse demandée, jour de lecture et empreinte SHA-256,
  pris au téléchargement et gardés avec la lecture de l'aperçu. Des prix inchangés n'écrivent rien
  ([Source de chaque prix](../offers/README.md#source-de-chaque-prix))

### Gestion des URLs dynamiques

Le champ `scraper_urls` (JSON Array) remplace les adresses par défaut du code. Il reste NULL tant que personne ne les
modifie : un changement d'adresse dans le code suffit alors.

**Avantages**:
- Modifiables via l'interface admin sans redéploiement
- Contrôlées à l'enregistrement et à chaque lecture : une adresse interne est refusée (`INVALID_URL`)

**Exemple de modification** (via interface admin):
```json
{
  "scraper_urls": [
    "https://nouveau-domaine.fr/grille-tarifaire.pdf",
    "https://nouveau-domaine.fr/offre-secondaire.pdf"
  ]
}
```

## Lecture incomplète ou refusée

Aucun prix n'est codé en dur (MED-283).

| Cas | Effet |
|-----|-------|
| Un document indisponible, les autres lus | aperçu « Lecture partielle », le document est nommé |
| Une puissance absente ou illisible | aperçu « Lecture partielle », la puissance est nommée |
| Date absente, ligne de prix inattendue, prix incohérents, document inconnu | aperçu « Lecture partielle », le document est refusé, nommé avec sa cause, et les autres sont lus |
| Aucun document exploitable | lecture refusée, cause affichée |

Une offre ouverte n'est « absente du site » que si sa grille (nom et type) a été lue sans elle. Si sa grille ou sa
puissance n'a pas été lue, elle est « non suivie » : montrée à part, jamais fermable, même par une requête directe
(`INVALID_CHOICE`).

## API Endpoints

### Publics
- `GET /energy/providers` - Liste des fournisseurs avec logos et URLs
- `GET /energy/offers` - Liste des offres actives avec `is_active`, et [conventions des prix](../offers/README.md#conventions-de-lapi-des-offres) (TTC, EUR, fuseau, horaires Tempo), servie [compressée depuis un cache](../offers/README.md#compression-et-cache)
- `PUT /energy/providers/{id}` - Modification des `scraper_urls`

### Admin
- `GET /admin/offers/preview?provider={name}` - Prévisualisation des changements
- `POST /admin/offers/apply?provider={name}` - Application de l'aperçu (corps `fingerprint`, `create`, `close`)

## Interface Admin

### Affichage des fournisseurs

Chaque carte affiche:
- Logo (64×64px, via Clearbit)
- Nom du fournisseur
- Nombre d'offres actives
- Date de dernière mise à jour
- **URLs des scrapers** avec labels descriptifs
- Boutons: Modifier URLs, Prévisualiser

### Modal de modification des URLs

Permet d'éditer les URLs des scrapers:
- Affichage de chaque URL avec son label
- Validation avant sauvegarde
- Notification de succès/erreur

### Modal de prévisualisation

5 onglets avec compteurs:
1. **Mises à jour** - avec diff des prix et date de début
2. **Nouvelles offres** - cases décochées
3. **Absentes du site** - cases décochées, elles restent ouvertes sinon
4. **Non suivies** - grille ou puissance non lue, sans case, jamais modifiées
5. **Conflits** - jamais appliqués

Boutons:
- Annuler
- Appliquer les changements

## Bonnes pratiques

### Ajout d'un nouveau fournisseur

Voir [Ajouter un fournisseur](../offers/README.md#ajouter-un-fournisseur). Le fournisseur est créé en base à l'ouverture de
l'écran des offres.

### Maintenance des URLs

Lorsqu'un fournisseur change l'URL de sa grille tarifaire:

1. Utiliser le bouton "Modifier les URLs" dans l'interface admin
2. Mettre à jour l'URL
3. Tester avec "Prévisualiser"
4. Appliquer avec "Appliquer les changements"

Si l'adresse par défaut du code est périmée, la corriger aussi dans `DEFAULT_URLS`.

## Tests et Validation

### Test d'un scraper

```bash
# Via l'API
curl http://localhost:8081/admin/offers/preview?provider=EDF

# Via Python
cd apps/api
uv run python -c "
from src.services.price_scrapers.edf_scraper import EDFPriceScraper
import asyncio

async def test():
    scraper = EDFPriceScraper()
    offers = await scraper.scrape()
    print(f'Found {len(offers)} offers')
    for o in offers[:3]:
        print(f'  - {o.name}: {o.subscription_price}€ + {o.base_price}€/kWh')

asyncio.run(test())
"
```

### Validation des données

`validate_data()`, commun à tous les scrapers, vérifie:
- Prix > 0
- Puissances valides (3, 6, 9, 12, 15, 18, 24, 30, 36 kVA ; toutes de 3 à 36 chez TotalEnergies et ALPIQ)
- Prix en heures creuses jamais supérieur au prix en heures pleines
- Champs requis présents
