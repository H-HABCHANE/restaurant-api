"""Diagnostic (fonctions pures), télémétrie et cohérence des fichiers de supervision."""

import json
import logging
import re
import sys
from pathlib import Path

import pytest

from app.telemetrie import JournalJson, activer
from observabilite.etude import diagnostic as d

RACINE = Path(__file__).resolve().parent.parent / "observabilite"


def etape(i, service, parent=None, duree=0.01, **plus):
    return {
        "trace": "t",
        "id": i,
        "parent": parent,
        "nom": i,
        "service": service,
        "pod": f"{service}-1",
        "debut": float(ord(i[0])),
        "duree": duree,
        "genre": "serveur",
        "base": False,
        "cible": None,
        "erreur": False,
    } | plus


def trace_saine():
    return [
        etape("a", "commandes", duree=0.05),
        etape("b", "commandes", "a", 0.03, genre="client", cible="stock"),
        etape("c", "stock", "b", 0.02),
        etape("d", "stock", "c", 0.005, genre="client", base=True),
    ]


def test_sans_panne_personne_n_est_accuse():
    sain = [trace_saine()] * 20
    assert d.par_traces(sain, d.etalon(sain)) is None
    assert d.par_traces([], {}) is None
    assert d.par_metriques({"pods_malades": {}, "erreurs": {"stock": 0.0}, "p95": {"stock": 0.02}}) is None
    assert d.par_kubernetes({"pods_malades": {}, "sans_pod": [], "journaux": {"stock": 1}}) is None


def test_lenteur_attribuee_a_celui_qui_consomme_le_temps():
    ref = d.etalon([trace_saine()] * 5)
    lente = trace_saine()
    for e, duree in zip(lente, (1.05, 1.03, 1.02, 0.005), strict=True):
        e["duree"] = duree
    r = d.par_traces([lente] * 5, ref)
    assert (r["composant"], r["pod"]) == ("stock", "stock-1")


def test_erreur_de_base_attribuee_a_la_base_et_pas_au_service():
    t = trace_saine()
    for e in t:
        e["erreur"] = True
    assert d.par_traces([t] * 5, {})["composant"] == "postgresql"


def test_appel_sans_reponse_designe_la_cible():
    t = [
        etape("a", "commandes", erreur=True),
        etape("b", "commandes", "a", genre="client", cible="stock", erreur=True),
    ]
    r = d.par_traces([t] * 5, {})
    assert (r["composant"], r["pod"]) == ("stock", None)


def test_delai_depasse_designe_la_cible_meme_si_elle_finit_par_repondre():
    t = trace_saine()
    t[0]["erreur"] = t[1]["erreur"] = True
    assert d.par_traces([t] * 5, {})["composant"] == "stock"


def test_erreurs_rares_mais_repetees():
    t = trace_saine()
    for e in t[:3]:
        e["erreur"] = True
    assert d.par_traces([t] * 3 + [trace_saine()] * 120, {})["composant"] == "stock"


def test_une_seule_trace_en_erreur_ne_suffit_pas():
    t = trace_saine()
    t[0]["erreur"] = True
    assert d.par_traces([t] + [trace_saine()] * 30, {}) is None


def test_metriques_choisit_le_service_touche_le_plus_profond():
    m = {"pods_malades": {}, "erreurs": {"commandes": 1.0, "stock": 0.4}, "p95": {}}
    assert d.par_metriques(m) == "stock"


def test_traces_coupees_par_defaut(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert activer(object()) is False


def test_journal_json_porte_l_identifiant_de_trace(monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "stock")
    ligne = logging.LogRecord("x", logging.ERROR, "", 1, "échec %s", ("base",), None)
    with TracerProvider().get_tracer("t").start_as_current_span("s") as s:
        lu = json.loads(JournalJson().format(ligne))
    assert lu["trace_id"] == format(s.get_span_context().trace_id, "032x")
    assert (lu["service"], lu["niveau"], lu["message"]) == ("stock", "ERROR", "échec base")


def test_pannes_fermees_par_defaut(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.syspath_prepend(str(RACINE / "services"))
    monkeypatch.delenv("PANNES_ACTIVES", raising=False)
    from prometheus_client import REGISTRY

    # commun.py déclare les mêmes noms de métriques que app/main.py : un registre neuf évite le doublon
    noms = {n: c for n, c in REGISTRY._names_to_collectors.items() if n.startswith("http_request")}
    for c in set(noms.values()):
        REGISTRY.unregister(c)
    try:
        import commun

        client = TestClient(commun.creer("essai"))
        assert client.post("/_panne", json={"latence_ms": 5}).status_code == 404
        assert commun.PANNE["latence_ms"] == 0
        monkeypatch.setenv("PANNES_ACTIVES", "1")
        assert client.post("/_panne", json={"latence_ms": 5}).json()["latence_ms"] == 5
        assert client.get("/health").status_code == 200
    finally:
        sys.modules.pop("commun", None)


@pytest.mark.parametrize(
    "fichier", ["prometheus.yml", "alertes.yml", "collecteur.yml", "loki.yml", "sources.yml"]
)
def test_fichiers_de_supervision_bien_livres(fichier):
    assert fichier in (RACINE / "k8s/supervision/kustomization.yaml").read_text()
    assert re.search(rf"subPath: {re.escape(fichier)}", (RACINE / "k8s/supervision/outils.yaml").read_text())


def test_images_a_version_precise():
    for f in RACINE.glob("k8s/**/*.yaml"):
        for image in re.findall(r"image: (\S+)", f.read_text()):
            assert ":" in image and not image.endswith(":latest"), image


def test_resume_compte_les_echecs_et_les_fausses_alertes():
    from observabilite.etude.resume import resumer

    vu = {"kubernetes": None, "supervision": 12.0}
    bon = {"panne": "stock_un_pod", "cause": "stock", "detection_s": vu, "alertes": ["A"],
           "traces": {"pod": "stock-1"}, "pod_vise": "stock-1", "journaux_relies": [9, 10],
           "diagnostic": {"kubernetes": None, "metriques": "commandes", "complet": "stock"}}  # fmt: skip
    temoin = {"panne": "temoin", "cause": None, "detection_s": vu, "alertes": ["A"], "traces": None,
              "diagnostic": dict.fromkeys(("kubernetes", "metriques", "complet"))}  # fmt: skip
    r = resumer([bon, temoin, {"panne": "x", "echec": "e"}])
    assert (r["echecs"], r["fausses_alertes"], r["detectees"]) == (1, 1, {"kubernetes": 0, "supervision": 1})
    assert r["bon_composant"] == {"kubernetes": 0, "metriques": 0, "complet": 1}
    assert (r["bon_pod"], r["traces_avec_journal"]) == ([1, 1], [9, 10])
