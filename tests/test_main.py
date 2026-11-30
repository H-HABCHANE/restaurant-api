import pandas as pd
from fastapi.testclient import TestClient

from app.main import INFO_MODELE, MODELE, app

client = TestClient(app)


def test_health_repond_ok():
    reponse = client.get("/health")
    assert reponse.status_code == 200
    assert reponse.json() == {"status": "ok"}


def test_liste_des_plats():
    reponse = client.get("/plats")
    assert reponse.status_code == 200
    assert len(reponse.json()) == 3


def test_plat_existant():
    reponse = client.get("/plats/1")
    assert reponse.status_code == 200
    assert reponse.json()["nom"] == "Couscous"


def test_plat_inconnu_renvoie_404():
    reponse = client.get("/plats/99")
    assert reponse.status_code == 404


def test_metrics_compte_les_requetes():
    client.get("/plats/2")
    texte = client.get("/metrics").text
    assert "http_requests_total" in texte
    # le label route garde le modèle, pas l'identifiant réel
    assert 'route="/plats/{plat_id}"' in texte
    assert 'route="/plats/2"' not in texte


SAMEDI_SOIR = {"heure": 20, "jour": "samedi", "nb_plats": 4, "commandes_en_cours": 12}


def test_prediction_egale_au_modele():
    # Les tests vérifient la tuyauterie de l'API, quelle que soit la version du modèle.
    # La qualité du modèle, elle, est jugée par ml/porte_qualite.py.
    reponse = client.post("/predire-attente", json=SAMEDI_SOIR)
    assert reponse.status_code == 200
    corps = reponse.json()
    attendu = float(MODELE.predict(pd.DataFrame([SAMEDI_SOIR]))[0])
    assert corps["attente_minutes"] == round(attendu, 1)
    assert 10 < corps["attente_minutes"] < 80  # ordre de grandeur plausible
    assert corps["version_modele"] == INFO_MODELE["version"]


def test_coup_de_feu_allonge_l_attente():
    calme = client.post("/predire-attente", json={**SAMEDI_SOIR, "heure": 16}).json()["attente_minutes"]
    rush = client.post("/predire-attente", json=SAMEDI_SOIR).json()["attente_minutes"]
    assert rush > calme


def test_jour_inconnu_refuse():
    reponse = client.post("/predire-attente", json={**SAMEDI_SOIR, "jour": "Samedi"})
    assert reponse.status_code == 422


def test_heure_hors_service_refusee():
    reponse = client.post("/predire-attente", json={**SAMEDI_SOIR, "heure": 3})
    assert reponse.status_code == 422


def test_champ_manquant_refuse():
    incomplet = {cle: valeur for cle, valeur in SAMEDI_SOIR.items() if cle != "nb_plats"}
    reponse = client.post("/predire-attente", json=incomplet)
    assert reponse.status_code == 422


def test_fiche_du_modele():
    reponse = client.get("/modele")
    assert reponse.status_code == 200
    fiche = reponse.json()
    assert fiche["alias"] == "production"
    assert fiche["git_modifie"] == "False"


def test_attente_reelle_mesure_l_erreur():
    reponse = client.post("/attente-reelle", json={**SAMEDI_SOIR, "attente_reelle_minutes": 35.0})
    assert reponse.status_code == 200
    corps = reponse.json()
    # erreur = |prédiction - réalité|, quelle que soit la prédiction du modèle en service
    assert abs(corps["erreur_minutes"] - abs(corps["attente_predite"] - 35.0)) <= 0.1
    assert "erreur_absolue_minutes_count" in client.get("/metrics").text


def test_entree_hors_plage_comptee():
    client.post("/predire-attente", json={**SAMEDI_SOIR, "commandes_en_cours": 30})
    texte = client.get("/metrics").text
    assert 'entree_hors_plage_total{champ="commandes_en_cours"}' in texte
    assert "entree_commandes_en_cours_bucket" in texte
