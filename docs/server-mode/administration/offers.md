---
sidebar_position: 2
---

# Offres Tarifaires

## Vue d'ensemble

L'interface d'administration des offres permet de gérer les fournisseurs d'énergie et leurs offres tarifaires utilisées dans le simulateur.

**Accès** : `/admin/offers` (nécessite le rôle administrateur)

---

## Fournisseurs supportés

| Fournisseur | Offres lues | Source |
|-------------|-------------|--------|
| **EDF** | 118 | 6 PDF |
| **TotalEnergies** | 616 | 10 PDF |
| **Mint Énergie** | 51 | 3 PDF |
| **Alterna** | 54 | 3 PDF |
| **ALPIQ** | 63 | 1 PDF |

Les autres fournisseurs apparaissent sous « Fournisseurs sans synchronisation » : leurs tarifs sont tenus à jour par les
contributions. Leurs offres restent proposées comme les autres.

---

## Interface d'administration

### Liste des fournisseurs

La page `/admin/offers` affiche :

| Colonne | Description |
|---------|-------------|
| Logo | Logo du fournisseur (via Clearbit) |
| Nom | Nom du fournisseur |
| Offres actives | Nombre d'offres actives |
| Dernière MàJ | Date du dernier scraping |
| Actions | Preview / Edit |

### Actions disponibles

#### Preview (DRY RUN)

```
Fournisseur → Actions → Preview
```

Exécute le scraper en mode simulation :
- Récupère les nouvelles offres
- Compare avec les offres existantes
- Affiche les mises à jour, les nouvelles offres, les offres absentes du site, les offres non suivies et les conflits
- Signale une « Lecture partielle » et nomme les documents ou les puissances non lus. Leurs offres apparaissent
  dans « Non suivies »
- « Absentes du site » : la grille a été lue sans elles. « Non suivies » : leur grille ou leur puissance n'a pas été lue,
  elles ne peuvent pas être fermées ici
- **Ne modifie pas la base de données**

#### Appliquer les changements

```
Aperçu → Appliquer les changements
```

Applique exactement l'aperçu affiché :
- Met à jour les prix des offres existantes (l'ancienne grille est close la veille)
- Ajoute les nouvelles offres **cochées**
- Ferme les offres absentes du site **cochées**, les autres restent ouvertes

#### Edit URLs

```
Fournisseur → Actions → Edit
```

Modifier les adresses des grilles tarifaires. Une adresse interne, ou qui n'est pas en `http(s)`, est refusée et rien n'est
enregistré.

---

## Structure d'une offre

```json
{
  "id": "uuid",
  "provider": "EDF",
  "name": "Tarif Bleu Option Base",
  "pricing_type": "BASE",
  "prices": {
    "base": 0.2516,
    "hc": null,
    "hp": null,
    "bleu_hc": null,
    "bleu_hp": null,
    "blanc_hc": null,
    "blanc_hp": null,
    "rouge_hc": null,
    "rouge_hp": null
  },
  "subscription_price": 12.44,
  "is_active": true
}
```

### Types de tarification

| Type | Description | Champs prix |
|------|-------------|-------------|
| **BASE** | Tarif unique | `base` |
| **HCHP** | Heures Creuses / Pleines | `hc`, `hp` |
| **TEMPO** | 6 prix selon couleur/heure | `bleu_hc`, `bleu_hp`, `blanc_hc`, `blanc_hp`, `rouge_hc`, `rouge_hp` |

---

## Scrapers

### Fonctionnement

1. **Téléchargement** des documents publics du fournisseur
2. **Lecture** de la date et des prix, ligne par ligne
3. **Refus** de toute la lecture si une ligne de prix ou la date est inattendue
4. **Comparaison** avec les grilles ouvertes

Aucun prix n'est codé en dur. Règles de lecture : [documentation des scrapers](../offers/README.md).

### URLs configurables

`scraper_urls` est une liste d'adresses, vide tant que personne ne modifie celles du code :

```json
{
  "scraper_urls": ["https://example.com/grille-tarifaire.pdf"]
}
```

### Logs de scraping

Les résultats de scraping sont enregistrés :

```
Admin → Logs → Filtrer par "scraper"
```

Informations tracées :
- Date/heure d'exécution
- Fournisseur
- Offres ajoutées/modifiées/supprimées
- Erreurs éventuelles

---

## Ajouter un fournisseur

Voir [Ajouter un fournisseur](../offers/README.md#ajouter-un-fournisseur).

---

## Mise à jour automatique

Aucune : les offres ne sont jamais mises à jour par une tâche planifiée. Un administrateur prévisualise puis applique les changements, un fournisseur à la fois.

---

## API Endpoints

### Lister les offres

```bash
GET /api/energy-offers
GET /api/energy-offers?provider=edf
GET /api/energy-offers?pricing_type=TEMPO
```

### Lister les fournisseurs

```bash
GET /api/energy-providers
```

### Déclencher un refresh (admin)

```bash
GET /api/admin/offers/preview?provider=EDF    # DRY RUN, rend l'empreinte
POST /api/admin/offers/apply?provider=EDF   # corps : fingerprint, create, close
```
