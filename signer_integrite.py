#!/usr/bin/env python3
"""
Signe la liste d'intégrité d'une installation fabriquée (édition complète) : écrit manifeste_integrite.json à la racine du dossier.

Usage (fabrication, après PyInstaller) :  INTEGRITE_CLE_PRIVEE_B64=<clé PEM en base64> python signer_integrite.py dist/ERP-Compta-Logistique
La clé privée vient d'un secret GitHub et n'est jamais écrite sur disque ni affichée. Le contrôle correspondant est dans
licences/integrite.py (backend) et est appelé par app.py au démarrage.

Fichiers couverts : tout ce qui se trouve directement à la racine du dossier (l'exécutable) et tout dossier « erp_project » (modules compilés
du serveur, réglages, filigrane de la livraison). Les dossiers __pycache__ sont ignorés.
"""
import base64
import hashlib
import json
import os
import sys

from cryptography.hazmat.primitives import serialization

NOM_MANIFESTE = "manifeste_integrite.json"


def charge_canonique(fichiers):
    return json.dumps(fichiers, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def empreinte(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


def lister(racine):
    fichiers = {}
    for dossier, sous_dossiers, noms in os.walk(racine):
        sous_dossiers[:] = [d for d in sous_dossiers if d != "__pycache__"]
        relatif_dossier = os.path.relpath(dossier, racine)
        parties = [] if relatif_dossier == "." else relatif_dossier.split(os.sep)
        if parties and "erp_project" not in parties:
            continue  # dossiers tiers (bibliothèques Python, WebKit, etc.) : hors périmètre
        for nom in noms:
            if nom == NOM_MANIFESTE or nom.endswith(".pyc"):
                continue
            chemin = os.path.join(dossier, nom)
            if os.path.islink(chemin):
                continue
            fichiers["/".join(parties + [nom])] = empreinte(chemin)
    return fichiers


def main():
    if len(sys.argv) != 2 or not os.path.isdir(sys.argv[1]):
        sys.exit("Usage : signer_integrite.py <dossier_installation>")
    racine = sys.argv[1]
    brut = os.environ.get("INTEGRITE_CLE_PRIVEE_B64", "").strip()
    if not brut:
        sys.exit("INTEGRITE_CLE_PRIVEE_B64 absent : impossible de signer l'installation.")
    cle = serialization.load_pem_private_key(base64.b64decode(brut), password=None)
    fichiers = lister(racine)
    if len(fichiers) < 50:
        sys.exit(f"Seulement {len(fichiers)} fichier(s) couverts : dossier inattendu, signature refusée.")
    signature = cle.sign(charge_canonique(fichiers))
    with open(os.path.join(racine, NOM_MANIFESTE), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "fichiers": fichiers, "signature": base64.urlsafe_b64encode(signature).decode("ascii")}, f)
    print(f"Liste d'intégrité signée : {len(fichiers)} fichiers.")


if __name__ == "__main__":
    main()
