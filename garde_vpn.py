"""Détection d'un VPN actif sur le poste Windows (le poste ne communique pas avec le serveur tant qu'un VPN est actif).

Deux signaux, sans dépendance supplémentaire :
1) les connexions VPN intégrées à Windows (Get-VpnConnection : état « Connected ») ;
2) les cartes réseau VPN en service (OpenVPN/TAP, WireGuard/Wintun, NordLynx, Cisco, Fortinet, Palo Alto, Proton, Mullvad, Surfshark, ExpressVPN, Hamachi…).
Limite : un VPN dont la carte porte un nom inhabituel peut passer. Le serveur contrôle aussi l'adresse IP à chaque pointage.
"""
import os
import subprocess
import sys

MOTS_CARTES = ("TAP-Windows", "TAP-NordVPN", "Wintun", "WireGuard", "NordLynx", "OpenVPN", "Fortinet", "AnyConnect", "Cisco", "Palo Alto", "PANGP",
               "ProtonVPN", "Mullvad", "Surfshark", "ExpressVPN", "Hamachi", "SoftEther", "Windscribe", "CyberGhost", "Private Internet Access", "VPN")

_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$v=@(Get-VpnConnection | Where-Object {$_.ConnectionStatus -eq 'Connected'} | ForEach-Object {$_.Name});"
    "$a=@(Get-NetAdapter | Where-Object {$_.Status -eq 'Up'} | ForEach-Object {$_.InterfaceDescription + '|' + $_.Name});"
    "'V:' + ($v -join ';'); 'A:' + ($a -join ';')"
)


def analyser(sortie):
    """Texte de PowerShell -> nom du VPN détecté, ou None. Séparé de l'appel système pour pouvoir être testé."""
    for ligne in (sortie or "").splitlines():
        ligne = ligne.strip()
        if ligne.startswith("V:") and ligne[2:].strip():
            return ligne[2:].split(";")[0].strip()
        if ligne.startswith("A:"):
            for carte in ligne[2:].split(";"):
                if any(m.lower() in carte.lower() for m in MOTS_CARTES):
                    return carte.split("|")[0].strip() or "VPN"
    return None


def vpn_actif():
    """Nom du VPN actif, ou None (aussi None si on ne peut pas savoir : ne jamais bloquer à tort sur une erreur d'outil)."""
    if sys.platform != "win32" or os.environ.get("ERP_SANS_GARDE_VPN") == "1":
        return None
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT], capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return analyser(r.stdout)
    except Exception:  # noqa: BLE001
        return None


PAGE_VPN = """<!doctype html><meta charset="utf-8"><title>ERP GROUPE ACTIFSYS</title>
<body style="font-family:system-ui,sans-serif;background:#f4f5f4;color:#0f172a;display:grid;place-items:center;height:100vh;margin:0">
<div style="max-width:480px;text-align:center;padding:24px"><h2>VPN détecté</h2>
<p>Pour des raisons de sécurité et de contrôle de présence, l'application ne communique pas avec le serveur tant qu'un VPN est actif sur cet ordinateur.</p>
<p><b>Désactivez le VPN</b> : l'application reprend toute seule en quelques secondes.</p></div></body>"""
