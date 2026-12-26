"""Traces OpenTelemetry et journaux JSON. Sans OTEL_EXPORTER_OTLP_ENDPOINT, les traces restent coupées."""

import json
import logging
import os
import sys
from datetime import UTC, datetime

HORS_TRACE = "health,metrics,_panne"


class JournalJson(logging.Formatter):
    """Une ligne JSON par événement, avec l'identifiant de trace : c'est lui qui relie journal et trace."""

    def format(self, record):
        ligne = {
            "heure": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "niveau": record.levelname,
            "service": os.environ.get("OTEL_SERVICE_NAME", "restaurant-api"),
            "message": record.getMessage(),
        }
        if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
            from opentelemetry import trace

            contexte = trace.get_current_span().get_span_context()
            if contexte.is_valid:
                ligne["trace_id"] = format(contexte.trace_id, "032x")
        if record.exc_info:
            ligne["erreur"] = repr(record.exc_info[1])
        return json.dumps(ligne, ensure_ascii=False)


def activer(app, clients=False, base=False) -> bool:
    """Instrumente l'application si une adresse de collecte est fournie. Renvoie True si c'est fait."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    sortie = logging.StreamHandler(sys.stdout)
    sortie.setFormatter(JournalJson())
    logging.basicConfig(level=logging.INFO, handlers=[sortie], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    fournisseur = (
        TracerProvider()
    )  # nom du service et du pod lus dans OTEL_SERVICE_NAME / OTEL_RESOURCE_ATTRIBUTES
    fournisseur.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(), schedule_delay_millis=1000))
    trace.set_tracer_provider(fournisseur)
    FastAPIInstrumentor.instrument_app(app, excluded_urls=HORS_TRACE, exclude_spans=["receive", "send"])
    if clients:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor().instrument()
    if base:
        from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor

        PsycopgInstrumentor().instrument()
    return True
