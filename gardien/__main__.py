"""python -m gardien controler | campagne -- <commande de test>

Codes de sortie : 0 tests réussis (ou environnement sain), 1 vrai échec de test, 2 environnement malade.
"""
import argparse
import json
import subprocess
import sys
import time
import tomllib
from dataclasses import asdict
from pathlib import Path

from . import alerte, remediation, sondes

ICI = Path(__file__).parent


class Journal:
    """Une ligne JSON par événement : lisible, et directement indexable (ELK, OpenSearch, Loki)."""

    def __init__(self, dossier):
        self.debut, self.evenements = time.monotonic(), []
        dossier.mkdir(parents=True, exist_ok=True)
        self.fichier = dossier / "journal.jsonl"

    def noter(self, evenement, **champs):
        e = {"date": sondes.maintenant(), "evenement": evenement, **champs}
        self.evenements.append(e)
        with open(self.fichier, "a") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
        utiles = (f"{k}={v}" for k, v in champs.items() if v not in ("", None))
        print(f"[gardien] {evenement}", *utiles, flush=True)


def mettre_en_etat(conf, memoire, j, moment):
    resultats = sondes.controler(conf)
    malades = [asdict(r) for r in resultats if not r.sain]
    j.noter("controle", moment=moment, sondes=len(resultats), en_echec=len(malades),
            detail=" | ".join(f"{m['service']}/{m['sonde']} : {m['detail']}" for m in malades))
    return remediation.reparer(conf, resultats, memoire, j.noter) if malades else []


def campagne(conf, commande, memoire, j):
    """Contrôle, répare si possible, teste, puis distingue un vrai échec d'une panne de l'environnement."""
    for passage in (1, 2):
        escalades = mettre_en_etat(conf, memoire, j, f"avant passage {passage}")
        if escalades:
            return "environnement malade", 2, escalades
        code = subprocess.run(commande).returncode
        j.noter("tests", passage=passage, code=code)
        if code == 0:
            return "tests réussis", 0, []
        malades = [r for r in sondes.controler(conf) if not r.sain]
        if not malades:                      # environnement sain : l'échec est réel, on ne rejoue pas
            return "échec des tests", 1, ["environnement sain pendant et après les tests"]
        j.noter("panne_pendant_les_tests", services=sorted({r.service for r in malades}))
    return "environnement malade", 2, ["panne de l'environnement pendant deux passages de suite"]


def rapport(j, verdict, raisons, envoi):
    red = [e for e in j.evenements if e["evenement"] == "redemarrage"]
    lignes = [f"# Campagne : {verdict}", "", f"- Durée : {time.monotonic() - j.debut:.1f} s",
              f"- Redémarrages : {len(red)}" + (f" ({', '.join(e['service'] for e in red)})" if red else ""),
              f"- Alerte Teams : {envoi}", ""]
    lignes += ["## À traiter", ""] + [f"- {r}" for r in raisons] + [""] if raisons else []
    lignes += ["## Déroulé", "", "| Heure (UTC) | Événement | Détail |", "|---|---|---|"]
    for e in j.evenements:
        champs = {k: v for k, v in e.items() if k not in ("date", "evenement") and v not in ("", None, [])}
        d = ", ".join(f"{k} = {v}" for k, v in champs.items())
        lignes.append(f"| {e['date'][11:19]} | {e['evenement']} | {d.replace('|', '/')} |")
    return "\n".join(lignes) + "\n"


def main(argv=None):
    a = argparse.ArgumentParser(prog="gardien", description=__doc__)
    a.add_argument("--conf", type=Path, default=ICI / "environnement.toml")
    a.add_argument("--sorties", type=Path, default=Path("rapports"))
    a.add_argument("action", choices=["controler", "campagne"])
    a.add_argument("commande", nargs="*", help="commande de test, après --")
    o = a.parse_args(argv)
    conf = tomllib.loads(o.conf.read_text())
    if o.action == "controler":                        # lecture seule : ne répare rien
        res = sondes.controler(conf)
        for r in res:
            print("OK   " if r.sain else "ÉCHEC", f"{r.service:11} {r.sonde:16} {r.detail}")
        return 0 if all(r.sain for r in res) else 2
    if not o.commande:
        a.error("indiquer la commande de test après --")
    j = Journal(o.sorties)
    memoire = remediation.Memoire(o.sorties / "redemarrages.json", conf["remediation"]["fenetre_s"])
    verdict, code, raisons = campagne(conf, o.commande, memoire, j)
    red = [e["service"] for e in j.evenements if e["evenement"] == "redemarrage"]
    envoi = "inutile"
    if code or red:
        texte = " ; ".join(raisons) or f"Environnement réparé automatiquement ({', '.join(red)})."
        faits = {"Redémarrages": len(red), "Code": code}
        envoi = alerte.envoyer(f"Campagne de tests : {verdict}", faits, texte)
    j.noter("fin", verdict=verdict, code=code, alerte=envoi)
    (o.sorties / "rapport.md").write_text(rapport(j, verdict, raisons, envoi))
    return code


if __name__ == "__main__":
    sys.exit(main())
