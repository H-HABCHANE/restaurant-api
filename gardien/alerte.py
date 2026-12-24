"""Alerte vers Microsoft Teams (carte adaptative). L'adresse vient de l'environnement, jamais de Git."""
import json
import os
import urllib.request


def carte(titre, faits, texte):
    corps = [
        {"type": "TextBlock", "size": "Medium", "weight": "Bolder", "text": titre, "wrap": True},
        {"type": "FactSet", "facts": [{"title": k, "value": str(v)} for k, v in faits.items()]},
        {"type": "TextBlock", "text": texte, "wrap": True},
    ]
    contenu = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
               "type": "AdaptiveCard", "version": "1.4", "body": corps}
    piece = {"contentType": "application/vnd.microsoft.card.adaptive", "content": contenu}
    return {"type": "message", "attachments": [piece]}


def envoyer(titre, faits, texte, url=None):
    """Renvoie l'état de l'envoi. Une alerte qui échoue ne doit pas masquer le résultat de la campagne."""
    url = url or os.environ.get("TEAMS_WEBHOOK_URL")
    if not url:
        return "non configurée"
    corps = json.dumps(carte(titre, faits, texte)).encode()
    try:
        requete = urllib.request.Request(url, corps, {"Content-Type": "application/json"})
        with urllib.request.urlopen(requete, timeout=5) as r:
            return f"envoyée ({r.status})"
    except Exception as e:
        return f"échec ({type(e).__name__})"           # pas l'URL : elle contient un secret
