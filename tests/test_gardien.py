"""Règles du gardien, sans Docker : les sondes et les redémarrages sont simulés."""
import json
import sys
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from gardien import __main__ as g
from gardien import alerte, remediation, sondes
from gardien.sondes import Resultat

CONF = {
    "remediation": {"essais_max": 3, "fenetre_s": 100, "attente_s": [0], "delai_retour_s": 0},
    "services": {"base": {"conteneur": "b", "sondes": []}, "api": {"conteneur": "a", "sondes": []},
                 "passerelle": {"conteneur": "p", "depend_de": ["api"], "sondes": []}},
}


class Monde:
    """Services simulés : malades, et ceux qu'un redémarrage guérit."""

    def __init__(self, monkeypatch, malades=(), curables=(), graves=(), autorises=("a", "b", "p")):
        self.malades, self.curables, self.graves = set(malades), set(curables), set(graves)
        self.redemarrages = []
        nom = {"a": "api", "b": "base", "p": "passerelle"}

        def controler(conf):
            res = [Resultat(s, "http", s not in self.malades, "") for s in conf["services"]]
            return res + [Resultat(s, "disque", False, "plein", False) for s in self.graves]

        def redemarrer(conteneur):
            self.redemarrages.append(nom[conteneur])
            if nom[conteneur] in self.curables:
                self.malades.discard(nom[conteneur])
            if "api" not in self.malades and "suit" in self.curables:
                self.malades.discard("passerelle")
            return True, ""
        monkeypatch.setattr(sondes, "controler", controler)
        monkeypatch.setattr(remediation, "redemarrer", redemarrer)
        monkeypatch.setattr(remediation, "autorise", lambda c: c in autorises)
        monkeypatch.setattr(remediation, "attendre_sain", lambda *a: None)


@pytest.fixture
def lancer(tmp_path):
    def f(commande):
        j = g.Journal(tmp_path)
        memoire = remediation.Memoire(tmp_path / "r.json", CONF["remediation"]["fenetre_s"])
        return g.campagne(CONF, commande, memoire, j)[:2]
    return f


OK, KO = [sys.executable, "-c", ""], [sys.executable, "-c", "raise SystemExit(1)"]


def test_environnement_sain_aucun_redemarrage(monkeypatch, lancer):
    m = Monde(monkeypatch)
    assert lancer(OK) == ("tests réussis", 0) and m.redemarrages == []


def test_on_repare_la_cause_pas_la_consequence(monkeypatch, lancer):
    m = Monde(monkeypatch, malades=["api", "passerelle"], curables=["api", "suit"])
    assert lancer(OK)[1] == 0 and m.redemarrages == ["api"]


def test_arret_apres_trois_essais_meme_si_on_relance_le_gardien(monkeypatch, lancer):
    m = Monde(monkeypatch, malades=["api"])
    assert lancer(OK) == ("environnement malade", 2) and m.redemarrages == ["api"] * 3
    assert lancer(OK)[1] == 2 and len(m.redemarrages) == 3


def test_la_limite_expire_avec_la_fenetre(tmp_path):
    t = [1000.0]
    m = remediation.Memoire(tmp_path / "r.json", 100, lambda: t[0])
    m.noter("api")
    assert m.essais("api") == 1
    t[0] += 101
    assert m.essais("api") == 0


def test_disque_plein_jamais_de_redemarrage(monkeypatch, lancer):
    m = Monde(monkeypatch, malades=["api"], curables=["api"], graves=["base"])
    assert lancer(OK)[1] == 2 and m.redemarrages == []


def test_sans_autorisation_rien_n_est_touche(monkeypatch, lancer):
    m = Monde(monkeypatch, malades=["api"], curables=["api"], autorises=())
    assert lancer(OK)[1] == 2 and m.redemarrages == []


def test_vrai_echec_de_test_jamais_rejoue(monkeypatch, lancer, tmp_path):
    Monde(monkeypatch)
    assert lancer(KO) == ("échec des tests", 1)
    lignes = [json.loads(li) for li in (tmp_path / "journal.jsonl").read_text().splitlines()]
    assert sum(e["evenement"] == "tests" for e in lignes) == 1


def test_dependances_en_boucle_ne_bloquent_pas():
    conf = {"services": {"a": {"depend_de": ["b"]}, "b": {"depend_de": ["a"]}}}
    remediation.causes(conf, [Resultat("a", "http", False, "")])


def test_une_sonde_en_erreur_est_un_echec_pas_un_plantage(monkeypatch):
    def panne(*a, **k):
        raise urllib.error.URLError("refusé")
    monkeypatch.setitem(sondes.SONDES, "http", panne)
    r = sondes.lancer("api", "a", {"type": "http", "url": "x"})
    assert not r.sain and "URLError" in r.detail


def test_sonde_http_verifie_le_contenu():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"page de maintenance")

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{s.server_port}"
    assert sondes.http(url)[0] and not sondes.http(url, "Couscous")[0]
    s.shutdown()


def test_alerte_en_echec_ne_leve_pas_et_ne_revele_pas_l_adresse(monkeypatch):
    monkeypatch.delenv("TEAMS_WEBHOOK_URL", raising=False)
    assert alerte.envoyer("t", {}, "x") == "non configurée"
    assert "secret" not in alerte.envoyer("t", {}, "x", "http://127.0.0.1:9/secret")
