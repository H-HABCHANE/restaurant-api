"""Génère des commandes fictives du restaurant et leur temps d'attente (données synthétiques).

La « vraie loi » ci-dessous est cachée au modèle : il devra la retrouver à partir des exemples.
Graine fixe : relancer le script donne exactement les mêmes données (reproductibilité).

Exemples :
    python ml/generer_donnees.py                       # données normales -> data/commandes.csv
    python ml/generer_donnees.py --rush --sortie data/commandes_rush.csv   # période de rush (dérive)
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def generer(n: int, seed: int, rush: bool = False) -> pd.DataFrame:
    rng = np.random.default_rng(seed)

    heure = rng.integers(11, 24, n)  # de 11 h à 23 h
    jour = rng.choice(JOURS, n)
    nb_plats = rng.integers(1, 9, n)  # de 1 à 8 plats
    if rush:
        # Dérive des données : la cuisine est beaucoup plus chargée que d'habitude
        commandes_en_cours = rng.integers(10, 36, n)
    else:
        commandes_en_cours = rng.integers(0, 26, n)

    coup_de_feu = ((heure >= 12) & (heure < 14)) | ((heure >= 19) & (heure < 21))
    week_end = np.isin(jour, ["vendredi", "samedi"])
    # Dérive du concept : en rush, chaque commande en cours ralentit plus la cuisine
    par_commande = 1.2 if rush else 0.8

    attente = (
        8.0
        + 1.5 * nb_plats
        + par_commande * commandes_en_cours
        + 5.0 * coup_de_feu
        + 3.0 * week_end
        + rng.uniform(-3.0, 3.0, n)  # le hasard du service : bruit uniforme de ±3 min
    )

    return pd.DataFrame(
        {
            "heure": heure,
            "jour": jour,
            "nb_plats": nb_plats,
            "commandes_en_cours": commandes_en_cours,
            "attente_minutes": attente.round(1),
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--n", type=int, default=5000, help="nombre de commandes (défaut : 5000)")
    parser.add_argument("--seed", type=int, default=42, help="graine aléatoire (défaut : 42)")
    parser.add_argument("--rush", action="store_true", help="simuler une période de rush (dérive)")
    parser.add_argument("--sortie", type=Path, default=Path("data/commandes.csv"), help="fichier CSV produit")
    args = parser.parse_args()

    df = generer(args.n, args.seed, args.rush)
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.sortie, index=False)
    print(f"{len(df)} commandes écrites dans {args.sortie}")
    print(df.describe().round(1))


if __name__ == "__main__":
    main()
