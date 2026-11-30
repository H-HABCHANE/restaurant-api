"""API du restaurant : la carte des plats, la prédiction du temps d'attente, la santé et les métriques."""
import json
import os
import time
from pathlib import Path
from typing import Literal

import pandas as pd
import skops.io as sio
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

app = FastAPI(title="restaurant-api", version="0.1.0")

PLATS = {
    1: {"id": 1, "nom": "Couscous", "prix": 14.5},
    2: {"id": 2, "nom": "Tajine", "prix": 13.0},
    3: {"id": 3, "nom": "Pastilla", "prix": 12.0},
}

# Modèle exporté du registre MLflow (ml/exporter_modele.py) : chargé une seule fois, au démarrage.
# Format skops (pas pickle) : le chargement refuse tout type d'objet non audité.
DOSSIER_MODELE = Path(os.environ.get("MODELE_DOSSIER", Path(__file__).resolve().parent.parent / "modele"))
MODELE = sio.load(DOSSIER_MODELE / "model.skops")
INFO_MODELE = json.loads((DOSSIER_MODELE / "info.json").read_text())


class Commande(BaseModel):
    """Entrées validées avant le modèle : un client ne peut pas envoyer n'importe quoi."""

    heure: int = Field(ge=11, le=23, description="heure de la commande (service de 11 h à 23 h)")
    jour: Literal["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
    nb_plats: int = Field(ge=1, le=20)
    commandes_en_cours: int = Field(ge=0, le=100)


class Prediction(BaseModel):
    attente_minutes: float
    version_modele: int


# Métriques exposées sur /metrics (les « compteurs au mur » que Prometheus vient lire)
REQUETES = Counter(
    "http_requests_total",
    "Nombre de requêtes HTTP reçues",
    ["methode", "route", "code"],
)
DUREE = Histogram(
    "http_request_duration_seconds",
    "Durée de traitement des requêtes HTTP",
    ["route"],
)


@app.middleware("http")
async def mesurer(request: Request, call_next):
    """Chronomètre chaque requête et compte son code de réponse."""
    debut = time.perf_counter()
    reponse = await call_next(request)
    # Le modèle de route (/plats/{plat_id}) et non l'URL réelle (/plats/1, /plats/2...) :
    # sinon chaque identifiant créerait une nouvelle série (explosion de cardinalité).
    route = request.scope.get("route")
    chemin = route.path if route else "inconnue"
    DUREE.labels(chemin).observe(time.perf_counter() - debut)
    REQUETES.labels(request.method, chemin, str(reponse.status_code)).inc()
    return reponse


@app.get("/health")
def sante():
    """Contrôle de santé : utilisé par Docker, Kubernetes (probes) et la sonde blackbox."""
    return {"status": "ok"}


@app.get("/plats")
def lister_plats():
    return list(PLATS.values())


@app.get("/plats/{plat_id}")
def lire_plat(plat_id: int):
    if plat_id not in PLATS:
        raise HTTPException(status_code=404, detail="Plat introuvable")
    return PLATS[plat_id]


@app.get("/metrics")
def metriques():
    """Format texte lu par Prometheus (# HELP, # TYPE, puis les valeurs)."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/predire-attente", response_model=Prediction)
def predire_attente(commande: Commande):
    """Temps d'attente moyen prévu (en minutes) pour une commande."""
    entree = pd.DataFrame([commande.model_dump()])
    attente = float(MODELE.predict(entree)[0])
    return {"attente_minutes": round(attente, 1), "version_modele": INFO_MODELE["version"]}


@app.get("/modele")
def info_modele():
    """Fiche de traçabilité du modèle servi : version, essai MLflow, commit, données, métriques."""
    return INFO_MODELE
