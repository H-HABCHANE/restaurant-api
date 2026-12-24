"""Contrôles de l'environnement. Chaque sonde renvoie (sain, détail), sans jamais lever d'exception."""
import os
import socket
import subprocess
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass
class Resultat:
    service: str
    sonde: str
    sain: bool
    detail: str
    # Un redémarrage peut-il aider ? Non pour un disque plein ou un journal critique : il faut un humain.
    reparable: bool = True


def docker(*args, delai=20):
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=delai)


def http(url, contient="", delai=4):
    with urllib.request.urlopen(url, timeout=delai) as r:
        corps = r.read(100_000).decode("utf-8", "replace")
    return contient in corps, f"HTTP {r.status}" + ("" if contient in corps else f", « {contient} » absent")


def tcp(hote, port, delai=3):
    with socket.create_connection((hote, port), delai):
        return True, f"port {port} ouvert"


def dns(nom):
    return True, f"{nom} = {socket.getaddrinfo(nom, None)[0][4][0]}"


def commande(conteneur, commande):
    r = docker("exec", conteneur, *commande, delai=8)
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-200:] or f"code {r.returncode}"


def disque(conteneur, chemin, max_pourcent):
    r = docker("exec", conteneur, "df", "-P", chemin, delai=8)
    if r.returncode:
        return False, r.stderr.strip()[-200:]
    p = int(r.stdout.splitlines()[-1].split()[4].rstrip("%"))
    return p <= max_pourcent, f"{chemin} rempli à {p} % (maximum {max_pourcent} %)"


def memoire(conteneur, max_pourcent):
    r = docker("stats", "--no-stream", "--format", "{{.MemPerc}}", conteneur)
    if r.returncode or not r.stdout.strip():
        return False, r.stderr.strip()[-200:] or "mesure absente"
    p = float(r.stdout.strip().rstrip("%"))
    return p <= max_pourcent, f"mémoire à {p:.0f} % de la limite (maximum {max_pourcent} %)"


def journal(conteneur, motifs, depuis_s):
    """Seulement depuis le dernier démarrage : une erreur déjà réparée ne doit plus bloquer."""
    debut = docker("inspect", "--format", "{{.State.StartedAt}}", conteneur).stdout.strip()
    recent = (datetime.now(UTC) - timedelta(seconds=depuis_s)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    r = docker("logs", "--since", max(debut, recent), conteneur)
    lignes = [li for li in (r.stdout + r.stderr).splitlines() if any(m in li for m in motifs)]
    return not lignes, f"{len(lignes)} ligne(s) critique(s)" + (f" : {lignes[-1][:160]}" if lignes else "")


def charge(max_par_coeur):
    c = os.getloadavg()[0] / (os.cpu_count() or 1)
    return c <= max_par_coeur, f"charge {c:.2f} par cœur (maximum {max_par_coeur})"


def memoire_machine(min_libre_mo):
    with open("/proc/meminfo") as f:
        libre = next(int(li.split()[1]) // 1024 for li in f if li.startswith("MemAvailable"))
    return libre >= min_libre_mo, f"{libre} Mo disponibles (minimum {min_libre_mo})"


SONDES = {f.__name__: f for f in
          (http, tcp, dns, commande, disque, memoire, journal, charge, memoire_machine)}
DANS_CONTENEUR = {"commande", "disque", "memoire", "journal"}
NON_REPARABLES = {"disque", "journal", "dns", "charge", "memoire_machine"}


def lancer(service, conteneur, spec):
    spec = dict(spec)
    nom = spec.pop("type")
    if nom in DANS_CONTENEUR:
        spec["conteneur"] = conteneur
    try:
        sain, detail = SONDES[nom](**spec)
    except Exception as e:  # une sonde qui échoue est une information, pas un plantage du gardien
        sain, detail = False, f"{type(e).__name__} : {e}"
    return Resultat(service, nom, sain, detail, nom not in NON_REPARABLES)


def etat_conteneur(service, conteneur):
    r = docker("inspect", "--format", "{{.State.Status}} (code {{.State.ExitCode}})", conteneur)
    etat = r.stdout.strip() or "conteneur introuvable"
    return Resultat(service, "conteneur", etat.startswith("running"), etat)


def controler_service(service, conf):
    """État du conteneur d'abord : s'il est arrêté, les autres sondes n'apprendraient rien de plus."""
    etat = etat_conteneur(service, conf["conteneur"])
    if not etat.sain:
        return [etat]
    return [etat] + [lancer(service, conf["conteneur"], s) for s in conf["sondes"]]


def controler(conf):
    res = [lancer("machine", None, s) for s in conf.get("machine", {}).get("sondes", [])]
    for service, c in conf["services"].items():
        res += controler_service(service, c)
    return res


def maintenant():
    return datetime.now(UTC).isoformat(timespec="milliseconds")
