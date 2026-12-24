"""Petite campagne d'intégration : la carte et une prédiction via la passerelle, une écriture en base."""
import json
import os
import subprocess
import sys
import time
import urllib.request

PASSERELLE = "http://127.0.0.1:" + os.environ.get("PORT_PASSERELLE", "18080")
BASE = os.environ.get("PREFIXE", "gardien") + "-base"


def carte():
    plats = json.load(urllib.request.urlopen(f"{PASSERELLE}/plats", timeout=5))
    assert len(plats) == int(os.environ.get("PLATS_ATTENDUS", "3"))


def prediction():
    corps = {"heure": 20, "jour": "samedi", "nb_plats": 4, "commandes_en_cours": 12}
    requete = urllib.request.Request(f"{PASSERELLE}/predire-attente", json.dumps(corps).encode(),
                                     {"Content-Type": "application/json"})
    assert json.load(urllib.request.urlopen(requete, timeout=5))["attente_minutes"] > 0


def base():
    sql = "CREATE TABLE IF NOT EXISTS t (n int); INSERT INTO t VALUES (1); SELECT count(*) > 0 FROM t"
    psql = ["docker", "exec", BASE, "psql", "-U", "test", "-tAc", sql]
    r = subprocess.run(psql, capture_output=True, text=True)
    assert r.returncode == 0 and "t" in r.stdout.split(), r.stderr


def main():
    pause, echecs = float(sys.argv[1]) if len(sys.argv) > 1 else 0, 0
    for test in (carte, base, prediction):
        time.sleep(pause)
        try:
            test()
            print("réussi ", test.__name__)
        except Exception as e:
            echecs += 1
            print("ÉCHOUÉ ", test.__name__, type(e).__name__, str(e)[:120])
    return 1 if echecs else 0


if __name__ == "__main__":
    sys.exit(main())
