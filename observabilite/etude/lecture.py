"""Lit Kubernetes, Prometheus, Jaeger et Loki et met les données au format attendu par diagnostic.py."""

import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime

CONTEXTE = "observabilite"
# Les outils ne sont pas exposés : on passe par « kubectl proxy --port=18001 »
PROM, JAEGER, LOKI = (
    f"http://127.0.0.1:18001/api/v1/namespaces/supervision/services/{s}/proxy"
    for s in ("prometheus:9090", "jaeger:16686", "loki:3100")
)
COMPOSANTS = ("commandes", "restaurant-api", "stock", "postgresql")
ATTENTES = ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError")


def kubectl(*args, entree=None, verifier=True) -> str:
    r = subprocess.run(
        ["kubectl", "--context", CONTEXTE, *args], input=entree, capture_output=True, text=True
    )
    if verifier and r.returncode:
        raise RuntimeError(r.stderr.strip())
    return r.stdout


def http(url: str, **parametres):
    with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(parametres)}", timeout=20) as r:
        return json.load(r)


def prom(requete: str) -> list[dict]:
    return http(f"{PROM}/api/v1/query", query=requete)["data"]["result"]


def composant_du_pod(pod: str) -> str | None:
    return next((c for c in COMPOSANTS if pod.startswith(c + "-")), None)


def etat_kubernetes(espace: str, depuis: float, journaux=True) -> dict:
    """Pods malades (attente anormale ou arrêt récent), services sans pod prêt, erreurs écrites."""
    malades, prets, lignes = {}, set(), {}
    for p in json.loads(kubectl("-n", espace, "get", "pods", "-o", "json"))["items"]:
        c = p["metadata"]["labels"]["app"]
        if c not in COMPOSANTS or p["metadata"].get("deletionTimestamp"):
            continue
        for s in p["status"].get("containerStatuses", []):
            if s["ready"]:
                prets.add(c)
            fin = s.get("lastState", {}).get("terminated") or s["state"].get("terminated")
            arrete = fin and fin.get("exitCode") and _epoque(fin["finishedAt"]) >= depuis
            if s["state"].get("waiting", {}).get("reason") in ATTENTES or arrete:
                malades[c] = malades.get(c, 0) + 1
        if journaux:
            texte = kubectl(
                "-n",
                espace,
                "logs",
                p["metadata"]["name"],
                f"--since={int(time.time() - depuis) + 1}s",
                verifier=False,
            )
            for ligne in texte.splitlines():
                if any(m in ligne for m in ('"ERROR"', " ERROR: ", " FATAL: ")):
                    # Comme un lecteur : si le message cite un autre composant, c'est lui qu'on suspecte.
                    message = ligne.split('"message"')[-1]
                    cite = next((x for x in COMPOSANTS if x in message and x != c), c)
                    lignes[cite] = lignes.get(cite, 0) + 1
    relies = {
        t["metadata"]["labels"]["kubernetes.io/service-name"]
        for t in json.loads(kubectl("-n", espace, "get", "endpointslices", "-o", "json"))["items"]
        if any(a["conditions"].get("ready") for a in t.get("endpoints") or [])
    }
    return {
        "pods_malades": malades,
        "sans_pod": [c for c in COMPOSANTS if c not in prets or c not in relies],
        "journaux": lignes,
    }


def _epoque(iso: str) -> float:
    import calendar

    return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")) + 1  # Kubernetes arrondit à la seconde


def metriques(espace: str) -> dict:
    n = f'namespace="{espace}"'
    hors = 'route!~"/health|/metrics"'
    malades = {}
    for a in prom(f'ALERTS{{{n},alertstate="firing",alertname=~"PodNeDemarrePas|MemoireDepassee"}}'):
        c = composant_du_pod(a["metric"]["pod"])
        if c:
            malades[c] = malades.get(c, 0) + 1
    err = prom(
        f'sum by (service) (rate(http_requests_total{{{n},code=~"5.."}}[30s])) / '
        f"sum by (service) (rate(http_requests_total{{{n},{hors}}}[30s]))"
    )
    p95 = prom(
        f"histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket"
        f'{{{n},route!~"/health|/metrics|inconnue"}}[30s])))'
    )
    val = lambda r: {x["metric"]["service"]: float(x["value"][1]) for x in r if x["value"][1] != "NaN"}  # noqa: E731
    return {"pods_malades": malades, "erreurs": val(err), "p95": val(p95)}


def alertes(espace: str) -> list[str]:
    return sorted(
        {a["metric"]["alertname"] for a in prom(f'ALERTS{{namespace="{espace}",alertstate="firing"}}')}
    )


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


def _attributs(liste) -> dict:
    return {x["key"]: next(iter(x["value"].values()), None) for x in liste or []}


def traces(espace: str, debut: float, fin: float) -> list[list[dict]]:
    """Les traces d'un espace, chaque étape réduite à ce dont le diagnostic a besoin."""
    try:
        d = http(
            f"{JAEGER}/api/v3/traces",
            **{
                "query.service_name": "commandes",
                "query.start_time_min": _iso(debut),
                "query.start_time_max": _iso(fin),
                "query.search_depth": 1500,
            },
        )
    except urllib.error.HTTPError as e:
        if e.code == 404:  # aucune trace dans l'intervalle
            return []
        raise
    par_trace = {}
    for r in d["result"]["resourceSpans"]:
        res = _attributs(r["resource"]["attributes"])
        if res.get("k8s.namespace.name") != espace:
            continue
        for s in (s for portee in r["scopeSpans"] for s in portee["spans"]):
            a = _attributs(s.get("attributes"))
            url = a.get("http.url") or a.get("url.full") or ""
            t0, t1 = int(s["startTimeUnixNano"]) / 1e9, int(s["endTimeUnixNano"]) / 1e9
            par_trace.setdefault(s["traceId"], []).append(
                {
                    "trace": s["traceId"],
                    "id": s["spanId"],
                    "parent": s.get("parentSpanId") or None,
                    "nom": s["name"],
                    "service": res["service.name"],
                    "pod": res.get("k8s.pod.name"),
                    "debut": t0,
                    "duree": t1 - t0,
                    "genre": {2: "serveur", 3: "client"}.get(s.get("kind"), "interne"),
                    "base": "db.system" in a or "db.system.name" in a,
                    "cible": urllib.parse.urlparse(url).hostname or a.get("server.address"),
                    "erreur": s.get("status", {}).get("code") == 2,
                }
            )
    return [t for t in par_trace.values() if any(e["parent"] is None for e in t)]


def journaux_de(espace: str, identifiant: str, debut: float) -> list[str]:
    """Les lignes de journal qui portent cet identifiant de trace, tous services confondus."""
    r = http(
        f"{LOKI}/loki/api/v1/query_range",
        start=int(debut * 1e9),
        query=f'{{k8s_namespace_name="{espace}"}} | trace_id="{identifiant}"',
    )
    return [ligne for flux in r["data"]["result"] for _, ligne in flux["values"]]
