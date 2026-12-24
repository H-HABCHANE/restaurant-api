"""Remédiation bornée : un redémarrage ciblé, seulement s'il est autorisé, utile et sous la limite."""
import json
import time
from pathlib import Path

from . import sondes


class Memoire:
    """Redémarrages passés, gardés sur disque : relancer le gardien ne remet pas le compteur à zéro."""

    def __init__(self, chemin, fenetre_s, horloge=time.time):
        self.chemin, self.fenetre, self.horloge = Path(chemin), fenetre_s, horloge
        self.dates = json.loads(self.chemin.read_text()) if self.chemin.exists() else {}

    def essais(self, service):
        return sum(self.horloge() - d < self.fenetre for d in self.dates.get(service, []))

    def noter(self, service):
        recents = [d for d in self.dates.get(service, []) if self.horloge() - d < self.fenetre]
        self.dates[service] = recents + [self.horloge()]
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        self.chemin.write_text(json.dumps(self.dates))


def causes(conf, resultats):
    """Services en panne dont aucune dépendance n'est en panne : les seuls qu'il est utile de réparer."""
    malades = {r.service for r in resultats if not r.sain and r.service in conf["services"]}

    def amont(s, vus=()):
        for d in conf["services"][s].get("depend_de", []):
            if d not in vus:
                yield d
                yield from amont(d, (*vus, d))
    return [s for s in conf["services"] if s in malades and not malades & set(amont(s))]


def autorise(conteneur):
    """Double accord : le service est dans la configuration ET le conteneur porte l'étiquette."""
    r = sondes.docker("inspect", "--format", '{{index .Config.Labels "gardien.redemarrable"}}', conteneur)
    return r.stdout.strip() == "oui"


def redemarrer(conteneur):
    if sondes.docker("inspect", "--format", "{{.State.Paused}}", conteneur).stdout.strip() == "true":
        sondes.docker("unpause", conteneur)
    r = sondes.docker("restart", "--time", "5", conteneur, delai=60)
    return r.returncode == 0, r.stderr.strip()[-200:]


def attendre_sain(service, conf, delai_s, pas_s=1.0):
    fin = time.monotonic() + delai_s
    while True:
        res = sondes.controler_service(service, conf)
        arrete = not res[0].sain                      # conteneur ressorti aussitôt : inutile d'attendre
        if all(r.sain for r in res) or arrete or time.monotonic() > fin:
            return res
        time.sleep(pas_s)


def reparer(conf, resultats, memoire, noter):
    """Répare ce qui peut l'être. Renvoie les raisons d'escalade (liste vide si tout va bien)."""
    regle, escalades = conf["remediation"], []
    for r in resultats:
        if not r.sain and not r.reparable:
            escalades.append(f"{r.service} / {r.sonde} : {r.detail} (un redémarrage n'y changerait rien)")
    if escalades:
        return escalades                              # redémarrer effacerait des indices sans rien résoudre
    while cibles := causes(conf, resultats):
        service = cibles[0]
        c = conf["services"][service]
        if not autorise(c["conteneur"]):
            return [f"{service} : conteneur absent ou sans autorisation de redémarrage"]
        n = memoire.essais(service)
        if n >= regle["essais_max"]:
            return [f"{service} : toujours en panne après {n} redémarrages, reprise automatique arrêtée"]
        memoire.noter(service)
        ok, erreur = redemarrer(c["conteneur"])
        noter("redemarrage", service=service, essai=n + 1, sur=regle["essais_max"], ok=ok, erreur=erreur)
        time.sleep(regle["attente_s"][min(n, len(regle["attente_s"]) - 1)])
        attendre_sain(service, c, regle["delai_retour_s"])
        resultats = sondes.controler(conf)
        noter("recontrole", service=service, malades=sorted({r.service for r in resultats if not r.sain}))
        if graves := [r for r in resultats if not r.sain and not r.reparable]:
            return [f"{r.service} / {r.sonde} : {r.detail}" for r in graves]
    return [f"{r.service} / {r.sonde} : {r.detail}" for r in resultats if not r.sain]
