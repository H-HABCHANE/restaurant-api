# Observabilité de microservices sur Kubernetes

Quand une commande échoue, quel service est en cause ? Ce module ajoute à restaurant-api des **traces**, des **journaux
centralisés**, des **alertes** et un tableau de bord, puis vérifie leur utilité en provoquant de vraies pannes.

```
 clients ──► commandes ──► restaurant-api
                 └───────► stock ──► PostgreSQL

 traces (OpenTelemetry) ──► collecteur ──► Jaeger
 journaux des pods      ──► collecteur ──► Loki ──────┐
 métriques et état des pods ──► Prometheus ──► alertes ├──► Grafana
                                                      ┘
```

- Chaque ligne de journal porte le `trace_id` : depuis Grafana, un clic ouvre la trace dans Jaeger.
- Quatre alertes : service en erreur, service lent, pod qui ne démarre pas, mémoire dépassée.
- Dans l'image de restaurant-api, les traces sont **coupées par défaut** (`OTEL_EXPORTER_OTLP_ENDPOINT` les active).

![Tableau de bord pendant l'étude](../docs/observabilite-tableau.png)

Une table verrouillée dans PostgreSQL : le client voit une erreur de `commandes`, la trace montre la requête `UPDATE`
arrêtée après 1,5 s.

![Trace d'une commande refusée](../docs/observabilite-trace.png)

## Étude : 33 essais, 10 pannes et des témoins

Chaque essai repart d'un espace Kubernetes neuf, sous un trafic de 4 commandes par seconde. Trois diagnostics
automatiques désignent un composant à partir des mêmes instants :

- **kubectl** : état des pods, services sans pod, erreurs dans les journaux (y compris le composant cité dans le message) ;
- **métriques** : Prometheus seul ;
- **+ traces** : Jaeger d'abord, métriques sinon.

Les règles ont été réglées sur l'essai 0 (`etude/reglage.json`), puis figées dans un commit **avant** les essais 1 à 3
(`etude/resultats.json`), dont l'intensité des pannes change.

| Situation | Cause réelle | État Kubernetes | Alerte | kubectl | Métriques | + traces |
|---|---|---|---|---|---|---|
| `api_image_absente` | restaurant-api | 4 s (3/3) | 7 s (3/3) | 3/3 | 3/3 | 3/3 |
| `api_sans_cpu` | restaurant-api | 29 s (1/3) | 20 s (3/3) | 3/3 | 0/3 | 3/3 |
| `base_arretee` | postgresql | 0 s (3/3) | 16 s (3/3) | 3/3 | 0/3 | 3/3 |
| `base_verrouillee` | postgresql | rien | 13 s (3/3) | 3/3 | 0/3 | 3/3 |
| `commandes_en_erreur` | commandes | rien | 17 s (3/3) | 3/3 | 3/3 | 3/3 |
| `commandes_mal_reglees` | commandes | 7 s (3/3) | 16 s (3/3) | 3/3 | 3/3 | 3/3 |
| `stock_lent` | stock | rien | 20 s (3/3) | 0/3 | 3/3 | 3/3 |
| `stock_mal_relie` | stock | 0 s (3/3) | 40 s (3/3) | 3/3 | 0/3 | 3/3 |
| `stock_memoire` | stock | 4 s (3/3) | 7 s (3/3) | 3/3 | 3/3 | 3/3 |
| `stock_un_pod_en_erreur` | stock | rien | 17 s (1/3) | 3/3 | 1/3 | 1/3 |
| `temoin` | aucune | rien | rien | 3/3 | 3/3 | 3/3 |

*Délais : médiane des essais détectés, et leur nombre. Trois dernières colonnes : bon composant désigné.*

**Ce que montrent les 30 pannes**

- **Détection** : une alerte se déclenche dans 28 cas (médiane 16 s, maximum 46 s). L'état des pods seul n'en montre que
  16 : une lenteur, un verrou ou un code d'erreur laissent tous les pods « Running ». Quand il voit la panne, il est en
  revanche plus rapide (médiane 4 s). Aucune fausse alerte sur les 3 témoins, ce qui est peu pour conclure.
- **Diagnostic** : 28 bons composants avec les traces, 16 avec les métriques seules, qui s'arrêtent au service visible et
  ne remontent ni à la base, ni à un service injoignable.
- **De bons journaux suffisent souvent** : kubectl trouve 27 cas sur 30, car les messages nomment le service en échec.
  Il ne voit pas la lenteur (0 sur 3), et il faut que quelqu'un pense à regarder.
- **Les deux ratés** : un seul pod sur deux en erreur. Il n'a produit que 6 et 18 erreurs, puis plus rien, et le taux est
  resté sous le seuil. Explication probable, non vérifiée : la connexion est fermée après l'erreur et la suivante part
  vers le pod sain. Piste : une alerte sur le nombre d'erreurs par pod, en plus du taux par service.

### Défauts trouvés en route

| Défaut | Correction |
|---|---|
| L'alerte s'éteignait entre deux redémarrages en boucle | regarder le pire état sur une minute (`max_over_time`) |
| Un délai dépassé était attribué à l'appelant | l'appel en erreur désigne sa cible |
| L'ouverture de connexion et le COMMIT n'apparaissaient pas dans les traces | deux étapes ajoutées à la main |
| Le greffon Jaeger de Grafana 13.2 reçoit une erreur 404 de Jaeger 2.23 | lien direct du journal vers l'interface de Jaeger |

### Limites

- Un seul nœud Minikube sur un PC portable, trafic simulé, une copie de chaque outil, données perdues à l'arrêt.
- Pannes choisies et règles écrites par la même personne : ces scores ne valent pas pour des pannes inconnues.
- Les appels sont successifs. Avec des appels parallèles, le calcul du temps propre serait à revoir.
- Toutes les traces sont gardées ; en production, il faudrait en échantillonner une partie.
- Alertes visibles dans Prometheus et Grafana, sans envoi de message (pas d'Alertmanager).
- Le point `/_panne` n'existe que dans les services de démonstration et reste fermé sans `PANNES_ACTIVES=1`.

## Reproduire

```bash
minikube start -p observabilite --cpus=6 --memory=6g
docker build -t restaurant-api:etude .
docker build -t restaurant-services:etude -f observabilite/services/Dockerfile .
minikube -p observabilite image load restaurant-api:etude restaurant-services:etude
kubectl apply -k observabilite/k8s/supervision
kubectl create ns demo && kubectl -n demo apply -k observabilite/k8s/services
kubectl -n supervision port-forward svc/grafana 3000:3000      # tableau de bord
kubectl -n supervision port-forward svc/jaeger 16686:16686     # traces

kubectl --context observabilite proxy --port=18001 &           # l'étude lit les outils par ce chemin
python -m observabilite.etude.mesurer --essais 1 2 3 --espaces exp-1 exp-2 exp-3 --sortie resultats.json   # 25 min
python -m observabilite.etude.resume resultats.json
```
