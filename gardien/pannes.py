"""Injection de pannes réelles dans l'environnement de test : le gardien réagit-il comme prévu ?

python -m gardien.pannes --repetitions 3 --paralleles 3  ->  gardien/resultats.json
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from queue import Queue

from . import sondes
from .sondes import docker

ICI = Path(__file__).parent

# nom : (code attendu, redémarrages attendus)
SCENARIOS = {
    "environnement sain": (0, []),
    "API arrêtée": (0, ["api"]),
    "API figée (port ouvert, aucune réponse)": (0, ["api"]),
    "base arrêtée": (0, ["base"]),
    "API et passerelle arrêtées": (0, ["api", "passerelle"]),
    "API arrêtée pendant les tests": (0, ["api"]),
    "API qui retombe à chaque démarrage": (2, ["api"] * 3),
    "disque de la base plein": (2, []),
    "erreur critique dans le journal": (2, []),
    "service sans autorisation de redémarrage": (2, []),
    "vrai échec de test": (1, []),
}


class Instance:
    """Un environnement de test isolé (noms et ports propres), pour en faire tourner plusieurs à la fois."""

    def __init__(self, n):
        self.prefixe = f"gardien{n}"
        self.env = {"PREFIXE": self.prefixe, "PORT_BASE": str(15432 + n), "PORT_API": str(18000 + n),
                    "PORT_PASSERELLE": str(18080 + n)}
        texte = (ICI / "environnement.toml").read_text().replace('"gardien-', f'"{self.prefixe}-')
        ports = {"PORT_BASE": "15432", "PORT_API": "18000", "PORT_PASSERELLE": "18080"}
        for nom, defaut in ports.items():
            texte = texte.replace(defaut, self.env[nom])
        self.dossier = Path(tempfile.mkdtemp(prefix="gardien-"))
        (self.dossier / "env.toml").write_text(texte)
        self.conf = tomllib.loads(texte)

    def compose(self, *args):
        subprocess.run(["docker", "compose", "-f", ICI / "env-test/compose.yml", *args], check=True,
                       env=os.environ | self.env, capture_output=True)

    def neuf(self):
        docker("rm", "-f", f"{self.prefixe}-api")      # peut venir de remplacer_api, inconnu de Compose
        self.compose("up", "-d", "--force-recreate", "--pull", "never", "--timeout", "1")
        fin = time.monotonic() + 60
        while not all(r.sain for r in sondes.controler(self.conf)):
            if time.monotonic() > fin:
                raise RuntimeError("l'environnement de départ n'est jamais devenu sain")
            time.sleep(0.5)

    def remplacer_api(self, *options):
        """Même nom, mais un conteneur qui s'arrête tout seul."""
        docker("rm", "-f", f"{self.prefixe}-api")
        nom = f"{self.prefixe}-api"
        docker("run", "-d", "--name", nom, *options, "nginx:1.27-alpine", "sh", "-c", "exit 1")

    def provoquer(self, nom):
        api, base = f"{self.prefixe}-api", f"{self.prefixe}-base"
        if nom == "API arrêtée":
            docker("kill", api)
        elif nom.startswith("API figée"):
            docker("pause", api)
        elif nom == "base arrêtée":
            docker("kill", base)
        elif nom == "API et passerelle arrêtées":
            docker("kill", api, f"{self.prefixe}-passerelle")
        elif nom.startswith("API qui retombe"):
            self.remplacer_api("--label", "gardien.redemarrable=oui")
        elif nom.startswith("service sans"):
            self.remplacer_api()
        elif nom.startswith("disque"):
            docker("exec", base, "dd", "if=/dev/zero", "of=/var/lib/postgresql/plein", "bs=1M", "count=190")
        elif nom.startswith("erreur critique"):
            docker("exec", base, "psql", "-U", "test", "-c", "DO $$ BEGIN RAISE LOG 'PANIC simulé'; END $$")

    def tester(self, nom, url):
        self.neuf()
        self.provoquer(nom)
        sorties = Path(tempfile.mkdtemp(dir=self.dossier))
        env = os.environ | self.env | {
            "TEAMS_WEBHOOK_URL": f"{url}/{sorties.name}", "PYTHONUNBUFFERED": "1"}
        if nom == "vrai échec de test":
            env["PLATS_ATTENDUS"] = "4"
        pendant = nom == "API arrêtée pendant les tests"
        tests = [sys.executable, str(ICI / "campagne/verifier.py"), "1.5" if pendant else "0"]
        # Sans gardien : la même campagne, lancée directement
        direct = None if pendant else subprocess.run(tests, env=env, capture_output=True).returncode
        t = time.monotonic()
        gardien = [sys.executable, "-m", "gardien", "--conf", self.dossier / "env.toml", "--sorties", sorties]
        p = subprocess.Popen([*gardien, "campagne", "--", *tests], env=env, cwd=ICI.parent, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        lignes = []
        for ligne in p.stdout:
            lignes.append(ligne)
            if pendant and "réussi  carte" in ligne and not any("redemarrage" in li for li in lignes):
                docker("kill", f"{self.prefixe}-api")
        code = p.wait()
        journal = [json.loads(li) for li in (sorties / "journal.jsonl").read_text().splitlines()]
        red = [e["service"] for e in journal if e["evenement"] == "redemarrage"]
        conforme = (code, red) == SCENARIOS[nom]
        return {"scenario": nom, "code": code, "redemarrages": red, "duree_s": round(time.monotonic() - t, 1),
                "code_sans_gardien": direct, "dossier": sorties.name,
                "conforme": conforme, "sortie": "" if conforme else "".join(lignes)}


def recepteur(cartes):
    class Teams(BaseHTTPRequestHandler):               # faux Teams : reçoit et garde les cartes
        def do_POST(self):
            corps = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            cartes[self.path.strip("/")] = corps["attachments"][0]["content"]["type"]
            self.send_response(202)
            self.end_headers()

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), Teams)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--repetitions", type=int, default=3)
    a.add_argument("--paralleles", type=int, default=3)
    a.add_argument("--sortie", type=Path, default=ICI / "resultats.json")
    o = a.parse_args()
    cartes, libres = {}, Queue()
    url = recepteur(cartes)
    instances = [Instance(n + 1) for n in range(o.paralleles)]
    for i in instances:
        libres.put(i)

    def un(nom):
        i = libres.get()
        try:
            r = i.tester(nom, url)
        finally:
            libres.put(i)
        etat = "conforme" if r["conforme"] else "ÉCART   "
        print(etat, nom, r["code"], r["redemarrages"], r["duree_s"], r["sortie"], flush=True)
        return r
    try:
        with ThreadPoolExecutor(o.paralleles) as ex:
            res = list(ex.map(un, list(SCENARIOS) * o.repetitions))
    finally:
        for i in instances:
            docker("rm", "-f", f"{i.prefixe}-api")
            i.compose("down", "-v", "--timeout", "1")
    bilan = []
    for nom, (code, red) in SCENARIOS.items():
        rs = [r for r in res if r["scenario"] == nom]
        bilan.append({"scenario": nom, "code_attendu": code, "redemarrages_attendus": red, "essais": len(rs),
                      "conformes": sum(r["conforme"] for r in rs),
                      "alertes_recues": sum(r["dossier"] in cartes for r in rs),
                      "codes_sans_gardien": sorted({r["code_sans_gardien"] for r in rs} - {None}),
                      "duree_mediane_s": sorted(r["duree_s"] for r in rs)[len(rs) // 2]})
    o.sortie.write_text(json.dumps(bilan, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(bilan, ensure_ascii=False))
    return 0 if all(b["essais"] == b["conformes"] for b in bilan) else 1


if __name__ == "__main__":
    sys.exit(main())
