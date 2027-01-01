---
name: offers
id: offers
path: /contribute/offers
description: Onglet offers des contribution
mode_client: false
mode_server: true
menu: Contribuer
tab: Toutes les offres
---

# Toutes les offres

Fichier : `apps/web/src/pages/Contribute/components/tabs/AllOffers.tsx`

## Features

| Feature                        | Statut |
| ------------------------------ | ------ |
| Mode lecture/edition           | FAIT   |
| Filtre par fournisseur         | FAIT   |
| Filtre par type d'offre        | FAIT   |
| Regroupement par nom d'offre   | FAIT   |
| Edition du nom d'offre         | FAIT   |
| Edition inline des offres      | FAIT   |
| Suppression de puissance       | FAIT   |
| Ajout de puissance             | FAIT   |
| Creation nouveau groupe        | FAIT   |
| Recapitulatif avant soumission | FAIT   |
| Soumission des modifications   | FAIT   |
| Creation nouveau fournisseur   | FAIT   |
| Suppression de fournisseur     | FAIT   |
| Ajout nouvelle offre           | FAIT   |
| Gestion date par offre         | FAIT   |
| Toggle historique des tarifs   | FAIT   |
| Duplication des tarifs         | FAIT   |
| Warning perte de modifications | FAIT   |
| Mode IA (import JSON)          | FAIT   |

## Details implementation

### Mode lecture/edition (FAIT)

- **Mode lecture** (par defaut) : Affichage simple des offres en lecture seule
- **Mode edition** : Permet de modifier les tarifs, supprimer et ajouter des puissances
- Bouton "Proposer des modifications" en haut a droite pour passer en mode edition
- Bouton "Mode lecture" pour revenir au mode lecture (reset toutes les modifications)
- Encadre d'information en mode edition rappelant :
  - Selectionner un fournisseur et un type d'offre
  - Chaque soumission concerne un seul fournisseur/type a la fois

**UI :**

- Bouton mode lecture : `bg-gray-100 dark:bg-gray-700`
- Bouton mode edition : `bg-primary-600 text-white`
- Encadre info : `bg-blue-50 dark:bg-blue-900/20 border-blue-200`

### Filtre par fournisseur (FAIT)

- Boutons pour selectionner un fournisseur
- EDF affiche en premier par defaut
- Compteur d'offres par fournisseur

### Filtre par type d'offre (FAIT)

- Boutons dynamiques selon le fournisseur selectionne
- Types supportes : BASE, HC_HP, TEMPO, EJP, ZEN_FLEX, ZEN_WEEK_END, SEASONAL
- Reset automatique quand on change de fournisseur
- En mode edition, cliquer un type sans offre ouvre un groupe a remplir. Un groupe laisse vide (sans nom, puissance ni prix) ne compte pas comme une modification (MED-337)

### Regroupement par nom d'offre (FAIT)

Les offres sont regroupees par nom "clean" (sans la puissance et le type d'offre).

**Exemple :**
Pour Alpiq avec des offres "Stable 6 kVA", "Stable 9 kVA", "Stable 12 kVA", toutes ces offres sont regroupees sous un seul en-tete "Stable".

**Fonctionnement :**

- Extraction du nom "clean" via `getCleanOfferName()` qui retire :
  - La puissance (ex: "6 kVA", "9kVA")
  - Le type d'offre (ex: "BASE", "HC_HP", "TEMPO")
  - Les tirets et espaces superflus
- Tri des groupes par ordre alphabetique
- Tri des offres dans chaque groupe par puissance croissante
- Affichage d'un en-tete par groupe avec le nombre de puissances

**UI :**

- En-tete de groupe : bordure basse `border-b border-gray-200`
- Nombre de puissances : `text-xs text-gray-500`

### Edition du nom d'offre (FAIT)

En mode edition, l'en-tete de chaque groupe d'offres devient editable.

**Fonctionnement :**

- En mode lecture : affichage simple du nom du groupe
- En mode edition : champ input text remplace le titre
- Highlight ambre quand le nom est modifie
- Badge "Nom modifie" affiche a cote du champ

**State :**

```typescript
const [editedOfferNames, setEditedOfferNames] = useState<
  Record<string, string>
>({});
```

**UI :**

- Input en mode edition : `border-2 rounded-lg` avec focus ring
- Bordure ambre si modifie : `border-amber-400 dark:border-amber-600`
- Badge : `text-xs text-amber-600 bg-amber-100`

**Note :** Cette fonctionnalite permet de proposer un renommage du nom commercial de l'offre (ex: "Stable" → "Fixe Vert").

### Creation nouveau groupe (FAIT)

Permet de proposer la creation d'un nouveau groupe d'offres (nouveau nom commercial) pour un fournisseur/type d'offre existant.

**Exemple :**
Pour Alpiq qui a deja "Stable", on peut proposer un nouveau groupe "Vert Fixe" avec ses propres puissances et tarifs.

**Fonctionnement :**

- Bouton "Creer un nouveau groupe d'offres" en bas de la liste (fond bleu)
- Clic cree un nouveau groupe avec un champ nom et une puissance vide
- Possibilite d'ajouter plusieurs puissances a chaque groupe
- Possibilite de creer plusieurs groupes en une seule soumission
- Bouton X pour supprimer un groupe entier

**Formulaire par groupe :**

1. Champ texte pour le nom du groupe (ex: "Vert Fixe", "Eco Plus")
2. Liste des puissances avec tarifs selon le type d'offre
3. Bouton pour ajouter une puissance au groupe
4. Bouton X pour supprimer le groupe

**State :**

```typescript
const [newGroups, setNewGroups] = useState<
  Array<{
    name: string;
    powers: Array<{
      power: number;
      fields: Record<string, string>;
    }>;
  }>
>([]);
```

**UI :**

- Conteneur groupe : `bg-green-50 border-2 border-dashed border-green-400`
- En-tete : bordure basse `border-green-300`
- Badge : `text-xs text-green-600 bg-green-100` "Nouveau groupe"
- Bouton creer : `bg-blue-50 border-dashed border-blue-300` avec icones `Package` + `Plus`

**Soumission :**

- Type de contribution : `NEW_OFFER`
- Une contribution par puissance dans le groupe
- `existing_provider_id` : ID du fournisseur selectionne
- `offer_name` : `{nom_groupe} - {puissance} kVA` (format d'envoi, inchangé) ; le serveur ne garde que le nom commercial (`clean_offer_name`, MED-22), la puissance étant dans `power_kva`
- Description : "Creation d'un nouveau groupe d'offres..."

**Recap :**

Dans le recapitulatif, les nouveaux groupes sont affiches dans une section bleue avec :

- Le nom du groupe
- La liste des puissances avec leurs tarifs

### Edition inline des offres (FAIT)

- Champs input type="number" avec step="0.0001"
- Highlight jaune/ambre quand une valeur est modifiee
- Badge "Modifie" sur l'offre
- Champs selon le type d'offre :
  - BASE : Abonnement, Prix Base
  - HC_HP : Abonnement, HC, HP
  - TEMPO : Abonnement, Bleu HC/HP, Blanc HC/HP, Rouge HC/HP
  - EJP : Abonnement, Normal, Pointe
  - ZEN_FLEX : Abonnement, Eco HC/HP, Sobriete HC/HP (Eco dans `*_summer`, Sobriete dans `*_winter`)
  - ZEN_WEEK_END : Abonnement, HC, HP, Week-end HC/HP
  - SEASONAL : Abonnement, Hiver HC/HP, Ete HC/HP

### Suppression de puissance (FAIT)

Permet de proposer la suppression d'une puissance existante pour un fournisseur/type d'offre.

- Icone corbeille rouge sur chaque ligne d'offre
- Clic sur la corbeille marque la puissance pour suppression
- Ligne devient rouge avec opacite reduite et texte barre
- Badge "A supprimer" affiche sur la ligne
- Icone annulation (Undo) pour annuler la suppression
- Reset automatique quand on change de fournisseur ou type d'offre

**UI :**

- Bouton corbeille : `text-red-500 dark:text-red-400`
- Ligne marquee : `border-red-400 bg-red-50 opacity-60`
- Badge : `text-red-600 bg-red-100`

**Soumission :**

- Type de contribution : `UPDATE_OFFER`
- Nom de l'offre prefixe avec `[SUPPRESSION]`
- Description : "Demande de suppression de la puissance X kVA pour Fournisseur (Type)"

**Backend (approbation) :**

Quand l'admin approuve une contribution de suppression :

1. Le backend detecte le prefixe `[SUPPRESSION]` dans `offer_name`
2. Recherche l'offre par `provider_id`, `offer_type` et `power_kva`
3. Supprime l'offre de la base de donnees

### Ajout de puissance (FAIT)

Permet de proposer l'ajout de plusieurs nouvelles puissances pour un fournisseur/type d'offre existant.

**Fonctionnement :**

- Bouton "Ajouter une puissance" en bas de la liste des offres
- Chaque clic ajoute une nouvelle ligne verte au-dessus du bouton
- Possibilite d'ajouter plusieurs puissances en une seule soumission
- Chaque ligne contient :
  - Champ de saisie pour la puissance (kVA) - input number
  - Champs de tarification selon le type d'offre
  - Bouton X pour supprimer cette ligne
- Badge "Nouveau" sur chaque ligne ajoutee
- Reset automatique quand on change de fournisseur ou type d'offre

**Champs de tarification selon le type d'offre :**

- BASE : Abonnement (€/mois), Base (€/kWh)
- HC_HP : Abonnement (€/mois), HC (€/kWh), HP (€/kWh)
- TEMPO : Abonnement uniquement (tarifs specifiques apres validation)
- Autres types : Abonnement uniquement (tarifs specifiques apres validation)

**UI :**

- Conteneur : `bg-green-50 dark:bg-green-900/20`
- Bordure : `border-dashed border-green-300` (vide) ou `border-green-400` (avec donnees)
- Icone + : `text-green-600 dark:text-green-400`
- Champs : bordure verte `border-green-300 dark:border-green-600`

**Soumission :**

- Type de contribution : `NEW_OFFER`
- `existing_provider_id` : ID du fournisseur selectionne
- `power_kva` : puissance saisie
- `pricing_data` : tarifs saisis (subscription_price, base_price, hc_price, hp_price)
- Description : "Ajout de la puissance X kVA pour Fournisseur (Type)"

### Recapitulatif avant soumission (FAIT)

- Section recapitulative affichee quand des modifications existent
- Affiche les modifications de tarifs avec ancienne/nouvelle valeur
- Affiche les modifications de puissances dans une section dediee :
  - Suppressions en rouge avec icone corbeille
  - Ajouts en vert avec icone + et details des tarifs saisis (supporte plusieurs ajouts)
- Affiche les nouveaux groupes d'offres dans une section bleue
- Champ lien vers la fiche tarifaire officielle :
  - Obligatoire pour les utilisateurs standards
  - Optionnel pour les admins/moderateurs
- Boutons "Annuler les modifications" et "Envoyer les contributions"
- La case « Tout deselectionner » couvre toutes les lignes a cocher : modifications, nouvelles puissances et nouveaux groupes. Un doublon de la base, decoche d'office a l'ouverture, n'est pas recoche par « Tout selectionner » (MED-337)
- Tout decocher n'envoie rien : un message previent et les modifications sont gardees. Le recapitulatif se ferme comme a chaque envoi ; a sa reouverture, les lignes sont de nouveau cochees, sauf les doublons de la base (MED-337)

**Recap ajout de puissance :**

Le recapitulatif affiche les informations completes :

- Puissance en kVA
- Abonnement en €/mois (si renseigne)
- Tarif Base en €/kWh (si renseigne)
- Tarif HC en €/kWh (si renseigne, couleur bleue)
- Tarif HP en €/kWh (si renseigne, couleur rouge)

### Soumission des modifications (FAIT)

- Types de contribution :
  - `UPDATE_OFFER` : modification de tarifs existants ou demande de suppression
  - `NEW_OFFER` : ajout d'une nouvelle puissance (une contribution par puissance ajoutee)
- Toast de succes/erreur apres soumission
- Invalidation du cache `my-contributions`
- Reset des modifications apres succes (editedOffers, priceSheetUrl, powersToRemove, newPowersData, newGroups)

## State management

```typescript
// Mode lecture (false) ou edition (true)
const [isEditMode, setIsEditMode] = useState(false);

// Editions de tarifs existants
const [editedOffers, setEditedOffers] = useState<
  Record<string, Record<string, string>>
>({});

// Puissances a supprimer
const [powersToRemove, setPowersToRemove] = useState<number[]>([]);

// Nouvelles puissances a ajouter avec leurs tarifs (supporte plusieurs ajouts)
const [newPowersData, setNewPowersData] = useState<
  Array<{
    power: number;
    fields: Record<string, string>;
  }>
>([]);

// URL de la fiche tarifaire (obligatoire sauf admin/moderateur)
const [priceSheetUrl, setPriceSheetUrl] = useState("");

// Creation nouveau fournisseur (formulaire inline)
const [isAddingProvider, setIsAddingProvider] = useState(false);
const [newProviderName, setNewProviderName] = useState("");
const [newProviderWebsite, setNewProviderWebsite] = useState("");

// Fournisseurs a supprimer
const [providersToRemove, setProvidersToRemove] = useState<string[]>([]);

// Ajout nouvelle offre a un fournisseur existant
const [isAddingOffer, setIsAddingOffer] = useState(false);
const [newOfferType, setNewOfferType] = useState("");

// Edition des noms d'offres (cle = nom original clean, valeur = nouveau nom)
const [editedOfferNames, setEditedOfferNames] = useState<
  Record<string, string>
>({});
```

### Computed values (useMemo)

```typescript
// Regroupement des offres par nom "clean"
const groupedOffers = useMemo(() => {
  const groups: Record<string, typeof providerOffers> = {};
  for (const offer of providerOffers) {
    const cleanName = getCleanOfferName(offer.name);
    if (!groups[cleanName]) groups[cleanName] = [];
    groups[cleanName].push(offer);
  }
  // Tri par puissance dans chaque groupe
  for (const groupName of Object.keys(groups)) {
    groups[groupName].sort((a, b) => powerA - powerB);
  }
  return groups;
}, [providerOffers]);

// Liste des noms de groupes tries alphabetiquement
const groupNames = useMemo(() => {
  return Object.keys(groupedOffers).sort((a, b) => a.localeCompare(b));
}, [groupedOffers]);
```

## API utilisee

- `energyApi.getProviders()` : liste des fournisseurs
- `energyApi.getOffers()` : liste des offres
- `energyApi.submitContribution()` : soumission d'une contribution

### Creation d'un nouveau fournisseur (FAIT)

Permet d'ajouter un nouveau fournisseur d'energie directement depuis l'onglet "Toutes les offres" (issue #162).

**Fonctionnement :**

- Bouton `+` pleine largeur en bas de la liste des fournisseurs (visible uniquement en mode edition)
- Style bordure pointillee pour indiquer une action d'ajout
- Clic transforme le bouton en formulaire inline (pas de modal)
- Le fournisseur est cree SANS offre : ses offres s'ajoutent ensuite par les contributions habituelles

**Deux parcours selon le droit :**

| Utilisateur | Champs | Action |
| --- | --- | --- |
| Moderateur / admin (`isPrivilegedUser`) | Nom (obligatoire), site web | Creation directe : `POST /energy/providers` (droit `offers.edit`) |
| Contributeur | Nom (obligatoire), site web, lien vers la grille tarifaire (obligatoire) | Contribution `NEW_PROVIDER` « fournisseur seul », validee par un moderateur |

- Un 403 sur la creation directe (le front peut diverger du droit `offers.edit` du backend, cf. MED-36) affiche un message explicite et bascule le formulaire en mode proposition
- Avant l'issue #162, le contributeur appelait `POST /energy/providers`, reserve a `offers.edit` : message generique « Erreur lors de la creation du fournisseur »
- Ouvrir ou annuler le formulaire garde le fournisseur, le type et la saisie en cours (MED-335). Apres une creation directe, le nouveau fournisseur n'est selectionne que s'il ne reste aucune modification a soumettre

**Contribution « fournisseur seul » :**

- `contribution_type` : `NEW_PROVIDER`, avec `provider_name` et `provider_website`
- Marqueur : `offer_name` = `[NOUVEAU FOURNISSEUR] <nom>` (constante `PROVIDER_ONLY_MARKER`, front `contribute.utils.ts` et backend `energy_offers.py`), `offer_type` = `BASE`, aucune puissance ni tarif ; `valid_from` = date du jour (exige par le type, sans objet)
- Le marqueur reste lisible dans Admin Contributions (libelle « Nouveau fournisseur seul », sans type ni bloc tarifs), Mes contributions, les emails et Slack
- Soumission (`/contribute` et `/contribute/batch`) : `PROVIDER_EXISTS` si le nom existe deja (insensible a la casse), `MISSING_FIELD` sans lien de grille
- Approbation unitaire (`apply_contribution_changes`) ET en lot (`bulk-approve`) passent par `resolve_new_provider` : le fournisseur est cree, ou reutilise s'il porte deja ce nom (contrainte `unique` sur `name`), et AUCUNE offre n'est creee
- Invalide les caches `my-contributions` et `energy-providers`, toast « il apparaitra apres validation par un moderateur »

### Suppression de fournisseur (FAIT)

Permet de proposer la suppression d'un fournisseur existant.

**Fonctionnement :**

- En mode edition, survol d'un bouton fournisseur affiche une icone corbeille
- Clic sur la corbeille marque le fournisseur pour suppression
- Le bouton devient rouge avec texte barre
- Badge "A supprimer" affiche sur le bouton
- Clic sur l'icone Undo annule la suppression

**UI :**

- Icone corbeille : `text-red-400` au survol
- Bouton marque : `bg-red-100 dark:bg-red-900/30 border-red-400`
- Texte : `line-through text-red-600`
- Badge : `bg-red-100 text-red-600`

**Soumission :**

- Type de contribution : `UPDATE_OFFER`
- Nom de l'offre prefixe avec `[SUPPRESSION_FOURNISSEUR]`
- Description : "Demande de suppression du fournisseur NomFournisseur"

**Backend (approbation) :**

Quand l'admin approuve une contribution de suppression de fournisseur :

1. Le backend detecte le prefixe `[SUPPRESSION_FOURNISSEUR]` dans `offer_name`
2. Recherche le fournisseur par son nom
3. Supprime le fournisseur et toutes ses offres de la base de donnees

### Ajout nouvelle offre (FAIT)

Permet de proposer l'ajout d'un nouveau type d'offre pour un fournisseur existant.

**Fonctionnement :**

- Bouton "Proposer une nouvelle offre" en bas des types d'offres (visible uniquement en mode edition)
- Visible uniquement si le fournisseur n'a pas deja tous les types d'offres
- Clic affiche un formulaire inline avec selection du type d'offre

**Formulaire inline :**

1. Dropdown pour selectionner le type d'offre parmi les types non utilises
2. Section d'ajout de puissances (meme interface que pour les autres modes)
3. Bouton X pour annuler

**Types d'offres predefinis :**

- BASE, HC_HP, TEMPO, EJP, ZEN_FLEX, ZEN_WEEK_END, ZEN_WEEK_END_HP_HC, SEASONAL, BASE_WEEKEND, HC_NUIT_WEEKEND, HC_WEEKEND

**UI :**

- Bouton : `border-dashed border-primary-300` avec icones `Package` + `Plus`
- Formulaire : fond vert clair `bg-green-50 dark:bg-green-900/20`
- Dropdown : bordure verte `border-green-300`

**Soumission :**

- Type de contribution : `NEW_OFFER`
- `existing_provider_id` : ID du fournisseur selectionne
- Inclut le type d'offre et les variantes de puissance
- Invalide les caches `my-contributions`, `energy-providers` et `energy-offers`
- Toast de succes/erreur
- Reset du formulaire apres succes

## Gestion de date par offre (FAIT)

Chaque groupe d'offres (meme nom commercial) possede une date de validite qui permet de gerer l'historique des tarifs.

### Regles metier

> **Jours de Paris (MED-335).** L'API rend les bornes en instants UTC. Le site les lit, les compare et les ecrit en jours de Paris par `apps/web/src/utils/offerDates.ts` (`parisDay`, `formatParisDay`, `parisToday`), jamais en coupant la chaine ni dans le fuseau du navigateur. Une date remise a la valeur affichee n'est pas une modification.

| Regle            | Description                                                                  |
| ---------------- | ---------------------------------------------------------------------------- |
| Identite d'offre | `provider_id` + `offer_type` + nom + puissance (une grille = un nom commercial, toutes ses puissances) |
| Desactivation    | Automatique a l'approbation d'une nouvelle contribution, a la veille de sa `valid_from` |
| Historique       | Les anciennes offres sont desactivees (`valid_to` defini), jamais supprimees |
| Niveau de date   | Par groupe d'offres (nom commercial), pas par puissance                      |

### Fonctionnement

1. **Formulaire de contribution** : Champ "Date de mise en service" (DatePicker) avec date du jour par defaut
2. **Approbation** : Quand une contribution `NEW_OFFER` est approuvee, l'offre ouverte (sans `valid_to`) de **meme fournisseur, meme type, meme nom et meme puissance**, dont la `valid_from` tombe un **jour de Paris strictement anterieur**, est desactivee avec `valid_to` = **veille** de la `valid_from` de la nouvelle, veille calculee en jour de Paris (minuit Paris et minuit UTC d'un meme jour designent le meme jour : une grille du meme jour n'est jamais un predecesseur, MED-160). Une offre ouverte sans `valid_from` (legacy) est desactivee de la meme facon. La veille est stockee a **23:59:59 heure de Paris** : l'ancienne offre reste en vigueur toute la journee pour le simulateur et l'export Home Assistant, qui comparent `valid_to` a l'instant present. Toute `valid_to` saisie en date seule (`YYYY-MM-DD`) dans une contribution vaut de meme jusqu'a la fin de ce jour. Les autres puissances et les autres offres du fournisseur ne sont pas touchees. Une contribution portant deja un `valid_to` (ajout d'une periode historique) ne ferme rien. L'approbation unitaire et l'approbation en lot (dont « Appliquer directement ») donnent le meme resultat : une offre par variante de puissance, `pricing_data` vide toleré, meme cloture, meme traitement des doublons (MED-160).
   - **Grille du meme jour de Paris** (meme fournisseur, type, nom, puissance) : aux prix identiques, la contribution est approuvee **sans creer d'offre** (URL completee si l'offre n'en a pas) ; aux prix differents, la grille existante est **mise a jour en place** (prix, URL, `price_updated_at`, id et PDL rattaches gardes) et rien n'est clos. Une grille historique (`valid_to`) ne se compare qu'aux grilles closes qui finissent le meme jour de Paris : une autre fin est une autre periode.
   - **Date seule** (`YYYY-MM-DD`) d'une contribution (creation, lot, edition) : `valid_from` = minuit Paris, `valid_to` = 23:59:59 Paris. Un instant ISO complet est garde tel quel.
   - `[RENOMMAGE]` ne change que le nom (ni prix ni dates). `offer_url` n'est reportee sur l'offre que si c'est une URL http(s).
   - **Source des prix** (MED-300, API seulement : le formulaire et l'import JSON du site ne les envoient pas) : trois champs facultatifs par contribution, `source_read_on` (jour de lecture de la fiche, `AAAA-MM-JJ`), `source_sha256` (empreinte du fichier lu, avec sa date) et `offer_url` (page de l'offre, si elle n'est pas la fiche). Un champ invalide, une date future ou une date sans fiche http(s) refuse la contribution. Modifier une contribution sans les renvoyer les efface. La date et l'empreinte sont montrées au relecteur comme déclarées par le contributeur. Effet sur l'offre : [Source de chaque prix](../../../server-mode/offers/README.md#source-de-chaque-prix).
3. **Import IA d'une nouvelle grille** (MED-53, issue #145) : quand le JSON importe une `valid_from` posterieure a la grille ouverte du meme nom, la grille importee remplace l'ancienne **en entier** : toutes les puissances de l'ancienne grille, meme absentes de l'import, sont cloturees a la veille (`UPDATE_OFFER` avec `pricing_data.valid_to`), y compris une grille ouverte sans `valid_from` dans la meme contribution que les `NEW_OFFER`. Le recapitulatif affiche « grille du X cloturee au Y, remplacee par la grille du Z » et ne signale plus de doublon. A date egale, l'import met a jour la grille existante, et clot quand meme les grilles ouvertes plus anciennes du meme nom. Une grille ouverte du meme nom qui debute **apres** la grille importee ne se clot pas : l'import reste bloque en doublon, avec un message qui cite sa date (la corriger d'abord si elle est en vigueur depuis la date importee, ou importer la grille plus ancienne comme historique avec `valid_until`). Les dates se comparent en jours de Paris (MED-335) : la base rend « 2026-07-31T22:00:00Z » pour une grille du 1er aout. Un nouveau groupe se compare a la base avec son nom (meme offre, meme type, meme puissance, periode qui chevauche) : deux offres differentes du meme type ne sont pas des doublons.
   - **Cloture liee a la nouvelle grille** (MED-337) : la cloture posee par l'import n'est retenue que si au moins une nouvelle puissance de la grille qui la remplace l'est, sinon l'offre n'aurait plus de grille en vigueur. Dans le recapitulatif, decocher une ligne close decoche toute la nouvelle grille, et inversement ; decocher une partie seulement des nouvelles puissances garde la cloture. Supprimer la derniere nouvelle puissance, ou changer de fournisseur, retire la cloture. Restent independantes : une date de fin saisie a la main, et une cloture dont la nouvelle grille est deja en base. Une ligne close qui porte aussi un prix corrige a la main suit la meme case. Si le fichier porte deux grilles ouvertes de la meme offre a des dates differentes, la plus ancienne fixe la cloture et elle seule y est liee. Meme regle a l'ecran et a l'envoi : `effectiveExclusions` (`utils/gridReplacement.ts`).
4. **Affichage** : Badge avec la date de validite dans l'en-tete du groupe d'offres (a cote du compteur de puissances)
5. **Toggle historique** : Checkbox pour afficher les tarifs expires dans la liste

### UI

**Badge date** : Affiche a droite de l'en-tete du groupe, style prominent

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Tarif Bleu        9 puissance(s)                 [ Depuis le 01/01/2026 ]│
├──────────────────────────────────────────────────────────────────────────┤
│ 3 kVA    Abo. [11,73] €/mois    Base [0,1952] €/kWh                     │
│ 6 kVA    Abo. [15,47] €/mois    Base [0,1952] €/kWh                     │
│ ...                                                                      │
└──────────────────────────────────────────────────────────────────────────┘
```

**Style actif** (offre en vigueur) : fond bleu/primary

```tsx
<span className="text-sm font-medium px-3 py-1 rounded-lg text-primary-700 bg-primary-100 border border-primary-300">
  Depuis le {date}
</span>
```

**Style expire** (offre avec `valid_to`) : fond ambre

```tsx
<span className="text-sm font-medium px-3 py-1 rounded-lg text-amber-700 bg-amber-100 border border-amber-300">
  Expire le {date}
</span>
```

**Toggle historique** : Checkbox dans la section des filtres

```tsx
<label className="flex items-center gap-2 cursor-pointer">
  <input type="checkbox" checked={showHistory} onChange={...} />
  <span>Afficher l'historique des tarifs</span>
</label>
```

### Duplication des tarifs (FAIT)

Permet de copier tous les champs tarifaires (abonnement + prix kWh) d'une ligne de puissance vers la ligne suivante ou toutes les autres lignes du meme groupe.

**Fonctionnement :**

- Icone `CopyDown` (lucide-react) placee a cote de l'icone corbeille dans la colonne d'actions
- Visible uniquement en mode edition
- Clic ouvre un menu contextuel avec deux options :
  - "Dupliquer vers la ligne suivante" : copie vers la puissance immediatement inferieure
  - "Dupliquer vers toutes les lignes" : copie vers toutes les autres puissances du groupe
- Les valeurs dupliquees sont marquees comme "modifiees" (highlight ambre)
- Le bouton "ligne suivante" est desactive sur la derniere ligne du groupe
- Le bouton "toutes les lignes" est desactive si le groupe n'a qu'une seule puissance
- Toast de confirmation apres duplication

**Champs copies selon le type d'offre :**

- Toujours : `subscription_price` (abonnement)
- BASE : `base_price`
- BASE_WEEKEND : `base_price`, `base_price_weekend`
- HC_HP / HC_NUIT_WEEKEND / HC_WEEKEND : `hc_price`, `hp_price`
- TEMPO : `tempo_blue_hc`, `tempo_blue_hp`, `tempo_white_hc`, `tempo_white_hp`, `tempo_red_hc`, `tempo_red_hp`
- EJP : `ejp_normal`, `ejp_peak`
- ZEN_FLEX / SEASONAL : `hc_price_summer`, `hp_price_summer`, `hc_price_winter`, `hp_price_winter` (pour une offre Zen Flex : `*_summer` = Eco, `*_winter` = Sobriete ; heures creuses EDF 13h-18h et 20h-8h)
- ZEN_WEEK_END : `base_price`, `base_price_weekend`
- ZEN_WEEK_END_HP_HC : `hc_price`, `hp_price`, `hc_price_weekend`, `hp_price_weekend`

**UI :**

- Bouton : `text-primary-500 dark:text-primary-400 hover:bg-primary-50`
- Menu dropdown : `bg-white dark:bg-gray-800 border shadow-lg rounded-lg z-50 w-64`
- Fermeture au clic exterieur (useEffect sur document click)

### Warning perte de modifications (FAIT)

Quand l'utilisateur a des modifications en cours (tarifs edites, puissances ajoutees/supprimees, groupes crees, noms renommes) et clique sur une action qui ferait perdre ces modifications, une modale de confirmation s'affiche.

**Actions protegees :**

- Clic "Mode lecture" (quitter le mode edition)
- Clic sur un autre fournisseur
- Clic sur un autre type d'offre

**Fonctionnement :**

- Fonction `confirmOrExecute(action)` verifie `hasAnyModifications`
- Si pas de modification en cours : action executee directement sans confirmation
- Si modifications en cours : affiche une modale avec le nombre de modifications et un avertissement
- 3 boutons dans la modale :
  - **Annuler** : ferme la modale, modifications preservees
  - **Soumettre** : ferme la modale et ouvre le recap de soumission (`showRecapModal`)
  - **Continuer sans soumettre** : l'action est executee (modifications perdues)
- Clic sur le backdrop : equivalent a "Annuler"

**State :**

```typescript
const [confirmDialog, setConfirmDialog] = useState<{
  title: string
  message: string
  onConfirm: () => void
  onSubmit: () => void
} | null>(null)
```

**UI :**

- Style identique a `Admin/Offers.tsx` (pattern inline state)
- Titre : `text-xl font-bold text-orange-600` (type warning)
- Message : inclut le nombre de modifications et un conseil de soumission
- Backdrop : `bg-black/50` ferme la modale au clic
- Bouton "Annuler" : `bg-gray-100 dark:bg-gray-700`
- Bouton "Soumettre" : `bg-primary-600 hover:bg-primary-700 text-white` avec icone `Send`
- Bouton "Continuer sans soumettre" : `bg-orange-600 hover:bg-orange-700 text-white`

### Mode IA - Import JSON (FAIT)

Permet d'importer les tarifs d'un fournisseur via un JSON genere par une IA externe.

**Prerequis :** Mode edition actif + fournisseur selectionne.

**Flux :**

1. L'utilisateur clique sur "Mode IA" dans la barre d'outils
2. Un panneau s'ouvre avec un prompt pre-genere contenant le nom du fournisseur et tous les types d'offres
3. L'utilisateur copie le prompt, le colle dans son IA preferee
4. L'IA genere un JSON multi-offres
5. L'utilisateur colle le JSON et clique "Importer"
6. Les donnees sont validees et injectees dans les champs d'edition

**Format JSON multi-offres :**

```json
{
  "offers": [
    {
      "offer_name": "Nom de l'offre",
      "offer_type": "BASE",
      "valid_from": "2025-02-01",
      "valid_until": null,
      "warning": "optionnel",
      "deprecated": false,
      "power_variants": [
        {
          "power_kva": 6,
          "subscription_price": 12.34,
          "base_price": 0.2516
        }
      ]
    }
  ]
}
```

Le champ `deprecated: true` permet a l'IA de signaler des offres qui n'existent plus chez le fournisseur. Sans aucun prix, ces offres sont affichees en orange dans le panneau de resultat et proposees a la suppression dans le recapitulatif. Avec des prix, la grille s'ajoute a l'historique et rien n'est supprime. Sans `valid_until`, elle reste en vigueur (offre fermee a la vente), sauf si le fichier porte aussi la grille ouverte de la meme offre : elle est alors ecartee, avec une notification affichee 5 secondes (MED-337).

**Logique d'import (`importAIJson`) :**

- `valid_from` et `valid_until` : dates `AAAA-MM-JJ`. Un instant ISO (export du site anterieur a MED-335) est converti au jour de Paris ; une date illisible, une heure sans fuseau, ou une grille close sans debut ou finissant avant son debut refuse l'import
- Une offre avec `valid_until` et des prix s'ajoute a l'historique, meme sans `deprecated` : elle ne met jamais a jour la grille ouverte
- Une entree a une seule puissance est ignoree si une entree a plusieurs puissances du meme nom et du meme type porte deja cette puissance pour la meme grille. Deux grilles ouvertes sont la meme si leurs debuts sont egaux ou si l'un manque ; une grille historique ne l'est que pour exactement la meme periode (MED-337)
- Rapprochement par nom commercial exact ; a defaut, par un nom approchant s'il est le seul et si le fichier ne le cite pas lui-meme (« Flex Plus » n'ecrase pas « Flex » quand le fichier porte les deux ; seul, il met a jour « Flex » : verifier le recapitulatif)
- Un second import qui redonne la valeur de la base retire les prix poses par le premier ; une correction faite a la main reste
- L'export JSON du site (bouton « Copier les offres en JSON ») ecrit ces memes dates `AAAA-MM-JJ` : le reimporter tel quel ne modifie, ne clot et n'ajoute rien
- Nettoyage automatique des blocs markdown (` ```json ... ``` `)
- Validation du type d'offre (doit etre un type connu)
- Pour chaque variante de puissance :
  - Si match par `power_kva` dans les offres existantes du fournisseur : injection dans `editedOffers`
  - Si pas de match : ajout dans `newPowersData`
- Offres avec `deprecated: true` et sans `power_variants` : stockees dans `deprecatedOffers` et proposees a la suppression
- Rapport detaille par offre (matched, added, unchanged, historical, deprecated, warnings). Seules les offres reellement visees comptent dans « offre(s) a supprimer », jamais une grille historique (MED-337). Le panneau se ferme des que l'import propose quelque chose, y compris une grille historique deja en base : seuls la notification et le recapitulatif restent alors visibles
- Si import multi-types : passage automatique du filtre en "all"

**Detection d'offres obsoletes :**

Le prompt demande a l'IA de comparer les offres trouvees avec celles existantes. Si une offre n'existe plus, l'IA la retourne avec `deprecated: true`. Retournees sans prix, ces offres sont :

- Affichees en orange dans le resultat d'import ("obsolete - suppression proposee")
- Stockees dans le state `deprecatedOffers`
- Affichees dans le recapitulatif avant soumission (section orange avec icone Trash2)
- Soumises comme demande de suppression via l'endpoint batch

**Conseils source de donnees :**

Un encadre amber est affiche entre le prompt et la zone de saisie JSON avec des conseils :

- Page HTML ou lien web : source la plus fiable
- Image (capture d'ecran) : bonne alternative
- PDF : difficile a lire pour les IA (colonnes melangees, tableaux mal interpretes)
- Rappel : toujours verifier les tarifs avant de soumettre

**States :**

```typescript
const [showAIMode, setShowAIMode] = useState(false)
const [aiJsonInput, setAiJsonInput] = useState('')
const [aiImportResult, setAiImportResult] = useState<{
  success: boolean
  message: string
  details?: Array<{
    offer_type: string
    offer_name: string
    matched: number
    added: number
    unchanged?: number
    deprecated?: boolean
    historical?: boolean
    warning?: string
  }>
} | null>(null)
const [deprecatedOffers, setDeprecatedOffers] = useState<Array<{
  offer_type: string
  offer_name: string
  offer_ids: string[]
  warning: string
}>>([])
```

**UI :**

- Bouton "Mode IA" : `bg-purple-50 dark:bg-purple-900/30 text-purple-700` (inactif) / `bg-purple-600 text-white` (actif)
- Panneau : `border-purple-200 dark:border-purple-700` avec header violet
- Prompt : `<pre>` avec bouton "Copier" en overlay
- Textarea : pour coller le JSON
- Resultat : vert si succes, rouge si erreur, avec details par offre et warnings amber
- Reset automatique au changement de fournisseur

## Flux utilisateur

1. Consulter les offres en mode lecture (par defaut)
2. Cliquer sur "Proposer des modifications" pour passer en mode edition
3. Selectionner un fournisseur (boutons) ou :
   - Cliquer sur le bouton `+` en bas pour ajouter un nouveau fournisseur
   - Survoler un fournisseur et cliquer sur la corbeille pour proposer sa suppression
4. Selectionner un type d'offre (boutons) ou :
   - Cliquer sur "Proposer une nouvelle offre" pour ajouter un nouveau type d'offre au fournisseur
5. Effectuer les modifications souhaitees :
   - **Manuellement** : Modifier les tarifs existants (champs inline)
   - **Duplication** : Dupliquer les tarifs d'une ligne vers la suivante ou toutes les lignes
   - **Mode IA** : Cliquer "Mode IA", copier le prompt, coller le JSON genere par l'IA
   - Marquer des puissances pour suppression (icone corbeille)
   - Ajouter une ou plusieurs puissances (bouton "Ajouter une puissance")
6. Renseigner le lien vers la fiche tarifaire officielle (optionnel pour admin/moderateur)
7. Cliquer sur "Envoyer les contributions"
8. Les contributions sont soumises en batch et apparaissent dans "Mes contributions"

### Licence des donnees (MED-302)

`DataLicenceNotice` affiche la clause CC BY 4.0, avec un lien vers `LICENSE-DATA.md`, juste avant les boutons d'envoi du
recapitulatif et du formulaire de nouveau fournisseur, pour les contributeurs comme pour les moderateurs. Sans case a
cocher. La reactivation d'une offre expiree n'envoie aucune donnee saisie : pas de clause.

## Soumission batch

Les contributions sont envoyees en un seul appel API (`POST /energy/contribute/batch`) au lieu d'un appel par modification. Cela permet :

- **Une seule notification Slack** regroupant toutes les modifications par type (mises a jour, nouvelles offres, suppressions)
- **Un seul email** aux administrateurs avec un tableau recapitulatif
- **Une seule transaction** base de donnees pour l'ensemble du lot
- **Un rapport** avec le nombre de contributions creees et les eventuelles erreurs

**Endpoint batch :**

```text
POST /energy/contribute/batch
Body: { "contributions": [...], "price_sheet_url": "..." }
Response: { "created": 96, "errors": 0, "error_details": [], "message": "..." }
```

**Types de contributions dans le batch :**

- Modifications de tarifs existants (match par `existing_offer_id`)
- Nouvelles puissances (`power_variants` sans `existing_offer_id`)
- Suppressions de fournisseurs (`offer_name` contient `[SUPPRESSION FOURNISSEUR]`)
- Offres obsoletes (`offer_name` contient `[SUPPRESSION]`, `power_kva: 0`)

**Droits et champs facultatifs :**

- Tout compte non démo peut proposer. Sont privilégiés : `is_admin`, ou le rôle `admin` ou `moderator`.
- `auto_approve: true` est réservé aux comptes privilégiés, sinon `FORBIDDEN`.
- Le `price_sheet_url` du lot est obligatoire pour les autres comptes, même si chaque offre a le sien (`MISSING_FIELD`), sauf si toutes les offres sont des `[REACTIVATION]`.
- `offer_name` et `offer_type` sont obligatoires à la création et à la modification : `MISSING_FIELD` si absents, null ou vides, `INVALID_FORMAT` si ce n'est pas du texte (MED-314).
- Un lot est refusé en entier (`INVALID_FORMAT`, rien d'écrit) si un élément n'est pas un objet, ou si son `offer_name` ou sa `valid_from` n'est pas du texte. Un nom ou un type absent, vide, ou un type qui n'est pas du texte n'écarte que l'offre concernée (`error_details`). Limite connue : un `existing_provider_id` inconnu fait encore échouer tout le lot.
- « Appliquer directement » annonce le nombre d'offres réellement appliquées. Les échecs, toujours en attente dans l'administration des contributions, sont signalés à part des offres ignorées (déjà traitées par quelqu'un d'autre, ou invalides).
- Une offre du lot sans `price_sheet_url` (absent, null ou vide) prend celui du lot. Sans aucune fiche, la colonne reçoit une chaîne vide.
- `offer_name` ou `valid_from` à null se traite comme une clé absente. Une offre sans nom est refusée dans `error_details`, les autres sont créées. Les offres sans date sont créées après les offres datées, dans l'ordre reçu.
