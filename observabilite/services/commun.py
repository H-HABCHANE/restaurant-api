"""Ce que partagent les services de démonstration : santé, métriques, pannes provoquées."""

import asyncio
import logging
import os
import random
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

REQUETES = Counter("http_requests_total", "Requêtes HTTP reçues", ["methode", "route", "code"])
DUREE = Histogram("http_request_duration_seconds", "Durée des requêtes HTTP", ["route"])
PANNE = {"latence_ms": 0, "taux_erreur": 0.0}
LESTE = []


def creer(nom: str) -> FastAPI:
    app = FastAPI(title=nom)

    @app.middleware("http")
    async def mesurer(request: Request, suite):
        debut = time.perf_counter()
        interne = request.url.path in ("/health", "/metrics", "/_panne")
        if not interne and PANNE["latence_ms"]:
            await asyncio.sleep(PANNE["latence_ms"] / 1000)
        if not interne and random.random() < PANNE["taux_erreur"]:
            logging.getLogger(nom).error("erreur interne")  # comme une vraie application
            reponse = JSONResponse({"detail": "erreur interne"}, status_code=500)
        else:
            reponse = await suite(request)
        route = request.scope.get("route")
        chemin = route.path if route else "inconnue"
        DUREE.labels(chemin).observe(time.perf_counter() - debut)
        REQUETES.labels(request.method, chemin, str(reponse.status_code)).inc()
        return reponse

    @app.get("/health")
    def sante():
        return {"status": "ok"}

    @app.get("/metrics")
    def metriques():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/_panne")
    def panne(reglage: dict):
        """Provoque une panne. Fermé sauf si PANNES_ACTIVES=1 (réservé à l'étude)."""
        if os.environ.get("PANNES_ACTIVES") != "1":
            raise HTTPException(404)
        if reglage.get("memoire_mo"):
            LESTE.append(bytearray(os.urandom(1024)) * 1024 * int(reglage["memoire_mo"]))
        PANNE.update({c: v for c, v in reglage.items() if c in PANNE})
        return PANNE

    return app
