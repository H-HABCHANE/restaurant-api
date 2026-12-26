"""Service commandes : le point d'entrée du client. Il interroge restaurant-api, puis le stock."""

import logging
import os

import httpx
from commun import creer
from fastapi import HTTPException
from pydantic import BaseModel, Field
from telemetrie import activer

app = creer("commandes")
activer(app, clients=True)
journal = logging.getLogger("commandes")
API = os.environ["URL_API"]
STOCK = os.environ["URL_STOCK"]
client = httpx.Client(timeout=3.0)


class Demande(BaseModel):
    plat_id: int = Field(ge=1, le=3)
    quantite: int = Field(ge=1, le=8)


def appeler(methode: str, url: str, **options):
    """Appelle un service voisin. Son échec devient un 502, écrit dans le journal avec le service visé."""
    try:
        reponse = client.request(methode, url, **options)
        reponse.raise_for_status()
        return reponse.json()
    except httpx.HTTPStatusError as e:
        journal.error("%s a répondu %s", e.request.url.host, e.response.status_code)
    except httpx.HTTPError as e:
        journal.error("%s injoignable : %s", e.request.url.host, type(e).__name__)
    raise HTTPException(502, "service voisin en échec")


@app.post("/commandes", status_code=201)
def commander(d: Demande):
    plat = appeler("GET", f"{API}/plats/{d.plat_id}")
    attente = appeler(
        "POST",
        f"{API}/predire-attente",
        json={"heure": 20, "jour": "samedi", "nb_plats": d.quantite, "commandes_en_cours": 12},
    )
    appeler("POST", f"{STOCK}/reserver", json=d.model_dump())
    return {"plat": plat["nom"], "total": plat["prix"] * d.quantite, "attente": attente["attente_minutes"]}
