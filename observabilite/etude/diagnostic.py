"""Trois façons de désigner le composant en cause, de la moins à la plus équipée.

Fonctions pures : elles reçoivent des données déjà lues (voir lecture.py), donc se testent sans cluster.
Chacune renvoie le nom d'un composant, ou None si elle ne voit rien d'anormal.
"""

from collections import Counter, defaultdict
from statistics import median

# Du client vers la base : qui appelle qui. Connaissance donnée aux trois méthodes.
PROFONDEUR = {"commandes": 0, "restaurant-api": 1, "stock": 1, "postgresql": 2}
SEUIL_ERREUR, SEUIL_LENT = 0.05, 0.5


def par_kubernetes(etat: dict) -> str | None:
    """Ce que montrent kubectl get/describe et kubectl logs.

    etat : {"pods_malades": {composant: n}, "sans_pod": [composants], "journaux": {composant: nb d'erreurs}}
    """
    if etat["pods_malades"]:
        return max(etat["pods_malades"], key=etat["pods_malades"].get)
    if etat["sans_pod"]:
        return max(etat["sans_pod"], key=PROFONDEUR.get)
    erreurs = {c: n for c, n in etat["journaux"].items() if n >= 3}
    if (
        erreurs
    ):  # une erreur remonte vers le client : le service le plus profond qui se plaint est le meilleur suspect
        return max(erreurs, key=lambda c: (PROFONDEUR[c], erreurs[c]))
    return None


def par_metriques(m: dict) -> str | None:
    """Prometheus seul. m : {"pods_malades": {...}, "erreurs": {service: taux}, "p95": {service: secondes}}"""
    if m["pods_malades"]:
        return max(m["pods_malades"], key=m["pods_malades"].get)
    for valeurs, seuil in ((m["erreurs"], SEUIL_ERREUR), (m["p95"], SEUIL_LENT)):
        touches = {s: v for s, v in valeurs.items() if v is not None and v > seuil}
        if touches:
            return max(touches, key=lambda s: (PROFONDEUR[s], touches[s]))
    return None


def _temps_propre(trace: list[dict]) -> dict[str, float]:
    """Temps passé dans chaque étape sans compter ses appels (ici successifs, donc sans recouvrement)."""
    enfants = defaultdict(float)
    for e in trace:
        if e["parent"]:
            enfants[e["parent"]] += e["duree"]
    return {e["id"]: max(0.0, e["duree"] - enfants[e["id"]]) for e in trace}


def _responsable(etape: dict, ids_parents: set) -> str:
    """Le composant d'une étape. Un appel qui échoue ou reste sans réponse tracée désigne sa cible."""
    if etape["base"]:
        return "postgresql"
    if etape["genre"] == "client" and etape["cible"] in PROFONDEUR:
        # En erreur alors que rien n'échoue plus bas : la cible n'a pas répondu à temps, ou pas du tout.
        if etape["erreur"] or etape["id"] not in ids_parents:
            return etape["cible"]
    return etape["service"]


def etalon(traces: list[list[dict]]) -> dict[tuple, float]:
    """Temps propre habituel de chaque étape, mesuré avant la panne."""
    vus = defaultdict(list)
    for t in traces:
        propre = _temps_propre(t)
        for e in t:
            vus[(e["service"], e["nom"])].append(propre[e["id"]])
    return {k: median(v) for k, v in vus.items()}


def par_traces(traces: list[list[dict]], reference: dict[tuple, float]) -> dict | None:
    """Vote de toutes les traces en erreur, sinon de toutes les traces lentes."""
    erreurs, lentes = [], []
    for t in traces:
        racine = min(t, key=lambda e: e["debut"])
        if racine["erreur"]:
            erreurs.append(t)
        elif racine["duree"] > SEUIL_LENT:
            lentes.append(t)
    en_erreur = len(erreurs) >= 3  # sans panne, aucune trace n'est en erreur : trois suffisent
    choisies = erreurs if en_erreur else lentes
    if not en_erreur and len(lentes) < max(3, SEUIL_ERREUR * len(traces)):
        return None
    votes, pods = Counter(), Counter()
    for t in choisies:
        par_id = {e["id"]: e for e in t}
        parents = {e["parent"] for e in t if e["parent"]}
        if en_erreur:

            def fond(e):
                n = 0
                while e["parent"] in par_id:
                    e, n = par_id[e["parent"]], n + 1
                return n

            coupable = max((e for e in t if e["erreur"]), key=lambda e: (fond(e), e["debut"]))
        else:
            propre = _temps_propre(t)
            coupable = max(t, key=lambda e: propre[e["id"]] - reference.get((e["service"], e["nom"]), 0.0))
        composant = _responsable(coupable, parents)
        votes[composant] += 1
        if composant == coupable["service"]:
            pods[coupable["pod"]] += 1
    composant, voix = votes.most_common(1)[0]
    pod = pods.most_common(1)[0] if pods else (None, 0)
    return {
        "composant": composant,
        "voix": voix,
        "traces": len(choisies),
        "pod": pod[0] if pod[1] >= 0.9 * len(choisies) else None,
        "exemples": [t[0]["trace"] for t in choisies],
    }
