"""Clients simulés : un débit fixe, réparti au hasard entre les plats."""

import os
import random
import threading
import time

import httpx

DEBIT = float(os.environ.get("DEBIT", "4"))
URL = os.environ["URL_COMMANDES"]


def client():
    # Une connexion neuve par requête : le Service répartit alors vraiment entre les pods.
    try:
        httpx.post(URL, json={"plat_id": random.randint(1, 3), "quantite": random.randint(1, 8)}, timeout=10)
    except httpx.HTTPError:
        pass


while True:
    threading.Thread(target=client, daemon=True).start()
    time.sleep(random.expovariate(DEBIT))
