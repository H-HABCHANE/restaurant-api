"""Simule le service : les clients demandent une prédiction, puis la caisse envoie l'attente réelle.

    python ml/simuler_trafic.py                 # service normal (comme à l'entraînement)
    python ml/simuler_trafic.py --mode rush     # rush : plus de commandes ET cuisine plus lente (dérive)
Les attentes « réelles » viennent de la vraie loi (ml/generer_donnees.py), avec ou sans dérive.
"""

import argparse
import json
import time
import urllib.request

from generer_donnees import generer

ENTREES = ["heure", "jour", "nb_plats", "commandes_en_cours"]


def envoyer(url: str, corps: dict) -> dict:
    requete = urllib.request.Request(
        url, data=json.dumps(corps).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(requete, timeout=5) as reponse:
        return json.loads(reponse.read())


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--mode", choices=["normal", "rush"], default="normal")
    parser.add_argument("--n", type=int, default=1200, help="nombre de commandes (défaut : 1200)")
    parser.add_argument("--pause", type=float, default=0.15, help="secondes entre deux commandes")
    parser.add_argument("--url", default="http://localhost:8000")
    args = parser.parse_args()

    # Graines différentes de l'entraînement (42) et de la porte qualité (2026) : des clients nouveaux
    commandes = generer(n=args.n, seed=7 if args.mode == "normal" else 8, rush=args.mode == "rush")
    erreurs = []
    for i, ligne in enumerate(commandes.to_dict("records"), start=1):
        commande = {cle: (str(ligne[cle]) if cle == "jour" else int(ligne[cle])) for cle in ENTREES}
        envoyer(f"{args.url}/predire-attente", commande)
        retour = envoyer(
            f"{args.url}/attente-reelle",
            {**commande, "attente_reelle_minutes": float(ligne["attente_minutes"])},
        )
        erreurs.append(retour["erreur_minutes"])
        if i % 100 == 0:
            mae_recente = sum(erreurs[-100:]) / 100
            print(f"{i}/{args.n} commandes ({args.mode}) : MAE des 100 dernières = {mae_recente:.2f} min")
        time.sleep(args.pause)

    print(f"Terminé : MAE sur {len(erreurs)} commandes = {sum(erreurs) / len(erreurs):.2f} min")


if __name__ == "__main__":
    main()
