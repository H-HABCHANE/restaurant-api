"""Les pannes provoquées. Chacune dit quel composant est vraiment en cause (None pour les témoins)."""

import json
import threading

from .lecture import kubectl

APPEL = (
    "import json,sys,urllib.request as u;"
    "u.urlopen(u.Request('http://127.0.0.1:8000/_panne',sys.argv[1].encode(),"
    "{'Content-Type':'application/json'}),timeout=8).read()"
)


def pods(espace, app):
    return kubectl(
        "-n",
        espace,
        "get",
        "pods",
        "-l",
        f"app={app}",
        "--field-selector=status.phase=Running",
        "-o",
        "jsonpath={.items[*].metadata.name}",
    ).split()


def regler(espace, app, combien=None, **reglage) -> list[str]:
    """Règle la panne dans les pods choisis et renvoie leurs noms."""
    vises = pods(espace, app)[:combien]
    for p in vises:
        args = ("-n", espace, "exec", p, "--", "python", "-c", APPEL, json.dumps(reglage))
        kubectl(*args, verifier=False)
    return vises


def verrou(espace, secondes):
    """Une autre session garde la table : les réservations attendent, puis dépassent le délai autorisé."""
    sql = f"BEGIN; LOCK TABLE stock IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep({secondes}); COMMIT;"
    threading.Thread(
        target=kubectl,
        daemon=True,
        kwargs={"verifier": False},
        args=("-n", espace, "exec", "deploy/postgresql", "--", "psql", "-U", "stock", "-c", sql),
    ).start()


def cpu(espace, app, limite):
    corps = json.dumps(
        {
            "spec": {
                "containers": [
                    {"name": app, "resources": {"requests": {"cpu": "10m"}, "limits": {"cpu": limite}}}
                ]
            }
        }
    )
    for p in pods(espace, app):
        kubectl("-n", espace, "patch", "pod", p, "--subresource", "resize", "-p", corps)


def image(espace, app, etiquette):
    kubectl("-n", espace, "set", "image", f"deploy/{app}", f"{app}={etiquette}")


def variable(espace, app, reglage):
    kubectl("-n", espace, "set", "env", f"deploy/{app}", reglage)


def selecteur(espace, app):
    kubectl("-n", espace, "patch", "svc", app, "-p", json.dumps({"spec": {"selector": {"app": app + "-v2"}}}))


# nom : (composant en cause, provoquer(espace, essai)). Les réglages changent d'un essai à l'autre.
PANNES = {
    "temoin": (None, lambda e, n: None),
    "stock_lent": ("stock", lambda e, n: regler(e, "stock", latence_ms=(700, 900, 1200, 1600)[n])),
    "stock_un_pod_en_erreur": (
        "stock",
        lambda e, n: regler(e, "stock", 1, taux_erreur=(0.8, 1.0, 0.6, 0.4)[n]),
    ),
    "stock_memoire": ("stock", lambda e, n: regler(e, "stock", (2, 1, 2, 1)[n], memoire_mo=400)),
    "stock_mal_relie": ("stock", lambda e, n: selecteur(e, "stock")),
    "base_verrouillee": ("postgresql", lambda e, n: verrou(e, 120)),
    "base_arretee": (
        "postgresql",
        lambda e, n: kubectl("-n", e, "scale", "deploy/postgresql", "--replicas=0"),
    ),
    "api_sans_cpu": (
        "restaurant-api",
        lambda e, n: cpu(e, "restaurant-api", ("20m", "15m", "20m", "25m")[n]),
    ),
    "api_image_absente": (
        "restaurant-api",
        lambda e, n: image(e, "restaurant-api", f"restaurant-api:absente-{n}"),
    ),
    "commandes_mal_reglees": ("commandes", lambda e, n: variable(e, "commandes", "URL_API-")),
    "commandes_en_erreur": (
        "commandes",
        lambda e, n: regler(e, "commandes", taux_erreur=(0.5, 0.3, 0.2, 0.7)[n]),
    ),
}
