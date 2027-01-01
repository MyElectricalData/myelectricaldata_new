# Interface Mode Client

## Navigation

Le mode client propose une navigation simplifiée par rapport au mode serveur.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           NAVIGATION MODE CLIENT                            │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌────────────────────────────────────────────────────────────────────┐     │
│  │  🏠 Tableau de bord                                                │     │
│  │  📊 Consommation                                                   │     │
│  │     ├─ kWh                                                         │     │
│  │     └─ Euro                                                        │     │
│  │  ⚡ Production                                                     │     │
│  │  📈 Bilan                                                          │     │
│  │  🧮 Simulateur                                                     │     │
│  │  🔴 Tempo                                                          │     │
│  │  🟢 EcoWatt                                                        │     │
│  │  ───────────────────                                               │     │
│  │  📤 Exporter                   ← NOUVEAU                           │     │
│  └────────────────────────────────────────────────────────────────────┘     │
│                                                                             │
│  Pages SUPPRIMÉES (vs mode serveur) :                                       │
│  ✗ Page d'accueil (landing)                                                 │
│  ✗ Inscription / Connexion                                                  │
│  ✗ Administration                                                           │
│  ✗ FAQ                                                                      │
│  ✗ Paramètres avancés                                                       │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Bandeau d'information

Un message de MyElectricalData peut s'afficher en haut de toutes les pages, par exemple pour annoncer la fin de support de votre version. Rien n'est envoyé à votre client : il lit les messages auprès de la passerelle quand vous ouvrez l'interface, en indiquant seulement sa version, sans vos identifiants.

| Couleur | Sens           | Fermeture                              |
|---------|----------------|----------------------------------------|
| Bleu    | Information    | Définitive                             |
| Jaune   | Avertissement  | Revient après 7 jours                  |
| Rouge   | Fin de support | Impossible, disparaît à la mise à jour |

La fermeture est mémorisée dans le navigateur. Un message dont le texte change s'affiche de nouveau. Passerelle injoignable : aucun bandeau, le reste de l'interface n'est pas touché. Pour mettre à jour : [Mettre à jour son client](./mise-a-jour.md).

---

## Différences par page

### Tableau de bord

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| Source PDL | Base locale + Enedis | API MyElectricalData |
| Bouton sync | Actualiser cache | Synchroniser depuis API |
| Statut consent | Affiché | Masqué (géré côté serveur) |
| Actions PDL | CRUD complet | Puissance et heures creuses (envoyées à la passerelle), offre ; ni ajout ni suppression |

**Mode client** : Affiche uniquement les PDL autorisés sur le compte MyElectricalData distant.

```tsx
// Dashboard mode client
<Dashboard>
  <Header>
    <h1>Tableau de bord</h1>
    <SyncButton onClick={syncFromApi}>
      🔄 Synchroniser
    </SyncButton>
  </Header>

  <LastSyncInfo>
    Dernière synchronisation : {lastSync}
  </LastSyncInfo>

  <PDLGrid>
    {pdls.map(pdl => (
      <PDLCard key={pdl.id} pdl={pdl} isClientMode />
    ))}
  </PDLGrid>
</Dashboard>
```

#### Puissance souscrite et heures creuses

La puissance et les heures creuses modifiées sur la carte du PDL sont enregistrées **sur la passerelle d'abord**, puis dans le client. Les deux restent identiques : un redémarrage ou une synchronisation n'efface plus la saisie.

- Cela vaut pour la puissance souscrite, les heures creuses habituelles, les heures creuses saisonnières et les jours entièrement en heures creuses. L'offre choisie et vos prix saisis restent propres au client.
- Si la passerelle est injoignable ou refuse (identifiants, quota, PDL absent du compte), rien n'est enregistré : la raison s'affiche et le champ reprend sa valeur précédente. Les saisons en cours de saisie restent à l'écran, pour réessayer.
- Si la passerelle ne répond pas à temps, le client relit sa liste de PDL. Quand la modification y est, elle est enregistrée. Sinon, l'écran indique que son état est incertain : synchronisez quelques minutes plus tard pour voir la valeur retenue.
- Il reste toujours au moins une plage habituelle : retirer la dernière n'enregistre rien, un message le signale.
- Une valeur changée directement sur la passerelle remplace celle du client à la synchronisation suivante.
- **PDL partagé** par un autre compte : la puissance et les heures creuses habituelles sont en lecture seule, elles se modifient dans le compte de leur propriétaire. Les saisons et les jours entièrement en heures creuses restent modifiables et ne sont enregistrés que dans votre client. Si le propriétaire règle les siens, ils les remplacent à la synchronisation suivante.
- Avec l'offre **EDF Zen Flex**, la carte indique que les horaires sont fixés par l'offre : les plages, saisons et jours réglés ne sont pas utilisés tant qu'elle est choisie.

**Votre saisie ou la valeur d'Enedis ?** Une puissance ou des heures creuses habituelles modifiées à la main sont retenues comme votre saisie, avec leur date, et suivies partout : pages du client et exports (Home Assistant, MQTT, VictoriaMetrics). Sans saisie, les pages utilisent la valeur de la carte et les exports suivent le contrat relu chaque jour chez Enedis, dont ses changements d'heures creuses. La carte du PDL dit ce qu'il en est, séparément pour la puissance et pour les heures creuses :

| Message sur la carte | Ce que cela veut dire | Boutons |
| --- | --- | --- |
| « Votre saisie du JJ/MM/AAAA » | Votre valeur est utilisée partout. | |
| « Enedis indique … » | Enedis a une autre valeur que votre saisie, qui reste utilisée. | **Revenir à Enedis** |
| « Enedis a changé depuis votre saisie » | Enedis a modifié votre contrat (réforme des heures creuses, par exemple). Votre saisie reste utilisée tant que vous ne revenez pas à Enedis. | **Revenir à Enedis** |
| « Les exports utilisent la valeur Enedis » | La carte et Enedis diffèrent, et la valeur de la carte n'est pas retenue comme une saisie. C'est le cas d'une correction faite avant que cette fonction existe. Si la carte n'a pas de valeur, seul le second bouton est proposé. | **Garder ma valeur partout**, **Prendre celle d'Enedis** |

- Aucun message : les deux valeurs sont les mêmes, ou Enedis n'en a pas fourni.
- Saisir la valeur d'Enedis revient à la suivre de nouveau.
- Relire le contrat Enedis depuis le site de la passerelle (bouton « Sync » du PDL) remplace votre saisie.
- Avec une offre Tempo ou EDF Zen Flex, aucun message sur les heures creuses : celles de l'offre s'appliquent.
- En **EJP** (offre choisie ou, sans offre, option du compteur), les heures creuses ne servent pas : les pages et les exports comptent des heures normales et des heures de pointe, de 7 h à 1 h les jours EJP publiés par EDF.
- En **EJP**, le prix de l'offre choisie s'applique à tous les jours, y compris ceux d'avant sa grille (avant le 1er août 2026 pour la grille actuelle) : limite connue, l'EJP ne suit pas les grilles successives du Tarif Bleu.
- Une valeur ancienne n'est jamais prise d'office pour une saisie : tant que vous ne choisissez pas, les exports ne changent pas. Seule une correction déjà datée par la passerelle est suivie dès la mise à jour du client.
- Sans offre choisie, le coût de la carte Linky de Home Assistant utilise le Tarif Bleu qui correspond à la puissance de la carte du PDL, même quand les autres exports suivent celle d'Enedis. Choisissez votre offre pour lever l'écart.
- Les heures déjà importées dans le panneau Énergie de Home Assistant gardent leur ancienne ventilation.

#### PDL partagés avec l'admin

Un compte admin de la passerelle voit, sous les cartes, le panneau **PDL partagés avec vous** : les PDL que des utilisateurs lui ont partagés (réglage « partage avec l'admin » de leur compte). Une case à cocher par PDL choisit ceux à copier dans le client local, pour tester l'interface avec leurs données.

- Rien n'est synchronisé tant qu'un PDL n'est pas coché. Cocher lance la synchro de ce PDL, décocher le purge localement.
- Un PDL coché garde sa carte, avec le badge **Partagé** (info-bulle : e-mail du propriétaire), et son éventuelle liaison consommation / production est recopiée.
- Un compte non admin ne voit pas le panneau (la passerelle répond 403 à `GET /admin/shared-pdls`, il se masque).
- Décocher demande une confirmation, car la purge supprime aussi les mesures du PDL.
- Décocher pendant une synchro ou un export arrête ce PDL : plus rien n'est enregistré ensuite, les autres PDL continuent.
- Ce qui est déjà parti vers Home Assistant, MQTT, VictoriaMetrics ou InfluxDB n'est pas effacé par le client.
- Des relevés d'un PDL retiré pendant sa synchro peuvent être restés en base avec une ancienne version. Pour les effacer,
  cocher de nouveau ce PDL, puis le décocher.

Détail du flux, du quota et de la purge : [Architecture, PDL partagés](architecture.md#pdl-partagés-avec-ladmin).

### Consommation (kWh)

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| Source données | Cache Valkey (24h) | Base locale (indéfini) |
| Historique | 3 ans (journalier), 2 ans (courbe de charge) | Tout ce que contient la base locale |
| Performance | Requête Enedis si miss | Toujours local |

**Mode client** : Les données sont persistées indéfiniment. Pas de rechargement depuis Enedis.
Les pages affichent tout l'historique local, y compris celui importé depuis la V1
([Migrer depuis la V1](./migration-v1.md)) : une carte, une barre et une courbe par année, sans
plafond. Enedis n'est sollicité que dans sa fenêtre (3 ans de journalier, 2 ans de courbe de
charge), pour combler les trous récents, et jamais avant la date de mise en service du contrat
(consommation ou production), où il n'a aucune donnée. Cette borne vaut pour la synchronisation
comme pour les pages de l'interface, qui ne demandent à la passerelle que les plages manquantes.
Les trous confirmés vides par Enedis sont mémorisés par la synchronisation (7 jours, voir
[Architecture](./architecture.md)) et lus par les pages de consommation, de production et de puissance max :
elles ne les redemandent plus à la passerelle pendant ce délai.

### Consommation (Euro)

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| Calcul prix | Temps réel | Temps réel |
| Offres | Scraping + admin | Configuration locale |
| Historique | 2 dernières années | 2 dernières années (offre actuelle, jours Tempo) |

**Mode client** : Les offres tarifaires sont configurées localement ou récupérées depuis l'API.

**Tarif réglementé** (Tarif Bleu et Tempo d'EDF) : chaque jour est calculé au prix en vigueur ce jour-là, abonnement compris, sans changer d'offre quand le tarif évolue. Les jours dont le prix manque au catalogue sont signalés et comptés au prix de l'offre choisie. Les autres offres gardent le même prix sur toute la période.

Si votre contrat n'est pas dans la liste (grille tarifaire souscrite avant la grille actuelle, offre locale…), utilisez, sur la carte du PDL du tableau de bord, le lien **« Mon offre n'est pas dans la liste : saisir mes prix »** : option Base ou Heures Creuses / Pleines, puissance, abonnement en €/mois et prix du kWh TTC, tels qu'ils figurent sur votre facture. L'offre est enregistrée localement, sélectionnée sur le PDL et conservée lors des synchronisations avec la passerelle. Elle sert à la page Consommation (€), au simulateur et aux exports (dont les coûts envoyés à Home Assistant).

#### Heures creuses saisonnières

Avec la réforme des heures creuses, les plages peuvent changer entre l'hiver (du 1er novembre au 31 mars) et l'été (du 1er avril au 31 octobre). Sur la carte du PDL, sous les heures creuses habituelles, le bloc **« Heures creuses saisonnières »** permet de saisir les plages d'hiver et d'été indiquées par votre fournisseur, et la date à partir de laquelle elles s'appliquent.

- Avant cette date, et pour une saison laissée vide, les heures creuses habituelles s'appliquent : l'historique garde ses anciennes plages. Si vous n'en avez aucune, 22h-6h est supposé, sauf si vous avez coché des jours entièrement HC : les autres jours sont alors en heures pleines.
- Les plages saisonnières sont conservées lors du rafraîchissement du contrat Enedis et de la modification des heures creuses habituelles, ainsi que lors des synchronisations tant que la passerelle n'en a pas d'autres : les siennes les remplacent. Désactiver le bloc les retire.
- Elles servent aux pages Consommation (kWh et €), à la courbe détaillée, au simulateur et aux exports Home Assistant et MQTT pour les offres heures pleines / heures creuses.
- Sans effet avec une offre Tempo (heures creuses de 22h à 6h toute l'année), avec l'offre EDF Zen Flex (grille du fournisseur) et avec une offre Base, sauf pour la répartition HC/HP de la page Consommation (kWh), qui reste affichée en option Base comme une estimation « si vous passiez en HC/HP », et pour les séries et capteurs HC/HP des exports quand la passerelle donne au PDL une option HC/HP et que l'offre Base n'est pas saisie à vos propres prix (cf. [Home Assistant](integrations/home-assistant.md)).
- Au simulateur, à la page Consommation (€) et dans les exports, les offres « FlexiWatt 2 saisons » d'Enercoop (avec ou sans Pointe Mobile) sont chiffrées avec les heures creuses du fournisseur, pas avec celles de votre carte : 0h-7h et 13h-16h en semaine de novembre à mars, 11h-17h en semaine d'avril à octobre, week-ends et jours fériés entiers. Vos plages habituelles, saisonnières et vos jours cochés n'y changent rien.
- Aux mêmes endroits, les offres à tarif de week-end comptent le samedi et le dimanche entiers au prix de week-end, ainsi que les jours fériés nationaux chez EDF (Zen Week-End), Engie (Happy Week-end) et Enercoop (FlexiWatt Nuit & Week-end). En semaine, les heures creuses sont celles de votre carte, sauf chez Enercoop (23h-6h). OHM peut en fixer d'autres : le coût réel peut alors différer. Le jour de semaine choisi avec Zen Week-End Plus n'est compté que pour la version heures pleines / heures creuses, et si vous le cochez dans « Jours entièrement HC » ci-dessous ; sinon, le coût affiché est trop élevé.
- La page Consommation (kWh) répartit vos kWh entre heures creuses et heures pleines avec ces mêmes règles (FlexiWatt 2 saisons et offres de week-end) et dit sur la page celle qu'elle applique. Elle donne les mêmes kWh que la page Consommation (€), sauf avec l'option Pointe Mobile pour un jour d'hiver dont la couleur Tempo est inconnue, que la page € ne peut pas chiffrer.

#### Jours entièrement en heures creuses

Certains contrats comptent des jours de semaine entiers en heures creuses (par exemple le mercredi). Sur la carte du PDL, la section **« Jours entièrement HC »** propose une case par jour. Elle est indépendante des saisons : un contrat heures pleines / heures creuses simple, sans plage saisonnière, peut la régler.

- Un jour coché est entièrement en heures creuses, quelle que soit la saison, et prime sur les plages habituelles, les plages saisonnières et le week-end. Les autres jours gardent leurs plages ; sans aucune plage, ils sont en heures pleines (jamais le défaut 22h-6h).
- Décocher tous les jours les retire (la liste vide est enregistrée). Ils sont conservés lors du rafraîchissement du contrat Enedis et de la modification des plages, ainsi que lors des synchronisations tant que la passerelle n'en a pas d'autres : les siens les remplacent.
- Ils servent aux mêmes écrans et exports que les plages saisonnières : pages Consommation (kWh et €), courbe détaillée, simulateur, exports Home Assistant et MQTT (dont la ventilation HP/HC d'un PDL qui n'a que des jours cochés). Un créneau qui déborde minuit est compté jour par jour.
- Sans effet avec une offre Tempo, avec l'offre EDF Zen Flex et avec une offre Base, avec les mêmes exceptions que les plages saisonnières.

### Production

Comportement identique à la consommation, avec stockage local indéfini.

### Bilan

Synthèse calculée à partir des données de la base locale.

### Contribuer

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| Destination | Base locale | API MyElectricalData distante |
| Validation | Immédiate | Après envoi à l'API |

**Mode client** : Les contributions sont envoyées vers l'API centrale pour bénéficier à la communauté.
L'entrée « Contribuer » n'est pas dans le menu du client : on contribue depuis la passerelle (lien « Passerelle » du menu).

### Simulateur

Le simulateur est dans le menu du client, comme sur le portail : le calcul se fait dans le navigateur, à partir des
données de consommation locales et du catalogue d'offres synchronisé depuis la passerelle. Le lien
« Contribuez au simulateur » (fournisseur absent de la liste) ouvre la contribution aux offres sur la passerelle
(`www.v2.myelectricaldata.fr/contribute/offers`), dans un nouvel onglet.

### Tempo

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| Source | API RTE directe | API MyElectricalData |
| Stockage | Cache Valkey | Base locale |
| Historique | J-1 à J+1 | Complet (années précédentes) |

### EcoWatt

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| Source | API RTE directe | API MyElectricalData |
| Stockage | Cache Valkey | Base locale |
| Alertes | Temps réel | Selon sync |

### Exporter (NOUVEAU)

Page exclusive au mode client pour configurer les destinations d'export.

Voir [documentation détaillée](./exporters.md).

---

## Composants modifiés

### Header

```tsx
// Mode serveur
<Header>
  <Logo />
  <Navigation />
  <UserMenu>
    <Avatar />
    <Dropdown>
      <MenuItem>Profil</MenuItem>
      <MenuItem>Paramètres</MenuItem>
      <MenuItem>Déconnexion</MenuItem>
    </Dropdown>
  </UserMenu>
</Header>

// Mode client (simplifié)
<Header>
  <Logo />
  <Navigation />
  <SyncStatus>
    Dernière sync: {lastSync}
  </SyncStatus>
</Header>
```

### Sidebar

```tsx
// Mode client - menu réduit
const clientMenuItems = [
  { path: '/dashboard', icon: Home, label: 'Tableau de bord' },
  { path: '/consumption', icon: Zap, label: 'Consommation', submenu: [
    { path: '/consumption', label: 'kWh' },
    { path: '/consumption/euro', label: 'Euro' },
  ]},
  { path: '/production', icon: Sun, label: 'Production' },
  { path: '/bilan', icon: BarChart, label: 'Bilan' },
  { path: '/simulator', icon: Calculator, label: 'Simulateur' },
  { path: '/tempo', icon: Palette, label: 'Tempo' },
  { path: '/ecowatt', icon: Leaf, label: 'EcoWatt' },
  { type: 'separator' },
  { path: '/export', icon: Upload, label: 'Exporter' },  // NOUVEAU
];
```

### PDLCard

```tsx
// Mode client - puissance, heures creuses et offre modifiables, ni ajout ni suppression de PDL
<PDLCard isClientMode>
  <PDLHeader>
    <PDLName>{pdl.name}</PDLName>
    <PDLId>{pdl.usage_point_id}</PDLId>
  </PDLHeader>

  <PDLStats>
    <Stat label="Consommation" value={consumption} />
    <Stat label="Production" value={production} />
  </PDLStats>

  {/* Pas de bouton de suppression */}
</PDLCard>
```

---

## Routes

### Définition

```typescript
// apps/web/src/routes/client.tsx

import { createBrowserRouter, Navigate } from 'react-router-dom';

export const clientRouter = createBrowserRouter([
  {
    path: '/',
    element: <ClientLayout />,
    children: [
      // Redirection racine → dashboard
      { index: true, element: <Navigate to="/dashboard" replace /> },

      // Pages principales
      { path: 'dashboard', element: <Dashboard /> },
      { path: 'consumption', element: <ConsumptionKwh /> },
      { path: 'consumption/euro', element: <ConsumptionEuro /> },
      { path: 'production', element: <Production /> },
      { path: 'bilan', element: <Bilan /> },
      { path: 'simulator', element: <Simulator /> },
      { path: 'contribute', element: <Contribute /> },
      { path: 'tempo', element: <Tempo /> },
      { path: 'ecowatt', element: <Ecowatt /> },
      { path: 'export', element: <Export /> },

      // Catch-all → dashboard
      { path: '*', element: <Navigate to="/dashboard" replace /> },
    ],
  },
]);
```

### Comparaison

```
MODE SERVEUR                    MODE CLIENT
────────────────────────        ────────────────────────
/                               / → /dashboard (redirect)
/signup                         ✗
/login                          ✗
/oauth/callback                 ✗
/dashboard                      /dashboard
/consumption                    /consumption
/consumption/euro               /consumption/euro
/production                     /production
/bilan                          /bilan
/contribute                     /contribute
/tempo                          /tempo
/ecowatt                        /ecowatt
/simulator                      /simulator
/faq                            ✗
/settings                       ✗
                                /preferences ← période d'analyse
/admin/*                        ✗
                                /export ← NOUVEAU
```

---

## État global (Zustand)

### Mode serveur

```typescript
// authStore - authentification complète
interface AuthState {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  refreshToken: () => Promise<void>;
}
```

### Mode client

```typescript
// syncStore - état de synchronisation
interface SyncState {
  lastSync: Date | null;
  isSyncing: boolean;
  syncProgress: number;
  syncError: string | null;
  sync: () => Promise<void>;
}

// exportStore - configuration exports
interface ExportState {
  configs: ExportConfig[];
  logs: ExportLog[];
  loadConfigs: () => Promise<void>;
  saveConfig: (config: ExportConfig) => Promise<void>;
  testConnection: (type: string) => Promise<boolean>;
  runExport: (type: string) => Promise<void>;
}
```

---

## Responsive

Le mode client conserve le même comportement responsive que le mode serveur :

| Breakpoint | Sidebar | Layout |
|------------|---------|--------|
| < 768px | Masquée (hamburger) | Mobile |
| 768px - 1024px | Icônes seules | Tablet |
| > 1024px | Complète | Desktop |

---

## Theme

Le mode client supporte le dark mode avec les mêmes variables CSS.

```css
/* Identique au mode serveur */
:root {
  --primary-600: #0284c7;
  --gray-800: #1f2937;
  /* ... */
}

.dark {
  --primary-600: #38bdf8;
  --gray-800: #f3f4f6;
  /* ... */
}
```

---

## Build conditionnel

Le frontend peut être buildé en mode client ou serveur :

```bash
# Build mode client (défaut)
npm run build

# Build mode serveur
VITE_SERVER_MODE=true npm run build
```

Le tree-shaking supprime automatiquement les composants non utilisés (admin, auth, etc.).
