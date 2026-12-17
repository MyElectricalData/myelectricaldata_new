---
sidebar_position: 8
---

# Signaler un problème

Un problème, une idée, une question ? Le bouton **GitHub**, en bas de la barre latérale (client et site), ouvre une fenêtre qui vous mène au bon endroit en deux clics.

## Choisir le bon formulaire

| Vous voulez | Formulaire |
| --- | --- |
| Signaler un bug du client installé chez vous | **Bug du client local** |
| Signaler un bug du site ou de l'API de la passerelle | **Bug du site ou de la passerelle** |
| Proposer une nouveauté | **Demande d'évolution** |
| Poser une question quand la FAQ n'a pas suffi | **Question ou aide** |

Chaque lien ouvre le formulaire correspondant sur GitHub (`issues/new?template=…`). Une fenêtre propose aussi le dépôt, la communauté Discord (#myelectricaldata) et le forum **Support MyElectricalData AI**, où un assistant répond à partir de la documentation.

:::warning Une issue GitHub est publique
Tout ce que vous écrivez est lisible par tout le monde. Ne collez jamais votre `client_secret`, un mot de passe, un jeton ni votre numéro de PDL complet.
:::

## Le rapport de debug (client local)

Dans la fenêtre, **Générer le rapport de debug** rassemble ce qu'il faut pour diagnostiquer, sans que vous ayez à le chercher :

- les versions et l'environnement (application, Python, type de base de données, fuseau horaire, navigateur) ;
- l'état des synchronisations par PDL et le dernier passage du planificateur ;
- les exports configurés (type, nom, état, hôte visé), **sans identifiant ni mot de passe** ;
- les dernières erreurs et alertes de `app.log`.

Rien n'est envoyé : le rapport s'affiche dans un aperçu que vous pouvez relire et modifier, puis vous le **copiez** ou le **téléchargez** (`.txt`). Un rapport complet est trop long pour tenir dans l'adresse d'un lien : en pratique, copiez-le et collez-le dans le champ « Rapport de debug » du formulaire (le lien ne le préremplit que s'il est très court).

Si votre navigateur bloque la copie automatique (client ouvert en `http://` depuis un autre appareil du réseau local), le texte est sélectionné : copiez-le avec Ctrl+C (⌘C sur Mac) ou utilisez le téléchargement.

### Ce qui est masqué

Le masquage se fait dans le client, avant que le texte ne sorte :

| Donnée | Rendu |
| --- | --- |
| `client_secret`, `SECRET_KEY`, mots de passe, jetons, clés d'API (valeur nue ou entre guillemets, même avec une apostrophe) | `***` (le nom du champ reste lisible) |
| En-tête `Authorization: Bearer …` | `Bearer ***` |
| Identifiants dans une URL (`mqtt://utilisateur:mot_de_passe@hôte`) | `mqtt://***:***@hôte` (hôte, port et chemin gardés) |
| Numéro de PDL (14 chiffres) | `0122…9129` |

Relisez tout de même l'aperçu avant de publier : le masquage reconnaît les formes courantes, pas un secret écrit au milieu d'une phrase.

## Partager vos données avec un administrateur

Pour qu'un administrateur de la passerelle puisse regarder vos données et vous aider, cochez **Partager mes données avec un administrateur** dans la même fenêtre.

- Les administrateurs voient alors vos PDL, vos données de consommation et de production en cache, et votre contrat (offre, puissance, heures creuses). Ils ne voient pas votre configuration locale ni vos mots de passe.
- L'activation demande une confirmation qui rappelle ce qui devient visible.
- Décocher la case révoque l'accès aussitôt, sans confirmation.
- L'état affiché est celui de la passerelle. Si elle est injoignable, la case est désactivée plutôt que d'afficher un état faux.

Sur le site (mode serveur), la même option se règle dans **Mon compte**.
