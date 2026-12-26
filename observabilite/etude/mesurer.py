"""Provoque chaque panne plusieurs fois et compare trois diagnostics sur les mêmes instants.

kubectl --context observabilite proxy --port=18001 &
python -m observabilite.etude.mesurer --essais 1 2 3 --espaces exp-1 exp-2 exp-3 --sortie resultats.json
"""

import argparse
import json
import queue
import random
import threading
import time
from pathlib import Path

from . import diagnostic, lecture
from .pannes import PANNES

SERVICES = Path(__file__).resolve().parent.parent / "k8s" / "services"
DELAI, PAS = 90, 3  # on cherche une anomalie pendant 90 s, toutes les 3 s
RECUL = 25  # puis on laisse 25 s de données aux trois diagnostics


def remettre_a_neuf(espace: str):
    """Recrée l'espace : aucun essai n'hérite de la panne précédente."""
    lecture.kubectl("delete", "ns", espace, "--ignore-not-found", "--wait=true")
    lecture.kubectl("create", "ns", espace)
    lecture.kubectl("-n", espace, "apply", "-k", str(SERVICES))
    for d in (*lecture.COMPOSANTS, "trafic"):
        lecture.kubectl("-n", espace, "rollout", "status", f"deploy/{d}", "--timeout=150s")
    limite = time.time() + 120
    calme = 0
    while calme < 3:  # 45 s de calme : les fenêtres de 30 s des alertes ne voient plus le démarrage
        if time.time() > limite:
            raise RuntimeError(f"{espace} : pas d'état stable")
        time.sleep(15)
        calme = 0 if lecture.alertes(espace) else calme + 1


def essayer(espace: str, nom: str, essai: int) -> dict:
    remettre_a_neuf(espace)
    t0 = time.time()
    reference = diagnostic.etalon(lecture.traces(espace, t0 - 40, t0))
    cause, provoquer = PANNES[nom]
    vises = provoquer(espace, essai)
    vu = {"kubernetes": None, "supervision": None}
    while time.time() - t0 < DELAI and None in vu.values():
        if vu["kubernetes"] is None:
            e = lecture.etat_kubernetes(espace, t0, journaux=False)
            if e["pods_malades"] or e["sans_pod"]:
                vu["kubernetes"] = round(time.time() - t0, 1)
        if vu["supervision"] is None and lecture.alertes(espace):
            vu["supervision"] = round(time.time() - t0, 1)
            limite_k8s = time.time() + 30
        if vu["supervision"] and time.time() > limite_k8s:
            break
        time.sleep(PAS)
    noms = lecture.alertes(espace)
    debut = max(t0, time.time() - RECUL - 5)
    time.sleep(max(0.0, t0 + RECUL - time.time()))
    fin = time.time()
    etat, m = lecture.etat_kubernetes(espace, t0), lecture.metriques(espace)
    time.sleep(3)  # les dernières traces arrivent
    tr = lecture.traces(espace, debut, fin)
    par_tr = diagnostic.par_traces(tr, reference)
    r = {
        "panne": nom,
        "essai": essai,
        "cause": cause,
        "detection_s": vu,
        "alertes": noms,
        "etat": etat,
        "metriques": m,
        "traces": par_tr and {k: v for k, v in par_tr.items() if k != "exemples"},
        "pod_vise": vises[0] if isinstance(vises, list) and len(vises) == 1 else None,
        "nb_traces": len(tr),
        "diagnostic": {
            "kubernetes": diagnostic.par_kubernetes(etat),
            "metriques": diagnostic.par_metriques(m),
            "complet": par_tr["composant"] if par_tr else diagnostic.par_metriques(m),
        },
    }
    if par_tr:
        lus = par_tr["exemples"][:10]
        r["journaux_relies"] = [sum(bool(lecture.journaux_de(espace, i, t0)) for i in lus), len(lus)]
    return r


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--essais", type=int, nargs="+", default=[1])
    a.add_argument("--espaces", nargs="+", default=["exp-1"])
    a.add_argument("--pannes", nargs="+", default=list(PANNES))
    a.add_argument("--sortie", type=Path, required=True)
    a = a.parse_args()
    faits = json.loads(a.sortie.read_text()) if a.sortie.exists() else []
    deja = {(r["panne"], r["essai"]) for r in faits}
    taches = [(p, n) for n in a.essais for p in a.pannes if (p, n) not in deja]
    random.Random(7).shuffle(taches)
    file, cle = queue.Queue(), threading.Lock()
    for t in taches:
        file.put(t)

    def ouvrier(espace):
        while True:
            try:
                nom, n = file.get_nowait()
            except queue.Empty:
                return
            try:
                r = essayer(espace, nom, n)
            except Exception as e:  # un essai raté est noté, jamais caché
                r = {"panne": nom, "essai": n, "echec": repr(e)}
            with cle:
                faits.append(r)
                a.sortie.write_text(json.dumps(faits, ensure_ascii=False, indent=1))
                print(
                    nom,
                    n,
                    r.get("cause"),
                    r.get("detection_s"),
                    r.get("diagnostic"),
                    r.get("echec", ""),
                    flush=True,
                )

    fils = [threading.Thread(target=ouvrier, args=(e,)) for e in a.espaces]
    for i, f in enumerate(fils):
        f.start()
        time.sleep(0 if i == len(fils) - 1 else 10)
    for f in fils:
        f.join()


if __name__ == "__main__":
    main()
