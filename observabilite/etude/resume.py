"""Tableau des résultats : python -m observabilite.etude.resume observabilite/etude/resultats.json"""

import json
import sys
from pathlib import Path
from statistics import median

METHODES = ("kubernetes", "metriques", "complet")


def resumer(essais: list[dict]) -> dict:
    faits = [r for r in essais if "echec" not in r]
    pannes = [r for r in faits if r["cause"]]
    temoins = [r for r in faits if not r["cause"]]
    delais = {s: [r["detection_s"][s] for r in pannes if r["detection_s"][s] is not None]
              for s in ("kubernetes", "supervision")}  # fmt: skip
    un_pod = [r for r in pannes if "un_pod" in r["panne"]]
    relies = [r["journaux_relies"] for r in faits if r.get("journaux_relies")]
    return {
        "essais": len(essais), "echecs": len(essais) - len(faits), "pannes": len(pannes),
        "temoins": len(temoins),
        "fausses_alertes": sum(bool(r["alertes"]) or r["diagnostic"]["complet"] is not None for r in temoins),
        "detectees": {s: len(v) for s, v in delais.items()},
        "delai_median_s": {s: median(v) if v else None for s, v in delais.items()},
        "delai_max_s": {s: max(v) if v else None for s, v in delais.items()},
        "bon_composant": {m: sum(r["diagnostic"][m] == r["cause"] for r in pannes) for m in METHODES},
        "bon_pod": [sum((r["traces"] or {}).get("pod") == r["pod_vise"] for r in un_pod), len(un_pod)],
        "traces_avec_journal": [sum(a for a, _ in relies), sum(b for _, b in relies)],
    }  # fmt: skip


def tableau(essais: list[dict]) -> str:
    lignes = ["| Situation | Cause réelle | État Kubernetes | Alerte | kubectl | Métriques | + traces |",
              "|---|---|---|---|---|---|---|"]  # fmt: skip
    for nom in sorted({r["panne"] for r in essais}):
        rs = [r for r in essais if r["panne"] == nom and "echec" not in r]
        if not rs:
            continue

        def delai(source, rs=rs):
            v = [r["detection_s"][source] for r in rs if r["detection_s"][source] is not None]
            return f"{median(v):.0f} s ({len(v)}/{len(rs)})" if v else "rien"

        bons = [f"{sum(r['diagnostic'][m] == r['cause'] for r in rs)}/{len(rs)}" for m in METHODES]
        lignes.append(f"| `{nom}` | {rs[0]['cause'] or 'aucune'} | {delai('kubernetes')} | "
                      f"{delai('supervision')} | {' | '.join(bons)} |")  # fmt: skip
    return "\n".join(lignes)


if __name__ == "__main__":
    donnees = json.loads(Path(sys.argv[1]).read_text())
    print(tableau(donnees))
    print(json.dumps(resumer(donnees), ensure_ascii=False, indent=1))
