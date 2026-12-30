# restaurant-api

API web d'un restaurant (la carte des plats), construite comme un service de production : tests automatisés,
métriques Prometheus, contrôle de santé, intégration continue, puis déploiement sur Kubernetes et sur le cloud.

Elle sert aussi un **modèle de machine learning qui prédit le temps d'attente d'une commande**, avec tout son cycle
de vie MLOps : données versionnées (DVC), essais suivis et registre de modèles (MLflow), porte qualité du modèle en
CI, surveillance de la dérive en production (Prometheus, Grafana) et réentraînement contrôlé.

> Projet final d'un programme DevOps / Cloud. Les labs d'apprentissage sont dans
> [devops-infra-labs](https://github.com/H-HABCHANE/devops-infra-labs).

## Architecture

```
   développeur ──PR──► GitHub ──► GitHub Actions : ruff, pytest → build de l'image → test du conteneur (santé, non-root)
                                        │ après fusion sur main
                                        ▼
                                 Docker Hub : hhabchane/restaurant-api:<SHA du commit>
                                        │
                 ┌──────────────────────┴───────────────────────┐
                 ▼                                              ▼
   Kubernetes (Minikube)                              AWS eu-west-3 (Terraform → Ansible)
   3 replicas, probes, mise à jour                    EC2 : API publique en HTTP
   progressive sans coupure, rollback                 + Prometheus et Grafana, accessibles
                                                        seulement par tunnel SSH
```

## Ce que ce projet démontre

- **Une chaîne de livraison complète** : chaque changement passe par une pull request vérifiée (lint, tests, image
  démarrée et testée comme un vrai service) ; `main` est protégée ; l'image publiée est taguée par le SHA du commit.
- **Un déploiement sans coupure et réversible** : mise à jour progressive (`maxUnavailable: 0`), image inexistante
  contenue sur un seul pod, retour arrière en une commande, Git comme source de vérité (`kubectl diff`).
- **L'infrastructure en code** : serveur, réseau et règles de pare-feu décrits avec Terraform (plan relu avant
  chaque application), configuration idempotente avec Ansible (second passage sans changement), destruction vérifiée.
- **La supervision** : métriques applicatives (trafic, erreurs, latence) exposées par l'API, alertes sur les signaux
  d'or, tableau de bord versionné en JSON.
- **La sécurité par défaut** : conteneur non-root à UID numérique, système de fichiers en lecture seule, aucune
  capacité Linux, secrets hors de Git, SSH limité à une adresse, supervision jamais exposée, identifiants AWS
  temporaires.
- **Un pipeline Jenkins avec scan de sécurité** (`Jenkinsfile`) : lint et tests, image étiquetée par build et
  commit, conteneur testé comme un client (y compris « pas en root »), puis scan Trivy de l'image avec une porte de
  sécurité qui bloque toute faille CRITICAL corrigeable.
- **Le cycle de vie d'un modèle (MLOps)** : données versionnées, essais traçables jusqu'au commit et aux données,
  registre avec alias, porte qualité du modèle en CI, dérive détectée en production et réentraînement contrôlé
  (MAE ramenée de 9,1 à 1,5 min après une dérive simulée).

### Problèmes rencontrés et résolus

| Problème | Cause | Correction |
|---|---|---|
| pods en `CreateContainerConfigError` | `runAsNonRoot` avec un utilisateur déclaré par son nom | UID numérique dans l'image et le Deployment |
| pods prêts au bout de 25 s seulement | limite de 250m CPU au démarrage de Python | readiness, puis `startupProbe` |
| version inexistante déployée | faute de frappe dans le tag | un seul pod touché, `rollout undo` |
| conflit de noms de conteneurs | `container_name` fixe, déjà utilisé ailleurs | noms préfixés par le projet Compose |
| risque de surplus facturé sur le CPU | t3 en mode `unlimited` par défaut, repéré en relisant le plan de destruction | `cpu_credits = "standard"` |
| modèle Random Forest refusé à l'enregistrement | MLflow enregistre au format skops (pas pickle) et refuse les types non audités (`Tree`) | type déclaré de confiance, seulement pour un modèle entraîné par nous |
| un bon modèle (v2) refusé par la porte qualité | la porte jugeait tous les modèles sur les données d'avant la dérive | le monde d'entraînement est retrouvé par le md5 des données ; une fiche qui ment reste refusée |
| CI rouge sur la PR du modèle v2 | deux tests codaient en dur les prédictions de la v1 | les tests vérifient l'API (réponse = modèle), la qualité reste le rôle de la porte |

## Partie MLOps : prédire le temps d'attente

`POST /predire-attente` reçoit une commande (`heure`, `jour`, `nb_plats`, `commandes_en_cours`) et renvoie l'attente
prévue en minutes, avec la version du modèle qui a répondu.

```
 données (DVC) ──► entraînement suivi (MLflow) ──► registre : restaurant-attente @production
                                                        │ export dans modele/ + fiche info.json
                                                        ▼
   PR ──► CI : tests + porte qualité du modèle ──► image Docker (API + modèle) ──► service
                                                                                    │
   réentraînement ◄── alerte (MAE en production) ◄── surveillance de la dérive ◄────┘
   (promu seulement s'il bat le modèle en service, puis nouvelle PR)
```

| Étape | Outil | Ce qui est démontré |
|---|---|---|
| Données | script déterministe (graine fixe) + **DVC** | données reproductibles ; Git ne garde que l'étiquette (md5), le fichier va dans le stockage DVC |
| Entraînement | scikit-learn + **MLflow** | chaque essai garde ses paramètres, métriques, commit Git, md5 des données et le modèle |
| Registre | **MLflow Model Registry** | versions numérotées, alias `production` ; l'export demande l'alias, jamais un numéro, et le modèle arrive en service par PR puis image |
| Service | FastAPI + skops | le modèle validé est copié dans l'image (une image = un modèle) ; entrées validées (422 sinon) ; MLflow absent de l'image |
| Porte qualité | `ml/porte_qualite.py` en CI | refuse un modèle dont la fiche n'est pas conforme ou ment, ou dont la MAE dépasse 1,6 min sur un jeu de référence jamais vu |
| Surveillance | Prometheus + Grafana | distribution des entrées, part hors plage d'entraînement, MAE réelle grâce à la vérité terrain (`POST /attente-reelle`) |
| Réentraînement | `ml/reentrainer.py` | contrôle des données, candidat contre production sur les mêmes commandes récentes, promotion seulement si meilleur |

> Les données sont **synthétiques** (`ml/generer_donnees.py`) : la « vraie loi » est connue, ce qui permet de vérifier
> que chaque résultat est juste, et de simuler une dérive à volonté (`--rush`).

### Résultats

Choix du modèle (1000 commandes de test, plancher théorique de la MAE : 1,5 min, dû au bruit) :

| Modèle | MAE test | MAE entraînement | Diagnostic |
|---|---|---|---|
| régression linéaire, heure brute | 2,36 | 2,35 | sous-apprentissage : une droite ne capte pas les coups de feu |
| **régression linéaire, heure et jour en one-hot** | **1,46** | 1,50 | retenu : même forme que la loi réelle, léger, explicable |
| Random Forest (profondeur illimitée) | 1,70 | 0,73 | surapprentissage : apprend le bruit par cœur |

Dérive simulée en production (la cuisine devient plus lente pendant un rush durable) :

| Situation | MAE en production | Alertes |
|---|---|---|
| service normal, modèle v1 | 1,49 | aucune |
| rush, modèle v1 | **9,08** | dérive des entrées, entrées hors plage, **erreur du modèle (critique)** |
| rush, modèle v2 réentraîné | **1,46** | erreur du modèle éteinte |

Pendant le rush, l'API reste en parfaite santé (signaux d'or au vert) alors que le modèle se trompe de 9 minutes :
seule la surveillance du modèle le voit.

![Alertes du modèle en rouge, alertes de l'API au vert](docs/alertes-derive.png)

### Reproduire

```bash
.venv/bin/pip install -r requirements-ml.txt                  # outils ML (pas dans l'image de l'API)
docker run -d --name mlflow -p 127.0.0.1:5000:5000 -v mlflow_donnees:/mlflow ghcr.io/mlflow/mlflow:v3.18.0 \
  mlflow server --host 0.0.0.0 --port 5000 --backend-store-uri sqlite:////mlflow/mlflow.db \
  --artifacts-destination /mlflow/artifacts
.venv/bin/python ml/generer_donnees.py                         # données (graine 42) ; --rush pour la dérive
.venv/bin/python ml/entrainer.py --modele lineaire_onehot      # essai noté dans MLflow (localhost:5000)
# enregistrer l'essai dans le registre (restaurant-attente) et poser l'alias production, puis :
.venv/bin/python ml/exporter_modele.py                         # @production → modele/ + info.json
.venv/bin/python ml/porte_qualite.py                           # les contrôles de la CI, en local
.venv/bin/python ml/simuler_trafic.py --mode rush              # trafic simulé contre l'API (pile deploy/)
.venv/bin/python ml/reentrainer.py                             # candidat contre production, promotion si meilleur
```

### Limites et pistes

- Les **références de dérive** (moyenne 12,4, plage 0-25) sont écrites en dur : après le passage à la v2, les alertes
  sur les entrées sonnent encore à tort. Elles devraient voyager avec le modèle (statistiques des données
  d'entraînement dans `info.json`, exposées par l'API).
- Le modèle est commité dans `modele/` (84 Ko) car la CI ne peut pas joindre le MLflow local ; en équipe : stockage
  DVC et artefacts MLflow sur S3, identifiants IAM pour la CI.
- L'image passe de 223 Mo à 706 Mo (numpy, scipy, pandas, scikit-learn) ; piste : export ONNX et `onnxruntime`.
- Le choix entre modèles s'est fait sur le jeu de test ; une validation croisée sur l'entraînement serait plus
  rigoureuse (le jeu de référence de la porte qualité, lui, n'a jamais servi à choisir).

## Gardien des environnements de test

[`gardien/`](gardien/README.md) contrôle l'environnement **avant** une campagne de tests, répare ce qui peut l'être par un
redémarrage ciblé et limité, bloque la campagne sinon, puis alerte avec un diagnostic. Vérifié en provoquant de vraies pannes.

## Observabilité des microservices

[`observabilite/`](observabilite/README.md) suit une commande à travers trois services et PostgreSQL sur Kubernetes : traces
(OpenTelemetry, Jaeger), journaux centralisés (Loki), alertes (Prometheus) et tableau de bord (Grafana). Sur 30 pannes
provoquées, une alerte se déclenche dans 28 cas et les traces désignent 28 fois le bon composant, contre 16 avec les
métriques seules.

## Fonctionnalités

| Route | Rôle |
|---|---|
| `GET /health` | contrôle de santé (`{"status": "ok"}`), pour les probes Kubernetes et la supervision |
| `GET /plats` | la carte |
| `GET /plats/{id}` | un plat, ou `404` s'il n'existe pas |
| `GET /metrics` | métriques au format Prometheus |
| `POST /predire-attente` | attente prévue (minutes) et version du modèle ; `422` si une entrée sort du contrat |
| `POST /attente-reelle` | vérité terrain : l'attente constatée, pour mesurer l'erreur réelle du modèle |
| `GET /modele` | fiche du modèle servi : version, essai MLflow, commit, empreinte des données, métriques |
| `GET /docs` | documentation interactive générée par FastAPI |

### Métriques exposées

- `http_requests_total{methode, route, code}` (counter) : trafic et taux d'erreurs.
- `http_request_duration_seconds{route}` (histogram) : latence.
- `entree_commandes_en_cours` (histogram), `entree_hors_plage_total{champ}` (counter) : dérive des entrées.
- `prediction_attente_minutes` (histogram), `predictions_total{version}` (counter) : sorties du modèle.
- `erreur_absolue_minutes` (histogram) : erreur réelle ; MAE en production = `rate(_sum) / rate(_count)`.

Le label `route` contient le **modèle** de route (`/plats/{plat_id}`) et non l'URL réelle (`/plats/1`, `/plats/2`…),
pour éviter l'explosion du nombre de séries dans Prometheus. Un test vérifie ce comportement.

## Lancer en local

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check . && .venv/bin/python -m pytest -v      # qualité et tests
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000  # puis http://localhost:8000/docs
```

## Déployer sur Kubernetes (Minikube)

```bash
minikube start
kubectl apply -f k8s/                                          # namespace, Deployment, Service
kubectl -n restaurant get pods                                 # 3 pods 1/1 Running
kubectl -n restaurant port-forward svc/restaurant-api 8080:80  # dans un terminal séparé
curl localhost:8080/health
```

| Réglage | Pourquoi |
|---|---|
| 3 replicas, `maxUnavailable: 0`, `maxSurge: 1` | mise à jour progressive sans coupure : un pod neuf à la fois, un ancien retiré seulement quand le neuf est prêt |
| image taguée par le **SHA du commit** | on sait exactement quelle version tourne, et on peut revenir à une version précise |
| `readinessProbe` sur `/health` | un pod qui démarre ne reçoit aucun client tant qu'il n'est pas prêt |
| `livenessProbe` sur `/health`, plus tolérante | un pod bloqué est redémarré, sans tuer un pod simplement lent à démarrer |
| `requests` / `limits` | ressources réservées pour le placement, plafond pour protéger le nœud |
| `runAsNonRoot` + UID numérique `10001`, disque en lecture seule, aucune capacité Linux | si l'appli est compromise, l'attaquant n'a ni root, ni écriture, ni privilège |

Deux problèmes rencontrés et corrigés au premier déploiement :

- `CreateContainerConfigError` : avec `runAsNonRoot`, une image déclarant un utilisateur par son **nom** (`USER appli`)
  est refusée, car Kubernetes ne peut pas vérifier que ce n'est pas root ; l'UID est désormais donné en nombre, dans
  le Deployment et dans l'image (`USER 10001:10001`).
- démarrage d'environ 25 s sous la limite de 250m CPU : la readiness a empêché tout trafic vers les pods pas encore
  prêts, puis une `startupProbe` a été ajoutée.

### Mises à jour et retour arrière

```bash
# nouvelle version : changer le tag (SHA publié par la CI) dans k8s/deployment.yaml, puis
kubectl apply -f k8s/ && kubectl -n restaurant rollout status deployment/restaurant-api --timeout=120s
kubectl -n restaurant rollout history deployment/restaurant-api
kubectl -n restaurant rollout undo deployment/restaurant-api        # retour à la révision précédente
kubectl diff -f k8s/                                                 # le cluster correspond-il au dépôt ?
```

Scénarios testés :

- **pod supprimé** : recréé aussitôt par le Deployment ; le Service ne route que vers les pods prêts, aucune erreur.
- **démarrage lent** : une `startupProbe` (jusqu'à 60 s) protège le pod de la liveness pendant le démarrage.
- **image inexistante** déployée par erreur : un seul pod en `ImagePullBackOff`, les trois anciens continuent de servir
  (`maxUnavailable: 0`) ; `rollout undo` rétablit la version précédente en quelques secondes, puis la correction passe
  par Git, qui reste la source de vérité.

### Déployer avec Helm

Le chart `helm/restaurant-api` reprend les réglages de `k8s/` et les rend configurables par environnement :
une seule commande installe ou met à jour, Helm garde l'historique des versions et revient en arrière.

```bash
helm upgrade --install restaurant-api helm/restaurant-api -n restaurant-helm --create-namespace \
  --set image.tag=<SHA du commit> --wait                  # installer ou mettre à jour
helm test restaurant-api -n restaurant-helm                # un pod client appelle /health via le Service
helm history restaurant-api -n restaurant-helm             # versions déployées
helm rollback restaurant-api -n restaurant-helm --wait     # retour à la version précédente
# production : plus de copies et de ressources
helm upgrade --install restaurant-api helm/restaurant-api -f helm/restaurant-api/values-prod.yaml ...
```

| Choix | Pourquoi |
|---|---|
| `image.tag` vide = `appVersion` du chart, **`latest` refusé** (`fail` dans le template, vérifié en CI) | chaque déploiement reste traçable jusqu'à son commit |
| `values-prod.yaml` | mêmes templates, valeurs différentes par environnement |
| `preStop` de 5 s avant l'arrêt d'un pod | le Service a le temps de retirer le pod avant qu'il ne s'arrête |
| test Helm (`templates/tests/`) | vérifie le chemin Service → pod après chaque déploiement |
| annotations `prometheus.io/*` | Prometheus peut découvrir et collecter `/metrics` |
| job `helm` dans la CI | lint (défaut et production), rendu, refus de `latest` à chaque pull request |

Testé sur Minikube (Kubernetes 1.37, Helm 4.3) ; deux problèmes trouvés et corrigés :

- **`OOMKilled` en boucle** à l'installation : depuis l'ajout du modèle ML, l'API occupe environ 160 Mi, au-dessus de la
  limite de 128 Mi reprise de `k8s/`. Mémoire mesurée, puis limites relevées (192 Mi réservés, 384 Mi au maximum).
- **4 requêtes en échec sur 600** pendant une mise à jour, mesurées par un pod client qui appelle le Service en continu
  (`kubectl port-forward` ne convient pas : il reste attaché à un pod et tombe avec lui). Cause : Kubernetes retire le
  pod du Service et l'arrête en même temps. Avec un `preStop` de 5 s : **0 échec sur 700 requêtes** pendant une mise à
  jour suivie d'un retour arrière.

## Pile de production : API et supervision

`deploy/` décrit, avec Docker Compose, le service tel qu'il tourne sur un serveur : l'API et sa supervision.
Le même fichier sert en local et sur le serveur ; seules les variables du fichier `.env` changent.

```bash
cd deploy
cp .env.exemple .env && chmod 600 .env    # puis définir GRAFANA_MOT_DE_PASSE (obligatoire)
docker compose up -d
```

| Service | Accès | Rôle |
|---|---|---|
| `api` | `127.0.0.1:8000` (port 80 sur le serveur) | l'image publiée par la CI, taguée par SHA ; lecture seule, aucune capacité Linux |
| `prometheus` | `127.0.0.1:9090` uniquement | relève `/metrics` toutes les 15 s, évalue les alertes |
| `grafana` | `127.0.0.1:3000` uniquement | tableau de bord « signaux d'or », chargé depuis un fichier JSON versionné |

Alertes (`deploy/alertes.yml`) : API indisponible depuis 1 min, plus de 5 % de réponses 5xx, latence p95 au-delà de
500 ms. Les 404 (erreurs du client) restent visibles dans le trafic mais ne déclenchent pas d'alerte.
Prometheus et Grafana ne sont jamais exposés publiquement : sur le serveur, on y accède par un tunnel SSH.

## Déploiement sur AWS : Terraform puis Ansible

```
Internet ──HTTP 80──► EC2 t3.micro (Ubuntu 24.04, eu-west-3)
                        ├─ api         ← image publiée par la CI (tag = SHA)
                        ├─ prometheus  ← 127.0.0.1:9090 seulement
                        └─ grafana     ← 127.0.0.1:3000 seulement
PC ──SSH 22 (une seule IP /32)──► tunnel vers Grafana et Prometheus
```

`infra/terraform` crée le réseau (VPC, sous-réseau public, passerelle), le groupe de sécurité (HTTP public, SSH depuis
une seule adresse) et l'instance (disque chiffré, IMDSv2), puis écrit l'inventaire Ansible. `infra/ansible` installe
Docker et lance la pile de `deploy/`.

```bash
aws login --remote --region eu-west-3                 # identifiants temporaires, utilisateur IAM
cd infra/terraform
terraform init
terraform plan -var "mon_ip=$(curl -s https://checkip.amazonaws.com)/32" -out=projet.tfplan
terraform apply projet.tfplan

cd ../ansible
set -a && . ../../deploy/.env && set +a               # le mot de passe Grafana vient de l'environnement
ansible-playbook site.yml                             # 2e passage : changed=0
curl http://<ip_publique>/health

# supervision, sans ouvrir aucun port : sortie « tunnel_supervision » de Terraform
ssh -i ~/.ssh/cle-ansible -N -L 3001:localhost:3000 -L 9091:localhost:9090 ubuntu@<ip_publique>

cd ../terraform && terraform plan -destroy -var "mon_ip=..." -out=destroy.tfplan && terraform apply destroy.tfplan
```

Points d'attention traités dans le playbook :

- attente de la fin de `cloud-init` avant `apt` (sinon conflit de verrou sur une instance neuve) ;
- copie des fichiers de `deploy/` par liste explicite, pour ne jamais envoyer un `.env` local ;
- `.env` du serveur généré par modèle, lisible par root seulement, jamais affiché (`no_log`) ;
- conteneurs recréés quand une configuration change (un fichier monté seul n'est pas relu après remplacement) ;
- vérification finale de `/health` depuis le serveur ; second passage sans aucun changement.

## Pipeline Jenkins et scan de sécurité

Le même contrôle qualité que la CI GitHub Actions tourne aussi sur un Jenkins auto-hébergé (comme dans les
environnements où le code ne sort pas des locaux), avec en plus un **scan de vulnérabilités de l'image**.

```
Checkout → Qualité (ruff, pytest) → Build de l'image → Test du conteneur → Scan de sécurité (Trivy) → nettoyage
```

| Étape | Contrôle |
|---|---|
| Qualité | `ruff` et `pytest` dans un conteneur `python:3.14-slim` |
| Build | image `restaurant-api:build-N`, commit Git en étiquette (`git-commit`) : traçabilité |
| Test du conteneur | état `healthy`, `/health`, `/plats`, 404, `/metrics`, et UID différent de 0 (pas en root) |
| Scan Trivy | rapport HIGH et CRITICAL archivé avec le build ; **le build échoue s'il reste une faille CRITICAL qui a un correctif** (`--ignore-unfixed --exit-code 1`) |
| Après le build | conteneur de test supprimé, même en cas d'échec |

Résultat du premier scan : 0 faille CRITICAL ; 62 failles HIGH, dont 57 dans le système Debian de l'image de base et
5 dans des paquets Python. Les failles viennent donc surtout de l'image de base, pas du code de l'application.

Jenkins lui-même tourne dans Docker : image officielle + client `docker`, plugins installés « as code » par
`jenkins-plugin-cli` (liste versionnée), utilisateur non-root ajouté au seul groupe du socket Docker. Monter ce socket
donne l'équivalent d'un accès root à la machine : acceptable sur un poste de test, à remplacer en production par des
agents isolés.

## Structure

```
app/main.py            l'API (routes + middleware de mesure)
tests/test_main.py     tests pytest (TestClient, sans serveur)
requirements.txt       dépendances d'exécution, versions épinglées
requirements-dev.txt   + outils de développement (pytest, httpx2, ruff)
pyproject.toml         réglages de ruff et pytest
Dockerfile             image multi-étapes, utilisateur sans privilèges, HEALTHCHECK
Jenkinsfile            pipeline Jenkins : qualité → image → test du conteneur → scan Trivy (porte CRITICAL)
.github/workflows/     CI : qualité (ruff, pytest), chart Helm → image → publication sur Docker Hub (tag = SHA)
k8s/                   manifestes Kubernetes : namespace, Deployment, Service
helm/restaurant-api/   chart Helm : valeurs par environnement, test de la release, latest refusé
infra/terraform/       serveur AWS (réseau, sécurité, instance) et inventaire Ansible généré
infra/ansible/         installation de Docker et lancement de la pile sur le serveur
deploy/                pile Docker Compose : API, Prometheus, alertes, Grafana (tableau de bord en JSON)
ml/                    génération des données, entraînement, export, porte qualité, simulation, réentraînement
modele/                modèle @production exporté du registre MLflow + info.json (traçabilité)
data/*.dvc             étiquettes DVC des données (les CSV restent hors de Git)
requirements-ml.txt    outils ML (numpy, pandas, scikit-learn, MLflow, DVC), hors de l'image
```

## Feuille de route

- [x] API FastAPI, `/health`, `/metrics`, tests
- [x] Image Docker et pipeline GitHub Actions (lint, tests, build, publication)
- [x] Déploiement Kubernetes (Minikube) : 3 replicas, Service, probes, mise à jour et retour arrière
- [x] Chart Helm : valeurs par environnement, `helm test`, mise à jour sans échec mesurée, rollback
- [x] Infrastructure as Code : Terraform (serveur) + Ansible (configuration)
- [x] Supervision : Prometheus, Grafana, alertes
- [x] Pipeline Jenkins avec scan de vulnérabilités de l'image (Trivy) et porte de sécurité
- [x] MLOps : données DVC, essais et registre MLflow, modèle servi par l'API, porte qualité du modèle en CI
- [x] Surveillance de la dérive (entrées et MAE réelle) et réentraînement avec promotion contrôlée
- [ ] Pistes : réduire les failles HIGH (mise à jour des dépendances, image de base plus petite), analyse du code
  (SonarQube), HTTPS (reverse proxy et certificat), Alertmanager vers une messagerie, déploiement continu depuis la CI,
  state Terraform distant (S3 avec verrouillage), références de dérive portées par le modèle, stockage DVC et
  MLflow sur S3
