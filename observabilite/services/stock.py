"""Service stock : réserve les plats dans PostgreSQL."""

import logging
import os

import psycopg
from commun import creer
from fastapi import HTTPException
from opentelemetry import trace
from pydantic import BaseModel, Field
from telemetrie import activer

app = creer("stock")
activer(app, base=True)
journal = logging.getLogger("stock")
BASE = os.environ["URL_BASE"]

traceur = trace.get_tracer("stock")


class Reservation(BaseModel):
    plat_id: int
    quantite: int = Field(ge=1)


def etape(nom):
    """psycopg n'est tracé que pour ses requêtes : on ajoute l'ouverture et le COMMIT."""
    return traceur.start_as_current_span(
        nom, kind=trace.SpanKind.CLIENT, attributes={"db.system": "postgresql"}
    )


def connecter():
    with etape("connexion"):
        return psycopg.connect(BASE, connect_timeout=2, options="-c statement_timeout=1500")


@app.post("/reserver")
def reserver(r: Reservation):
    try:
        with connecter() as base:
            ligne = base.execute(
                "UPDATE stock SET quantite = CASE WHEN quantite < %(q)s THEN 1000 ELSE quantite - %(q)s END "
                "WHERE plat_id = %(p)s RETURNING quantite",
                {"q": r.quantite, "p": r.plat_id},
            ).fetchone()
            with etape("commit"):
                base.commit()
        return {"reste": ligne[0]}
    except psycopg.Error as e:
        journal.error("réservation impossible : %s", type(e).__name__)
        raise HTTPException(500, "réservation impossible") from e
