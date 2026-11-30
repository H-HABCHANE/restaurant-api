"""Charge le modèle qui porte l'alias « production » dans le registre MLflow et fait une prédiction test.

C'est exactement ce que fera l'API (ou la CI) : demander l'alias, jamais un numéro de version écrit en dur.
    python ml/verifier_production.py
"""
import os

import mlflow
import pandas as pd
from mlflow import MlflowClient

NOM = "restaurant-attente"
ALIAS = "production"

mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000"))

version = MlflowClient().get_model_version_by_alias(NOM, ALIAS)
print(f"{NOM}@{ALIAS} → version {version.version} (essai {version.run_id})")

modele = mlflow.pyfunc.load_model(f"models:/{NOM}@{ALIAS}")
commande = pd.DataFrame([{"heure": 20, "jour": "samedi", "nb_plats": 4, "commandes_en_cours": 12}])
print(f"Samedi 20 h, 4 plats, 12 commandes en cours → {modele.predict(commande)[0]:.1f} min")
