---
name: admin_offers
id: offers
path: /admin/offers
description: Gestion des offres d'energie et scraping automatique
mode_client: false
mode_server: true
menu: Administration
subMenu: Offres
tab: Offres
---

# Offres d'énergie

Fichier : `apps/web/src/pages/Admin/Offers.tsx`

## Features

| Feature                   | Statut |
| ------------------------- | ------ |
| Gestion des fournisseurs  | FAIT   |
| Modal de previsualisation | FAIT   |
| Liste des offres          | FAIT   |
| Filtrage et recherche     | FAIT   |
| Modification d'offre      | FAIT   |
| Suppression d'offre       | FAIT   |
| Purge fournisseur         | FAIT   |

## Details implementation

### Gestion des fournisseurs (FAIT)

Section avec carte par fournisseur :

- **5 fournisseurs synchronisables** : EDF, TotalEnergies, Mint Energie, Alterna, ALPIQ
- Zone « Fournisseurs sans synchronisation » : les autres, tenus a jour par les contributions, sans bouton (MED-283)
- Logo via Clearbit Logo API
- Nombre d'offres actives
- Date du tarif
- URLs des scrapers editables, une adresse interne est refusee (`INVALID_URL`)
- Bouton "Previsualiser" (icone Eye)
- Bouton "Purger" (icone Trash2, rouge)

### Modal de previsualisation (FAIT)

5 onglets avec compteurs (MED-282, MED-290) :

- **Mises a jour** (fond bleu) : grilles ouvertes dont un prix change, avec diff des prix et date de debut. Seul onglet applique sans choix
- **Nouvelles offres** (fond vert) : offres lues sans grille ouverte de memes nom, type et puissance, une case **decochee** par offre
- **Absentes du site** : offres ouvertes dont la grille (nom et type) a ete lue sans elles, une case **decochee** par offre ; elles restent ouvertes sauf si cochees
- **Non suivies** : offres ouvertes dont la grille ou la puissance n'a pas ete lue, sans case, hors du total
- **Conflits** (fond ambre) : motif en francais, jamais appliques

Affichage :

- Nom, Type, Puissance, Prix, Date du tarif
- Diff : Ancien prix -> Nouveau prix (+X.X% ou -X.X%)
- Support tous types : BASE, HC/HP, TEMPO, SEASONAL, Week-end

Encart « Lecture partielle » (MED-283) : nomme les documents et les puissances que la lecture n'a pas pu lire (`unread`), et renvoie vers « Non suivies » pour leurs offres. Le reste s'applique.

Barre de progression :

- Demarrage (10%) -> API (60%) -> Cache (80%) -> Termine (100%)

Actions :

- Bouton "Annuler"
- Bouton "Appliquer les changements", desactive si le total vaut 0

Le total compte les mises a jour et les seules offres cochees. Les choix sont remis a zero a chaque apercu.

### Regles de synchronisation (MED-282)

Apercu et application partagent le meme plan (`apps/api/src/services/offer_sync_plan.py`), limite aux grilles **ouvertes** (`is_active`, sans `valid_to`) :

| Cas (meme nom, type et puissance)                    | Effet                                                                  |
| ---------------------------------------------------- | ---------------------------------------------------------------------- |
| Memes prix, quelle que soit la date lue              | Rien n'est ecrit                                                       |
| Prix differents, meme jour de Paris                  | Correction en place, id garde                                          |
| Prix differents, date lue posterieure                | Cloture la veille a 23:59:59 Paris, nouvelle grille a minuit           |
| Prix differents, date lue anterieure                 | Conflit `older_date`                                                   |
| Prix en base absent de la lecture, un autre change   | Conflit `missing_price`                                                |
| Plusieurs prix lus, ou plusieurs grilles ouvertes    | Conflit `duplicate_scraped` ou `duplicate_open`                        |
| Aucune grille ouverte de ce nom                      | Creee seulement si cochee                                              |
| Offre ouverte absente d'une grille lue               | Close a la fin du jour seulement si cochee                             |
| Offre ouverte dont la grille n'est pas lue           | Non suivie : jamais modifiee, fermeture refusee (`INVALID_CHOICE`)     |

- Aucun PDL n'est deplace : un PDL garde la grille qu'il a choisie, meme close
- EDF publie Tempo sous « Tarif Bleu » : le nom du catalogue « Tempo » est repris si la puissance y est ouverte sous ce nom, ou si aucune offre TEMPO ouverte ne s'appelle « Tarif Bleu »
- Aucun prix n'est code en dur dans un scraper (MED-283) : un document inattendu est refuse sans arreter les autres, une puissance non lue est nommee
- Une lecture impossible dit pourquoi (adresse introuvable, document illisible, grille refusee) ; le detail technique reste dans le journal du serveur

### Liste des offres (FAIT)

Tableau groupe par fournisseur :

- Sections pliables
- Tri alphabetique
- Checkbox de selection (+ selection SHIFT)
- Colonnes : Nom, Type, Puissance, Abonnement, Prix kWh, Date tarif
- Alerte si tarif > 6 mois
- Actions groupees : Activer, Desactiver, Supprimer

### Filtrage et recherche (FAIT)

- Recherche par nom d'offre
- Filtre fournisseur (dropdown)
- Filtre type (BASE, HC_HP, TEMPO, EJP, SEASONAL...)
- Filtre puissance (3-36 kVA)
- Toggle alertes tarifs anciens

### Modification d'offre (FAIT)

Modal avec formulaire :

- Informations generales : Nom
- Periode validite : Date application, fin validite (jours de Paris ; une date remise a la valeur affichee renvoie l'instant d'origine, MED-335)
- Puissance et abonnement
- Tarifs selon type :
  - BASE : Prix semaine + week-end
  - HC/HP : HC/HP semaine + week-end
  - TEMPO : 6 prix (Bleu/Blanc/Rouge HC/HP)
  - EJP : Normal + Pointe
  - SEASONAL : Hiver/Ete HC/HP + Jour pointe

## Permissions requises

- **Permission `offers`** : Lecture, previsualisation
- **Permission `offers.edit`** : Modification, URLs scrapers
- **Permission `offers.delete`** : Suppression, purge

## Technologies

- React avec TypeScript
- React Query (useQuery, useMutation)
- Lucide React pour icones
- React Hot Toast pour notifications
- Tailwind CSS + dark mode

## API utilisee

| Endpoint                | Methode | Description                    |
| ----------------------- | ------- | ------------------------------ |
| `/admin/offers/preview` | GET     | Previsualisation (DRY RUN)     |
| `/admin/offers/apply` | POST    | Application de l'apercu, un fournisseur a la fois |
| `/admin/offers/purge`   | DELETE  | Suppression offres fournisseur |
| `/energy/providers`     | GET     | Liste fournisseurs             |
| `/energy/providers/{id}` | PUT    | Nom, site, URLs des scrapers   |
| `/energy/offers`        | GET     | Liste offres                   |
| `/energy/offers/{id}`   | PUT     | Mise a jour offre              |
| `/energy/offers/{id}`   | DELETE  | Suppression offre              |

Corps de `POST /admin/offers/apply?provider=X` : `{ "fingerprint": "...", "create": ["cle"], "close": ["id"] }`, valeurs prises dans l'apercu. Refus sans aucune ecriture (`success: false`) :

| Code               | Cas                                                           |
| ------------------ | ------------------------------------------------------------- |
| `PREVIEW_REQUIRED` | Pas d'empreinte d'apercu, ou pas de fournisseur               |
| `PREVIEW_STALE`    | Catalogue ou prix lus changes depuis l'apercu                 |
| `READ_FAILED`      | Aucun tarif lu, le message en donne la cause                  |
| `INVALID_CHOICE`   | Cle ou identifiant absent de l'apercu                         |

## Notes

- Offres desactivees non proposees dans simulateur
- `PUT /energy/offers/{id}` (MED-160) : `price_updated_at` n'avance que si un prix change réellement (0.25 = 0.25000), jamais pour un nom, une description, `is_active`, `hc_schedules`, `offer_url` ou une date ; tous les champs de prix (week-end, hiver/ete, pointe compris) et `offer_url` (http ou https seulement) sont enregistres ; une date seule vaut minuit Paris (`valid_from`) ou 23:59:59 Paris (`valid_to`), un instant ISO est garde ; une date ou un prix illisible renvoie `INVALID_DATA`
- Source des prix (MED-300) : `PUT /energy/offers/{id}` accepte `source_url`, `source_read_on` (`AAAA-MM-JJ`, jamais future) et `source_sha256`, remplacés **en bloc** : un champ non fourni est vidé. Sans aucun des trois, ou avec la source déjà enregistrée renvoyée telle quelle, un prix change vide la source, le reste la garde. Empreinte sans date ou date sans adresse : `INVALID_DATA`, rien n'est écrit. Règles : [Source de chaque prix](../../../server-mode/offers/README.md#source-de-chaque-prix)
- Tarifs > 6 mois signales avec alerte
- Puissances : 3, 6, 9, 12, 15, 18, 24, 30, 36 kVA
- Offres TEMPO : 6 tarifs (3 couleurs x 2 periodes)
- Logos via Clearbit Logo API
