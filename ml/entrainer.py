"""Entraîne un modèle de temps d'attente et note tout l'essai dans MLflow (le carnet de laboratoire).

Chaque essai enregistre : les paramètres, les métriques (MAE, RMSE, R²), le commit Git, l'empreinte md5 des
données (la même que dans l'étiquette DVC) et le modèle lui-même, prétraitement compris.

Exemples :
    python ml/entrainer.py --modele lineaire_brut      # heure donnée telle quelle (nombre de 11 à 23)
    python ml/entrainer.py --modele lineaire_onehot    # heure découpée en catégories (une colonne par heure)
    python ml/entrainer.py --modele foret              # Random Forest
Le serveur MLflow est lu dans MLFLOW_TRACKING_URI (défaut : http://localhost:5000).
"""
import argparse
import hashlib
import os
import subprocess
from pathlib import Path

import mlflow
import mlflow.sklearn
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

ENTREES = ["heure", "jour", "nb_plats", "commandes_en_cours"]
CIBLE = "attente_minutes"
MODELES = ["lineaire_brut", "lineaire_onehot", "foret"]


def empreinte_md5(chemin: Path) -> str:
    """Même calcul que DVC : permet de relier l'essai à l'étiquette data/commandes.csv.dvc."""
    return hashlib.md5(chemin.read_bytes()).hexdigest()


def commit_git() -> tuple[str, bool]:
    """Commit courant, et s'il y a des modifications non enregistrées (essai alors non reproductible)."""
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    etat = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout
    modifie = bool(etat.strip())
    return commit or "inconnu", modifie


def construire(modele: str, n_arbres: int, profondeur: int | None, seed: int) -> Pipeline:
    """Pipeline = prétraitement + modèle : l'API pourra lui donner les données brutes."""
    une_colonne_par_valeur = OneHotEncoder(handle_unknown="ignore")
    if modele == "lineaire_onehot":
        colonnes_categories = ["heure", "jour"]
        colonnes_nombres = ["nb_plats", "commandes_en_cours"]
    else:
        colonnes_categories = ["jour"]
        colonnes_nombres = ["heure", "nb_plats", "commandes_en_cours"]
    pretraitement = ColumnTransformer(
        [
            ("categories", une_colonne_par_valeur, colonnes_categories),
            ("nombres", "passthrough", colonnes_nombres),
        ]
    )
    if modele == "foret":
        estimateur = RandomForestRegressor(
            n_estimators=n_arbres, max_depth=profondeur, random_state=seed, n_jobs=-1
        )
    else:
        estimateur = LinearRegression()
    return Pipeline([("pretraitement", pretraitement), ("modele", estimateur)])


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--modele", choices=MODELES, default="foret")
    parser.add_argument("--donnees", type=Path, default=Path("data/commandes.csv"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--n-arbres", type=int, default=200, help="forêt : nombre d'arbres")
    parser.add_argument("--profondeur", type=int, default=None, help="forêt : profondeur maximale")
    parser.add_argument("--experience", default="attente-commandes", help="nom de l'expérience MLflow")
    args = parser.parse_args()

    df = pd.read_csv(args.donnees)
    X, y = df[ENTREES], df[CIBLE]
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=args.seed)

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000"))
    mlflow.set_experiment(args.experience)

    commit, modifie = commit_git()
    with mlflow.start_run(run_name=args.modele) as essai:
        # Traçabilité : quel code et quelles données ont produit ce modèle
        mlflow.set_tags(
            {"git_commit": commit, "git_modifie": str(modifie), "donnees_md5": empreinte_md5(args.donnees)}
        )
        mlflow.log_params(
            {
                "modele": args.modele,
                "seed": args.seed,
                "donnees": str(args.donnees),
                "n_train": len(X_train),
                "n_test": len(X_test),
            }
        )
        if args.modele == "foret":
            mlflow.log_params({"n_arbres": args.n_arbres, "profondeur": args.profondeur})

        pipeline = construire(args.modele, args.n_arbres, args.profondeur, args.seed)
        pipeline.fit(X_train, y_train)

        pred_test = pipeline.predict(X_test)
        metriques = {
            "mae": mean_absolute_error(y_test, pred_test),
            "rmse": float(np.sqrt(mean_squared_error(y_test, pred_test))),
            "r2": r2_score(y_test, pred_test),
            # Comparée à la MAE de test, elle révèle le surapprentissage
            "mae_train": mean_absolute_error(y_train, pipeline.predict(X_train)),
        }
        mlflow.log_metrics(metriques)

        # Le modèle et sa signature (colonnes et types attendus), avec un exemple d'entrée.
        # MLflow enregistre au format skops (pas pickle) et n'accepte que des types audités :
        # la structure interne des arbres doit être déclarée de confiance (modèle entraîné ici, par nous).
        types_de_confiance = ["sklearn.tree._tree.Tree"] if args.modele == "foret" else None
        mlflow.sklearn.log_model(
            pipeline,
            name="modele",
            input_example=X_test.head(3),
            skops_trusted_types=types_de_confiance,
        )

        print(f"Essai {essai.info.run_id} ({args.modele})")
        for nom, valeur in metriques.items():
            print(f"  {nom:10s} {valeur:.3f}")
        if modifie:
            print("  ⚠️ code modifié non commité : cet essai ne sera pas exactement reproductible")


if __name__ == "__main__":
    main()
