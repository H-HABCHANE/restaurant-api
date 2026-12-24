# Gardien des environnements de test

Une campagne de tests lancée sur un environnement malade fait perdre du temps : les tests échouent, et rien ne dit si la
faute vient du code ou d'un service arrêté. Le gardien répond à cette question avant, pendant et après la campagne.

```
contrôle (15 sondes) ── sain ─────────────► tests ── réussis ──► code 0
      │ malade                                │ échec
      ▼                                       ▼
réparable ? ── non ──► bloqué, code 2     recontrôle ── sain ──► vrai échec, code 1 (jamais rejoué)
      │ oui                                   │ malade
      ▼                                       ▼
redémarrage ciblé, recontrôle             réparation, puis un seul nouveau passage
(3 essais au plus par service)
```

```bash
docker compose -f gardien/env-test/compose.yml up -d          # passerelle nginx → API, et PostgreSQL
python -m gardien controler                                   # diagnostic seul, ne touche à rien
python -m gardien campagne -- python gardien/campagne/verifier.py
```

Aucune dépendance : bibliothèque standard de Python et commande `docker`. Chaque campagne produit `rapports/rapport.md`
et `rapports/journal.jsonl` (une ligne JSON par événement, prête pour ELK ou OpenSearch).

## Ce qui est contrôlé

| Niveau | Sondes |
|---|---|
| Machine | DNS, charge par cœur, mémoire disponible |
| Conteneur | état, mémoire par rapport à la limite, disque, lignes critiques du journal |
| Service | port TCP, réponse HTTP **et son contenu**, `pg_isready` |

## Règles de remédiation

1. **Réparer la cause, pas la conséquence.** Si l'API est en panne, la passerelle l'est aussi : seule l'API est redémarrée.
2. **Trois essais au plus** par service en 30 minutes, avec une attente croissante. Le compteur est sur disque : relancer le
   gardien ne le remet pas à zéro.
3. **Double autorisation.** Le service doit être dans `environnement.toml` et son conteneur porter l'étiquette
   `gardien.redemarrable=oui`. Sinon le gardien ne touche à rien.
4. **Pas de redémarrage inutile.** Disque plein ou erreur critique dans le journal : un redémarrage ne résoudrait rien et
   effacerait des indices. La campagne est bloquée et une personne est prévenue.
5. **Un vrai échec de test n'est jamais rejoué.** Sinon on cacherait des anomalies.

## Résultat : pannes provoquées

`python -m gardien.pannes` crée des environnements jetables, y provoque une panne et compare la réaction à la règle attendue.

| Situation provoquée | Réaction attendue | Conformes | Durée médiane | Sans gardien |
|---|---|---|---|---|
| Environnement sain | tests réussis | 3/3 | 3,0 s | tests réussis |
| API arrêtée | tests réussis, 1 redémarrage (api) | 3/3 | 14,0 s | tests en échec |
| API figée (port ouvert, aucune réponse) | tests réussis, 1 redémarrage (api) | 3/3 | 16,4 s | tests en échec |
| Base arrêtée | tests réussis, 1 redémarrage (base) | 3/3 | 7,3 s | tests en échec |
| API et passerelle arrêtées | tests réussis, 2 redémarrages (api, passerelle) | 3/3 | 16,1 s | tests en échec |
| API arrêtée pendant les tests | tests réussis, 1 redémarrage (api) | 3/3 | 24,7 s | non mesuré |
| API qui retombe à chaque démarrage | campagne bloquée, 3 redémarrages (api) | 3/3 | 10,9 s | tests en échec |
| Disque de la base plein | campagne bloquée | 3/3 | 2,5 s | tests réussis |
| Erreur critique dans le journal | campagne bloquée | 3/3 | 2,4 s | tests réussis |
| Service sans autorisation de redémarrage | campagne bloquée | 3/3 | 0,7 s | tests en échec |
| Vrai échec de test | vrai échec signalé | 3/3 | 4,8 s | tests en échec |

**33 essais sur 33 suivent la règle** (11 situations, 3 fois chacune), sur un PC à 8 cœurs avec 4 environnements en parallèle.

- Cinq pannes sont réparées sans intervention, campagne comprise, en 7 à 25 secondes (médianes).
- Sans gardien, une API arrêtée et un vrai défaut donnent le même résultat : « tests en échec ».
- Disque presque plein ou erreur critique : sans gardien, la campagne passe et le problème reste invisible.
- Une alerte est bien reçue à chaque réparation, blocage ou échec (30 sur 30), et aucune quand tout va bien.

La CI a trouvé un défaut que le PC ne montrait pas : au premier démarrage, PostgreSQL lance un serveur temporaire qui répond sur
le socket local puis s'arrête. La base semblait prête trop tôt et était redémarrée deux fois. La sonde passe maintenant par TCP,
et les 33 essais ont été refaits après cette correction.

## Alertes

`TEAMS_WEBHOOK_URL` reçoit une carte adaptative Microsoft Teams, lue dans l'environnement et jamais écrite dans le journal.
L'envoi est testé avec un faux récepteur local : **il n'a pas été essayé sur un vrai canal Teams**.

## Limites

- Un seul hôte Docker. Sur Kubernetes, les sondes et le redémarrage passeraient par l'API du cluster.
- La base de test est en mémoire (`tmpfs`) : elle repart vide après un redémarrage. Ne pas appliquer ces règles à une base
  dont les données comptent.
- Les pannes et les règles ont le même auteur : le tableau montre que les règles sont respectées, pas qu'elles couvrent
  toutes les pannes possibles.
- Accéder à Docker revient à être administrateur de la machine : à réserver à un serveur de test.
