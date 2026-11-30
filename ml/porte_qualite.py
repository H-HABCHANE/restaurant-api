"""Porte qualité du modèle : la CI refuse un modèle commité qui n'est pas conforme ou pas assez bon.

Contrôles sur le modèle réellement présent dans modele/ (sans MLflow ni DVC : données régénérées
de façon déterministe grâce aux graines) :
  0. monde retrouvé : les données d'entraînement sont reconnues par leur md5 (normal ou rush) ;
  1. fiche conforme : alias production, entraîné sur du code commité ;
  2. fiche honnête : la MAE recalculée sur le test de l'entraînement = celle notée dans info.json ;
  3. qualité : MAE ≤ seuil sur un jeu de référence neuf (autre graine) DU MÊME MONDE, jamais vu.
Un md5 inconnu = refus (on ne juge pas un modèle dont on ne sait pas reproduire les données).
Code de sortie 1 si un contrôle échoue : le job CI passe au rouge.
    python ml/porte_qualite.py [--seuil 1.6] [--dossier modele]
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import skops.io as sio
from generer_donnees import generer
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import train_test_split

ENTREES = ["heure", "jour", "nb_plats", "commandes_en_cours"]
CIBLE = "attente_minutes"
GRAINE_ENTRAINEMENT = 42  # mêmes données et même découpage qu'à l'entraînement
GRAINE_REFERENCE = 2026  # jeu de référence : jamais utilisé pour entraîner ni pour choisir un modèle
TOLERANCE_FICHE = 0.01


def retrouver_monde(md5: str):
    """Régénère chaque monde connu ; garde celui dont l'empreinte = donnees_md5 (même calcul que DVC)."""
    for rush in (False, True):
        donnees = generer(n=5000, seed=GRAINE_ENTRAINEMENT, rush=rush)
        if hashlib.md5(donnees.to_csv(index=False).encode()).hexdigest() == md5:
            return rush, donnees
    return None, None


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--seuil", type=float, default=1.6, help="MAE maximale acceptée (minutes)")
    parser.add_argument("--dossier", type=Path, default=Path("modele"))
    args = parser.parse_args()

    modele = sio.load(args.dossier / "model.skops")
    fiche = json.loads((args.dossier / "info.json").read_text())
    resultats = []

    # 0. Monde retrouvé grâce à l'empreinte des données d'entraînement
    rush, donnees = retrouver_monde(fiche.get("donnees_md5", ""))
    monde = {None: "inconnu", False: "normal", True: "rush"}[rush]
    resultats.append(("monde retrouvé par le md5 des données", rush is not None, monde))
    if rush is None:
        return afficher(fiche, resultats)

    # 1. Fiche conforme
    conforme = fiche.get("alias") == "production" and fiche.get("git_modifie") == "False"
    resultats.append(("fiche conforme (production, code commité)", conforme, ""))

    # 2. Fiche honnête : mêmes données et même découpage qu'à l'entraînement
    _, X_test, _, y_test = train_test_split(
        donnees[ENTREES], donnees[CIBLE], test_size=0.2, random_state=GRAINE_ENTRAINEMENT
    )
    mae_recalculee = mean_absolute_error(y_test, modele.predict(X_test))
    mae_fiche = fiche["metriques"]["mae"]
    honnete = abs(mae_recalculee - mae_fiche) <= TOLERANCE_FICHE
    detail = f"{mae_recalculee:.3f} / {mae_fiche:.3f}"
    resultats.append(("fiche honnête (MAE recalculée = MAE notée)", honnete, detail))

    # 3. Qualité sur un jeu de référence neuf, du même monde
    reference = generer(n=2000, seed=GRAINE_REFERENCE, rush=rush)
    mae_reference = mean_absolute_error(reference[CIBLE], modele.predict(reference[ENTREES]))
    assez_bon = mae_reference <= args.seuil
    resultats.append((f"qualité (MAE référence ≤ {args.seuil})", assez_bon, f"{mae_reference:.3f}"))

    return afficher(fiche, resultats)


def afficher(fiche: dict, resultats: list) -> int:
    print(f"Porte qualité — {fiche['nom']} version {fiche['version']} ({fiche['modele']})")
    for nom, ok, detail in resultats:
        print(f"  {'✅' if ok else '❌'} {nom:45s} {detail}")

    if all(ok for _, ok, _ in resultats):
        print("Modèle accepté.")
        return 0
    print("Modèle REFUSÉ : la porte qualité bloque ce changement.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
