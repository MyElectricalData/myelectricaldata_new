---
sidebar_position: 7
---

# Mettre à jour son client

Un bandeau de votre client ou du site vous annonce une nouvelle version ou la fin de support de la vôtre ? Cette page donne les commandes. Vos données, vos identifiants et vos réglages d'export sont conservés.

## Quelle version ai-je ?

Ouvrez `http://<votre machine>:8100/api/` dans un navigateur : le champ `version` donne la version installée. La dernière version publiée est sur la [page des versions GitHub](https://github.com/MyElectricalData/myelectricaldata_new/releases).

Les images publiées avant l'arrivée du bandeau d'information affichent le numéro de la version précédente : une image `2.71.1` répond `2.71.0`. Ce n'est pas le signe d'une mise à jour ratée.

## Avant de commencer

Faites une sauvegarde de la base : la mise à jour adapte sa structure au premier démarrage, et une version plus ancienne peut ensuite ne plus savoir la lire. Voir [Sauvegarde](./installation/docker.md#sauvegarde).

## Docker

Dans le dossier de votre fichier compose, avec **le fichier que vous utilisez déjà** :

```bash
# Un seul conteneur (recommandé)
docker compose -f docker-compose.client.yml pull
docker compose -f docker-compose.client.yml up -d
```

```bash
# Deux conteneurs, SQLite
docker compose -f docker-compose.sqlite.yml pull
docker compose -f docker-compose.sqlite.yml up -d
```

```bash
# Deux conteneurs, PostgreSQL embarqué
docker compose -f docker-compose.yml pull
docker compose -f docker-compose.yml up -d
```

Un simple `restart` ne suffit pas : il relance l'ancienne image. Si vous avez fixé une version dans le fichier compose (par exemple `client:2.60.0` au lieu de `client:latest`), changez-la d'abord.

Portainer, Synology ou un autre gestionnaire : demandez à **télécharger de nouveau l'image** puis à recréer le conteneur, en gardant le volume.

## Kubernetes (Helm)

Le chart se met à jour depuis le dépôt, et la version des images se fixe dans vos valeurs :

```yaml
# my-values.yaml : remplacez X.Y.Z par la dernière version publiée
backend:
  image:
    tag: "X.Y.Z"
frontend:
  image:
    tag: "X.Y.Z"
```

```bash
cd myelectricaldata_new && git pull && cd helm
helm dependency build ./myelectricaldata-client
helm upgrade myelectricaldata ./myelectricaldata-client -f my-values.yaml
```

Avec le tag `latest` du chart par défaut, `helm upgrade` ne change rien : le nœud garde l'image qu'il a déjà (`pullPolicy: IfNotPresent`). Fixez la version comme ci-dessus.

## Vérifier

1. Rouvrez `http://<votre machine>:8100/api/` : `version` donne la nouvelle version.
2. Rechargez l'interface. Le bandeau disparaît du client dès son redémarrage. Sur le site, il disparaît après le premier échange de votre client à jour avec la passerelle, au plus tard à la synchronisation suivante.

## Un problème ?

Consultez le [dépannage Docker](./installation/docker.md#dépannage), ou [signalez-le](./signaler-un-probleme.md). Vous venez de l'ancien client V1 (port 5000) ? Suivez plutôt [Migrer depuis la V1](./migration-v1.md).
