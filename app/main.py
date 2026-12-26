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

from app import telemetrie

app = FastAPI(title="restaurant-api", version="0.1.0")
telemetrie.activer(app)  # sans effet tant que OTEL_EXPORTER_OTLP_ENDPOINT n'est pas défini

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


class AttenteReelle(Commande):
    """Vérité terrain envoyée après le repas : la commande et l'attente vraiment constatée."""

    attente_reelle_minutes: float = Field(gt=0, le=240)


# Plage vue à l'entraînement (ml/generer_donnees.py) : au-delà, le modèle extrapole
PLAGE_ENTRAINEMENT = {"nb_plats": (1, 8), "commandes_en_cours": (0, 25)}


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


# Surveillance du modèle. Niveau 1 : les entrées (visible tout de suite).
PREDICTIONS = Counter("predictions_total", "Prédictions servies", ["version"])
ENTREE_COMMANDES = Histogram(
    "entree_commandes_en_cours",
    "Commandes en cours reçues en entrée du modèle (à comparer à l'entraînement : moyenne ≈ 12,4)",
    buckets=(0, 5, 10, 15, 20, 25, 30, 35, 40, 60, 100),
)
ENTREE_HORS_PLAGE = Counter(
    "entree_hors_plage_total", "Entrées hors de la plage d'entraînement : le modèle extrapole", ["champ"]
)
PREDICTION_ATTENTE = Histogram(
    "prediction_attente_minutes", "Attentes prédites", buckets=(10, 15, 20, 25, 30, 35, 40, 50, 60, 80)
)
# Niveau 2 : la performance réelle (en différé, quand l'attente constatée arrive)
ERREUR_ABSOLUE = Histogram(
    "erreur_absolue_minutes",
    "Erreur |prédiction - attente réelle| : la MAE en production = somme / nombre",
    buckets=(0.5, 1, 1.5, 2, 3, 4, 5, 7.5, 10, 15),
)


def predire(commande: Commande) -> float:
    return float(MODELE.predict(pd.DataFrame([commande.model_dump()]))[0])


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
    attente = predire(commande)

    PREDICTIONS.labels(str(INFO_MODELE["version"])).inc()
    ENTREE_COMMANDES.observe(commande.commandes_en_cours)
    for champ, (minimum, maximum) in PLAGE_ENTRAINEMENT.items():
        if not minimum <= getattr(commande, champ) <= maximum:
            ENTREE_HORS_PLAGE.labels(champ).inc()
    PREDICTION_ATTENTE.observe(attente)

    return {"attente_minutes": round(attente, 1), "version_modele": INFO_MODELE["version"]}


@app.post("/attente-reelle")
def attente_reelle(retour: AttenteReelle):
    """Reçoit l'attente vraiment constatée et mesure l'erreur du modèle sur cette commande."""
    commande = Commande(**retour.model_dump(exclude={"attente_reelle_minutes"}))
    attente_predite = predire(commande)
    erreur = abs(attente_predite - retour.attente_reelle_minutes)
    ERREUR_ABSOLUE.observe(erreur)
    return {
        "attente_predite": round(attente_predite, 1),
        "attente_reelle": retour.attente_reelle_minutes,
        "erreur_minutes": round(erreur, 1),
    }


@app.get("/modele")
def info_modele():
    """Fiche de traçabilité du modèle servi : version, essai MLflow, commit, données, métriques."""
    return INFO_MODELE
