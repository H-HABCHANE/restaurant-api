"""Réentraîne un candidat sur les données actuelles et ne le promeut que s'il bat le modèle de production.

1. contrôle des données : refus des données incohérentes (caisse en panne, valeurs manquantes) ;
2. entraîne un candidat (lineaire_onehot) et le note dans MLflow (même traçabilité que ml/entrainer.py) ;
3. évalue le candidat ET le modèle @production sur les mêmes commandes récentes, jamais vues ;
4. promotion seulement si le candidat gagne au moins --marge minutes : nouvelle version + alias production.
La mise en service reste humaine : export (ml/exporter_modele.py), pull request, porte qualité, fusion.
    python ml/reentrainer.py [--marge 0.1]
"""

import argparse
import os
import sys
from pathlib import Path

import mlflow
import mlflow.sklearn
import pandas as pd
from entrainer import CIBLE, ENTREES, commit_git, construire, empreinte_md5
from mlflow import MlflowClient
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import train_test_split

NOM = "restaurant-attente"
ALIAS = "production"


def controler_donnees(df: pd.DataFrame) -> list[str]:
    """Garde-fou contre les données corrompues : sans lui, on apprendrait n'importe quoi, automatiquement."""
    problemes = []
    if df[ENTREES + [CIBLE]].isna().any().any():
        problemes.append("valeurs manquantes")
    if (df[CIBLE] <= 0).any():
        problemes.append(f"{(df[CIBLE] <= 0).sum()} attentes nulles ou négatives (caisse en panne ?)")
    if not df["heure"].between(11, 23).all():
        problemes.append("heures hors service")
    if len(df) < 1000:
        problemes.append(f"trop peu de commandes ({len(df)})")
    return problemes


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--donnees", type=Path, default=Path("data/commandes.csv"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--marge", type=float, default=0.1, help="gain minimal de MAE pour promouvoir (minutes)"
    )
    args = parser.parse_args()

    df = pd.read_csv(args.donnees)
    problemes = controler_donnees(df)
    if problemes:
        print("Données refusées, aucun entraînement :", "; ".join(problemes))
        return 1

    X_train, X_test, y_train, y_test = train_test_split(
        df[ENTREES], df[CIBLE], test_size=0.2, random_state=args.seed
    )

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000"))
    mlflow.set_experiment("attente-commandes")
    client = MlflowClient()
    commit, modifie = commit_git()

    with mlflow.start_run(run_name="reentrainement") as essai:
        mlflow.set_tags(
            {"git_commit": commit, "git_modifie": str(modifie), "donnees_md5": empreinte_md5(args.donnees)}
        )
        mlflow.log_params(
            {
                "modele": "lineaire_onehot",
                "seed": args.seed,
                "donnees": str(args.donnees),
                "n_train": len(X_train),
                "n_test": len(X_test),
            }
        )
        candidat = construire("lineaire_onehot", 0, None, args.seed)
        candidat.fit(X_train, y_train)
        mae_candidat = mean_absolute_error(y_test, candidat.predict(X_test))

        # Le modèle en service, jugé sur les mêmes commandes récentes
        version_prod = client.get_model_version_by_alias(NOM, ALIAS)
        production = mlflow.sklearn.load_model(f"models:/{NOM}@{ALIAS}")
        mae_production = mean_absolute_error(y_test, production.predict(X_test))

        mlflow.log_metrics(
            {
                "mae": mae_candidat,
                "mae_train": mean_absolute_error(y_train, candidat.predict(X_train)),
                "mae_production_memes_donnees": mae_production,
            }
        )
        info = mlflow.sklearn.log_model(candidat, name="modele", input_example=X_test.head(3))

        md5 = empreinte_md5(args.donnees)[:8]
        print(f"Données {args.donnees} (md5 {md5}…), {len(X_test)} commandes de test")
        print(f"  production : version {version_prod.version}  MAE = {mae_production:.3f}")
        print(f"  candidat   : essai {essai.info.run_id[:8]}…  MAE = {mae_candidat:.3f}")

        if modifie:
            print("Pas de promotion : code ou données non commités (essai non reproductible).")
            return 0
        if mae_candidat > mae_production - args.marge:
            print(f"Pas de promotion : le candidat ne gagne pas au moins {args.marge} min.")
            return 0

        nouvelle = mlflow.register_model(info.model_uri, NOM)
        client.set_registered_model_alias(NOM, ALIAS, nouvelle.version)
        client.set_model_version_tag(NOM, nouvelle.version, "remplace", f"v{version_prod.version}")
        print(f"PROMU : {NOM} version {nouvelle.version} porte maintenant l'alias @{ALIAS}.")
        print("Suite : python ml/exporter_modele.py, puis pull request (porte qualité + relecture).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
