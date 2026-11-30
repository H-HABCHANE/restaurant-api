"""Exporte le modèle « production » du registre MLflow dans le dossier modele/ (commité dans Git).

La CI GitHub ne peut pas joindre le serveur MLflow (local) : le modèle validé voyage donc avec le code,
et chaque changement de modèle passe par une pull request relue.
Le fichier modele/info.json résume la traçabilité pour le relecteur :
version, essai, commit, données, métriques.
    python ml/exporter_modele.py
"""
import json
import os
import shutil
from pathlib import Path

import mlflow
from mlflow import MlflowClient

NOM = "restaurant-attente"
ALIAS = "production"
DOSSIER = Path("modele")

mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000"))
client = MlflowClient()

version = client.get_model_version_by_alias(NOM, ALIAS)
essai = client.get_run(version.run_id)

# On repart d'un dossier vide : aucun fichier d'un ancien export ne doit rester
shutil.rmtree(DOSSIER, ignore_errors=True)
mlflow.artifacts.download_artifacts(artifact_uri=f"models:/{NOM}@{ALIAS}", dst_path=str(DOSSIER))

info = {
    "nom": NOM,
    "alias": ALIAS,
    "version": int(version.version),
    "run_id": version.run_id,
    "git_commit": essai.data.tags.get("git_commit"),
    "git_modifie": essai.data.tags.get("git_modifie"),
    "donnees_md5": essai.data.tags.get("donnees_md5"),
    "modele": essai.data.params.get("modele"),
    "metriques": {nom: round(valeur, 3) for nom, valeur in essai.data.metrics.items()},
}
(DOSSIER / "info.json").write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n")

print(f"{NOM}@{ALIAS} = version {info['version']} exportée dans {DOSSIER}/")
print(json.dumps(info, indent=2, ensure_ascii=False))
