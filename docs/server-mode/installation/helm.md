---
sidebar_position: 3
---

# Installation Helm

Déploiement sur Kubernetes via Helm Chart.

## Prérequis

- Kubernetes 1.25+
- Helm 3.10+
- kubectl configuré
- Ingress Controller (nginx recommandé)
- StorageClass disponible
- Credentials Enedis DataHub

```bash
# Vérifier les versions
kubectl version --client
helm version
```

---

## Installation

### Étape 1 : Cloner le dépôt

```bash
git clone https://github.com/MyElectricalData/myelectricaldata_new.git
cd myelectricaldata_new/helm
```

### Étape 2 : Télécharger les dépendances

```bash
helm dependency build ./myelectricaldata-server
```

### Étape 3 : Créer un fichier de valeurs

```bash
cat > my-values.yaml << EOF
secrets:
  enedis:
    clientId:
      value: "your-enedis-client-id"
    clientSecret:
      value: "your-enedis-client-secret"
    environment: "production"

  rte:
    enabled: true
    clientId:
      value: "your-rte-client-id"
    clientSecret:
      value: "your-rte-client-secret"

  jwt:
    secretKey:
      value: "your-super-secret-key-minimum-32-characters"

  admin:
    emails: "admin@example.com"

postgres:
  enabled: true
  auth:
    password: "your-secure-postgres-password"

valkey:
  enabled: true

ingress:
  enabled: true
  className: "nginx"
  hosts:
    - host: myelectricaldata.example.com
      paths:
        - path: /
          pathType: Prefix
          service: frontend
        - path: /api
          pathType: Prefix
          service: backend
  tls:
    - secretName: myelectricaldata-tls
      hosts:
        - myelectricaldata.example.com
EOF
```

### Étape 4 : Installer

```bash
helm install myelectricaldata ./myelectricaldata-server -f my-values.yaml
```

### Étape 5 : Vérifier

```bash
# Statut
helm status myelectricaldata

# Pods
kubectl get pods -l app.kubernetes.io/instance=myelectricaldata

# Services
kubectl get svc -l app.kubernetes.io/instance=myelectricaldata
```

---

## Architecture déployée

```
┌────────────────────────────────────────────────────────┐
│                  Kubernetes Cluster                     │
├────────────────────────────────────────────────────────┤
│  ┌─────────────┐                                       │
│  │   Ingress   │ ◄─── myelectricaldata.example.com     │
│  └──────┬──────┘                                       │
│         │                                              │
│    ┌────┴────┐                                         │
│    │         │                                         │
│  ┌─▼───────┐ ┌─▼───────┐                               │
│  │Frontend │ │ Backend │───► Enedis API                │
│  └─────────┘ └────┬────┘───► RTE API                   │
│                   │                                    │
│         ┌─────────┼─────────┐                          │
│         │         │         │                          │
│  ┌──────▼───┐ ┌───▼────┐ ┌──▼──────┐                   │
│  │PostgreSQL│ │ Valkey │ │ Secret  │                   │
│  └──────────┘ └────────┘ └─────────┘                   │
└────────────────────────────────────────────────────────┘
```

---

## Configuration

### Secrets Enedis (requis)

```yaml
secrets:
  enedis:
    clientId:
      value: "xxx"
      # Ou avec un secret Kubernetes existant :
      # existingSecretRef:
      #   name: "enedis-credentials"
      #   key: "client-id"
    clientSecret:
      value: "xxx"
    environment: "production"  # ou "sandbox"
    redirectUri: ""  # Auto-détecté si vide
```

### Secrets RTE (optionnel)

```yaml
secrets:
  rte:
    enabled: true
    clientId:
      value: "xxx"
    clientSecret:
      value: "xxx"
```

### JWT

```yaml
secrets:
  jwt:
    secretKey:
      value: "minimum-32-characters-secret-key"
    accessTokenExpireDays: 30
```

### PostgreSQL

```yaml
postgres:
  enabled: true
  auth:
    database: myelectricaldata
    username: myelectricaldata
    password: ""  # Requis
    # Ou avec un secret existant :
    # existingSecret: "postgres-credentials"
  persistence:
    enabled: true
    size: 20Gi
    storageClass: ""  # Utilise la default StorageClass
```

### Valkey (Cache)

```yaml
valkey:
  enabled: true
  persistence:
    enabled: true
    size: 5Gi
```

### Ingress

```yaml
ingress:
  enabled: true
  className: "nginx"
  annotations:
    cert-manager.io/cluster-issuer: "letsencrypt-prod"
    nginx.ingress.kubernetes.io/proxy-body-size: "10m"
  hosts:
    - host: myelectricaldata.example.com
      paths:
        - path: /
          pathType: Prefix
          service: frontend
        - path: /api
          pathType: Prefix
          service: backend
        - path: /docs
          pathType: Prefix
          service: backend
        - path: /oauth
          pathType: Prefix
          service: backend
  tls:
    - secretName: myelectricaldata-tls
      hosts:
        - myelectricaldata.example.com
```

### Ressources

```yaml
backend:
  replicaCount: 2
  resources:
    requests:
      cpu: 100m
      memory: 256Mi
    limits:
      cpu: 500m
      memory: 512Mi

frontend:
  replicaCount: 2
  resources:
    requests:
      cpu: 50m
      memory: 64Mi
    limits:
      cpu: 200m
      memory: 128Mi
```

### Autoscaling

```yaml
backend:
  autoscaling:
    enabled: true
    minReplicas: 2
    maxReplicas: 10
    targetCPUUtilizationPercentage: 80

frontend:
  autoscaling:
    enabled: true
    minReplicas: 2
    maxReplicas: 5
    targetCPUUtilizationPercentage: 80
```

### PodDisruptionBudget

```yaml
backend:
  pdb:
    enabled: true
    minAvailable: 1

frontend:
  pdb:
    enabled: true
    minAvailable: 1
```

---

## Commandes utiles

```bash
# Statut de la release
helm status myelectricaldata

# Valeurs actuelles
helm get values myelectricaldata

# Mise à jour avec nouvelles valeurs
helm upgrade myelectricaldata ./myelectricaldata-server -f my-values.yaml

# Rollback
helm rollback myelectricaldata 1

# Historique des révisions
helm history myelectricaldata

# Désinstaller
helm uninstall myelectricaldata

# Logs backend
kubectl logs -l app.kubernetes.io/name=myelectricaldata-backend -f

# Logs frontend
kubectl logs -l app.kubernetes.io/name=myelectricaldata-frontend -f

# Shell dans le pod backend
kubectl exec -it deploy/myelectricaldata-backend -- /bin/bash

# Migrations
kubectl exec -it deploy/myelectricaldata-backend -- alembic upgrade head
```

---

## Dépannage

### Pods en erreur

```bash
# Événements du pod
kubectl describe pod -l app.kubernetes.io/name=myelectricaldata-backend

# Logs détaillés
kubectl logs -l app.kubernetes.io/name=myelectricaldata-backend --previous
```

### Problèmes de secrets

```bash
# Vérifier les secrets créés
kubectl get secrets -l app.kubernetes.io/instance=myelectricaldata

# Décoder un secret
kubectl get secret myelectricaldata-secrets -o jsonpath='{.data.enedis-client-id}' | base64 -d
```

### Ingress non fonctionnel

```bash
# Vérifier l'Ingress
kubectl describe ingress myelectricaldata

# Vérifier les endpoints
kubectl get endpoints -l app.kubernetes.io/instance=myelectricaldata

# Logs Ingress Controller
kubectl logs -n ingress-nginx -l app.kubernetes.io/name=ingress-nginx
```

### PVC en attente

```bash
# Vérifier les PVC
kubectl get pvc -l app.kubernetes.io/instance=myelectricaldata

# Vérifier les événements
kubectl describe pvc -l app.kubernetes.io/instance=myelectricaldata

# Vérifier la StorageClass
kubectl get storageclass
```

### Base de données inaccessible

```bash
# Vérifier le pod PostgreSQL
kubectl get pods -l app.kubernetes.io/name=postgres

# Logs PostgreSQL
kubectl logs -l app.kubernetes.io/name=postgres

# Tester la connexion depuis le backend
kubectl exec -it deploy/myelectricaldata-backend -- python -c "
from sqlalchemy import create_engine
e = create_engine('postgresql://...')
print(e.execute('SELECT 1').fetchone())
"
```

---

## Haute disponibilité

### Configuration recommandée pour la production

```yaml
# my-values-prod.yaml
backend:
  replicaCount: 3
  autoscaling:
    enabled: true
    minReplicas: 3
    maxReplicas: 10
  pdb:
    enabled: true
    minAvailable: 2
  resources:
    requests:
      cpu: 200m
      memory: 512Mi
    limits:
      cpu: 1000m
      memory: 1Gi

frontend:
  replicaCount: 2
  autoscaling:
    enabled: true
    minReplicas: 2
    maxReplicas: 5
  pdb:
    enabled: true
    minAvailable: 1

postgres:
  primary:
    persistence:
      size: 50Gi
  readReplicas:
    replicaCount: 2

valkey:
  replica:
    replicaCount: 2
  sentinel:
    enabled: true
```

### Plusieurs pods backend (MED-174)

Le backend supporte plusieurs pods : le débit vers Enedis (5 appels par 1,25 s) est un seau partagé dans Valkey, alembic et les tâches de fond tournent sous verrou PostgreSQL. À prévoir avant d'augmenter `backend.replicaCount` ou `autoscaling.maxReplicas` :

- Connexions PostgreSQL : chaque PROCESS uvicorn a son pool, donc `backend.replicaCount` x `backend.workers` x (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`), plus une connexion de verrou par process, à garder sous `max_connections` (100 par défaut) avec les autres clients. Au défaut (1 worker, pool 10 + 20) : N pods x 30. 10 pods saturent la base : réduire le pool ou monter `max_connections`. Exemple 2 pods x 3 workers, pool 8 + 14 : 2 x 3 x 22 + 6 = 138, d'où `max_connections` 150 (une marge de 10 pour la supervision et les sauvegardes). Changer `max_connections` relance PostgreSQL (une instance = coupure de la passerelle le temps du redémarrage) : à faire hors rafale.
- Workers (MED-216) : un process Python ne tient qu'un cœur ; `backend.workers` (défaut 1, variable `UVICORN_WORKERS`) lance autant de process uvicorn dans chaque pod, sur la même socket. Relever `backend.resources.limits.cpu` en conséquence (3 workers : limite de 3 cœurs) et fixer le pool par process avec `backend.dbPool.size` / `backend.dbPool.maxOverflow` (vides = défaut de l'application, 10 et 20 ; `maxOverflow: 0` est rendu). Les tâches de fond n'ont toujours qu'UN leader (verrou PostgreSQL), entre tous les process de tous les pods.
- Mise à jour : le défaut de Kubernetes (surge de 25 %) ferait vivre un pod de plus pendant le déploiement ; sur 2 pods, une stratégie `RollingUpdate` avec `maxSurge: 0` et `maxUnavailable: 1` garde 2 pods au plus.
- Ingress : avec plusieurs pods, `nginx.ingress.kubernetes.io/proxy-next-upstream: "error"` et `proxy-next-upstream-tries: "2"` contournent un pod qui s'arrête, sans rejouer une requête sur `timeout` ni un POST.
- Ingress, erreurs de la passerelle (MED-254) : quand le backend n'a plus de pod prêt, ingress-nginx sert sa page HTML « 503 Service Temporarily Unavailable », que le client local ne lit pas comme une réponse de la passerelle. Pour renvoyer à la place un JSON avec `Retry-After`, héberger un petit service de réponse (nginx qui renvoie `{"success":false,"data":null,"error":{"code":"SERVICE_UNAVAILABLE","message":"…"}}` et `Retry-After: 60` sous `/api` et `/docs`, du HTML ailleurs) et l'annoncer à l'Ingress par `nginx.ingress.kubernetes.io/default-backend: <service>` (aucun pod prêt) et `nginx.ingress.kubernetes.io/custom-http-errors: "502,503,504"` (erreurs interceptées, avec les en-têtes `X-Code` et `X-Original-URI`). Le chart ne l'embarque pas, et l'API serveur n'émet jamais 502, 503 ni 504 : l'interception ne masque aucun corps utile. Ne jamais prendre le front comme backend d'erreur (`try_files … /index.html` rendrait un 200 HTML sur `/api`).
- Détail et limites (mode dégradé si Valkey tombe) : [cache](../features/cache.md#plusieurs-pods--seau-partagé-verrous-repli-med-174).

---

## Désinstallation

```bash
# Supprimer la release
helm uninstall myelectricaldata

# Supprimer les PVC (ATTENTION: perte de données)
kubectl delete pvc -l app.kubernetes.io/instance=myelectricaldata

# Supprimer le namespace (si dédié)
kubectl delete namespace myelectricaldata
```
