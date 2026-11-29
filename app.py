"""
Coquille desktop de l'ERP Compta & Logistique — version avec mode offline
ET mode réseau local (bureau partagé sans internet).

Trois modes possibles, testés dans cet ordre à chaque démarrage :

1. CLIENT RÉSEAU LOCAL : si config["serveur_local_url"] est renseignée et
   qu'un collègue a déjà démarré son poste en mode SERVEUR LOCAL sur le
   même réseau (WiFi/Ethernet du bureau), ce poste s'y connecte directement
   comme client léger — aucune base locale, aucune synchro différée : on
   travaille en temps réel sur LA MÊME base que le collègue serveur.

2. EN LIGNE : si internet est disponible (et qu'aucun serveur local n'a
   répondu), connexion directe à Render, comme aujourd'hui.

3. ISOLÉ (ou SERVEUR LOCAL) : sinon, démarre un serveur Django local sur
   une base SQLite locale. Si config["role_reseau"] == "serveur_local",
   ce serveur écoute sur TOUTES les interfaces réseau (0.0.0.0) pour que
   d'autres postes du bureau puissent s'y connecter en mode 1 — sinon il
   n'écoute que localement (isolé, synchronisation différée par internet
   via sync_worker.py quand la connexion revient).

Configuration : voir config.json. Champs pertinents pour le mode réseau
local :
  "role_reseau"       : "auto" (défaut) | "serveur_local" | "isole"
  "serveur_local_url" : ex "http://192.168.1.42:8813" — adresse du poste
                        collègue à essayer en priorité si configuré en
                        serveur_local ce jour-là. Laisser vide si sans objet.

ATTENTION SÉCURITÉ : le mode serveur_local écoute sur tout le réseau local
(0.0.0.0) — à n'utiliser que sur un réseau de confiance (bureau, domicile),
jamais sur un WiFi public, et jamais avec le port ouvert vers internet
(pas de redirection de port sur la box/routeur).

CORRECTIF CONNEXION AUTOMATIQUE HORS LIGNE (voir _url_avec_token ci-dessous) :
Avant ce correctif, le token sauvegardé lors d'une connexion en ligne était
réinjecté dans la page APRÈS son chargement complet (sur l'événement pywebview
"loaded", via window.evaluate_js). Le problème : React (AuthContext) lit déjà
localStorage et décide qu'aucun utilisateur n'est connecté AVANT que cette
injection tardive n'ait lieu — donc la page de connexion s'affichait à chaque
fois en mode hors ligne, même après une connexion en ligne réussie suivie
d'une déconnexion internet propre. Le token est maintenant transmis dans
l'URL de la fenêtre (paramètres de requête) DÈS SA CRÉATION, et
erp-frontend/src/main.jsx le récupère et l'écrit dans localStorage AVANT le
tout premier rendu de React — donc avant qu'AuthContext ne le lise.

CORRECTIF N°2 — LA VRAIE CAUSE DES DONNÉES VIDES HORS LIGNE :
Le registre de synchronisation (erp_project/synchro/registry.py::REFERENTIEL)
prévoit bien de rapatrier utilisateurs.Utilisateur, licences.Licence,
comptes.Tiers, comptes.CompteComptable, etc. vers la base locale PENDANT que
le poste est en ligne (sync_worker.py, toutes les 60s), pour que tout soit
déjà là au moment de basculer hors ligne. Mais ce mécanisme ne pouvait
JAMAIS fonctionner : le serveur Django local (127.0.0.1:8813), qui est la
DESTINATION de cette synchro, n'était démarré qu'en Mode 3 (hors ligne) —
jamais en Mode 2 (en ligne). Le worker de synchro tournait donc dans le
vide : ses requêtes vers 127.0.0.1:8813 échouaient silencieusement (personne
n'écoutait), la base locale restait perpétuellement vide, et donc :
  - aucun utilisateur local -> le token, même bien injecté, était rejeté
    (401) dès qu'une requête locale tentait de l'authentifier ;
  - aucun Tiers / CompteComptable -> pages bloquées sur "Chargement..." une
    fois hors ligne, puisqu'il n'y avait tout simplement rien à charger.
Le Mode 2 démarre maintenant, lui aussi, le serveur Django local en tâche de
fond (invisible : la fenêtre affichée continue de pointer vers Render) —
juste pour que la synchro ait enfin un endroit où écrire pendant que vous
travaillez en ligne.

CORRECTIF N°3 — PLUS AUCUN SECRET PARTAGÉ :
Avant, une DJANGO_SECRET_KEY identique à celle de Render était écrite en dur
ici (et donc publique). Désormais les jetons de connexion sont signés par
Render avec une clé PRIVÉE RSA qui ne quitte jamais Render ; ce programme
n'embarque que la clé PUBLIQUE (config/jwt_cles.py côté backend), qui ne
permet que de vérifier. La DJANGO_SECRET_KEY locale est un secret aléatoire
propre à chaque poste, créé au premier lancement dans le dossier de données
de l'application et jamais partagé.
"""
import json
import os
import socket
import sys
import threading
import time
from urllib.parse import urlencode, urlparse
import webview


def _rediriger_sorties_vers_journal():
    """
    Version installee (sans fenetre de console) : stdout/stderr n'existent pas
    (None) sous Windows en mode fenetre -> tout print()/logging planterait.
    On les redirige vers un fichier journal %APPDATA%\\LoubaERP\\erp.log,
    utile aussi pour le support en cas de probleme chez un client.
    """
    if not getattr(sys, "frozen", False):
        return
    try:
        from pathlib import Path
        if os.name == "nt":
            base = Path(os.environ.get("APPDATA", str(Path.home()))) / "LoubaERP"
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support" / "LoubaERP"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "LoubaERP"
        base.mkdir(parents=True, exist_ok=True)
        journal = base / "erp.log"
        if journal.exists() and journal.stat().st_size > 2_000_000:
            journal.replace(base / "erp.log.old")
        flux = open(journal, "a", encoding="utf-8", errors="replace", buffering=1)
    except Exception:
        flux = open(os.devnull, "w")
    if sys.stdout is None or os.name == "nt":
        sys.stdout = flux
    if sys.stderr is None or os.name == "nt":
        sys.stderr = flux


_rediriger_sorties_vers_journal()

if sys.platform.startswith("linux") and os.geteuid() == 0:
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox")

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
DJANGO_LOCAL_PORT = 8813
DJANGO_LOCAL_URL = f"http://127.0.0.1:{DJANGO_LOCAL_PORT}"

def _dossier_donnees():
    """Même emplacement que config.settings_offline (dossier AppData/LoubaERP)."""
    from pathlib import Path
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", str(Path.home()))) / "LoubaERP"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "LoubaERP"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "LoubaERP"


def _secret_django_local():
    """
    Secret Django propre à CE poste : aléatoire, créé une fois, conservé dans le
    dossier de données (lisible par l'utilisateur du poste uniquement). Il sert
    au chiffrement local et aux signatures internes, jamais à l'authentification
    auprès de Render.
    """
    import secrets
    dossier = _dossier_donnees()
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / "secret_django.key"
    try:
        valeur = chemin.read_text(encoding="utf-8").strip()
        if len(valeur) >= 40:
            return valeur
    except OSError:
        pass
    valeur = secrets.token_urlsafe(64)
    tmp = chemin.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(valeur)
    os.replace(tmp, chemin)
    return valeur


DEFAULT_CONFIG = {
    "url": "https://erp-louba-frontend.onrender.com",
    "serveur_backend": "https://erp-louba-backend.onrender.com",
    "title": "ERP Comptabilité & Logistique",
    "width": 1400,
    "height": 900,
    "min_width": 1024,
    "min_height": 700,
    "device_id": None,
    "role_reseau": "auto",       # "auto" | "serveur_local" | "isole"
    "serveur_local_url": "",     # ex: "http://192.168.1.42:8813"
    # "complete" (défaut) : bascule automatique en ligne/hors-ligne + synchro
    # en tâche de fond (comportement historique, voir main()).
    # "offline_pur" : ne tente JAMAIS automatiquement une connexion internet
    # ni de synchronisation en arrière-plan -- démarre toujours directement
    # en local. Un bouton "Se connecter en ligne" (menu Aide, voir
    # MenuBar.jsx) ouvre une fenêtre séparée vers Render UNIQUEMENT quand
    # l'utilisateur le demande explicitement ; aucune synchro automatique
    # n'a lieu même après cette connexion manuelle. Voir build_offline_pur.py.
    "type_installation": "complete",   # "complete" | "offline_pur"
}

_compteur_fenetres = 0
MAX_FENETRES = 8   # nombre maximal de fenêtres ouvertes en même temps


def charger_config():
    config = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                config.update(json.load(f))
        except (json.JSONDecodeError, OSError) as e:
            print(f"Avertissement : config.json illisible ({e}), utilisation des valeurs par défaut.")
    if os.environ.get("ERP_URL"):
        config["url"] = os.environ["ERP_URL"]
    return config


def _device_id(config):
    if config.get("device_id"):
        return config["device_id"]
    return f"{socket.gethostname()}-{os.name}"


def adresse_joignable(url, timeout=2):
    """Test générique : le serveur derrière cette URL répond-il ? Utilisé
    aussi bien pour tester internet (Render) que le serveur local du bureau."""
    try:
        hote = urlparse(url).hostname
        port = urlparse(url).port or (443 if url.startswith("https") else 80)
        socket.create_connection((hote, port), timeout=timeout)
        return True
    except (OSError, ValueError):
        return False


def internet_disponible(hote_url, timeout=3):
    return adresse_joignable(hote_url, timeout=timeout)


def obtenir_ip_locale():
    """
    Astuce classique pour obtenir l'adresse IP de la machine SUR LE RÉSEAU
    LOCAL (pas 127.0.0.1) sans dépendance externe : ouvre une connexion UDP
    (aucune donnée réellement envoyée) vers une adresse publique, puis lit
    l'adresse locale que le système a choisie pour cette route.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _chemin_token():
    nom_app = "LoubaERP"
    if os.name == "nt":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
        dossier = os.path.join(base, nom_app)
    elif sys.platform == "darwin":
        dossier = os.path.join(os.path.expanduser("~"), "Library", "Application Support", nom_app)
    else:
        base = os.environ.get("XDG_DATA_HOME", os.path.join(os.path.expanduser("~"), ".local", "share"))
        dossier = os.path.join(base, nom_app)
    os.makedirs(dossier, exist_ok=True)
    chemin = os.path.join(dossier, "token.json")
    os.environ["ERP_TOKEN_PATH"] = chemin
    return chemin


def _charger_token_local():
    chemin = _chemin_token()
    if os.path.exists(chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return None
    return None


def _arreter_avec_message(titre, message):
    """Affiche un message bloquant (boîte Windows, sinon console) puis quitte : l'installation n'est plus celle fournie par l'éditeur."""
    print(f"[intégrité] {titre} : {message}")
    try:
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, titre, 0x10)
    except Exception:  # noqa: BLE001 - la console suffit
        pass
    sys.exit(1)


def demarrer_django_local(host="127.0.0.1"):
    """
    Lance le backend Django en mode offline (settings_offline) via waitress.
    host="0.0.0.0" en mode serveur_local pour accepter les connexions des
    autres postes du bureau ; host="127.0.0.1" en mode isolé (personne
    d'autre ne doit pouvoir s'y connecter).
    """
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings_offline"
    # Voir correctif n°3 en tête de fichier : secret aléatoire propre au poste.
    # setdefault : un opérateur peut imposer le sien via l'environnement.
    os.environ.setdefault("DJANGO_SECRET_KEY", _secret_django_local())
    if host == "0.0.0.0":
        # Nécessaire pour que Django accepte les requêtes venant d'autres
        # machines du réseau (sinon DisallowedHost) — sûr uniquement parce
        # que ce serveur n'écoute que sur le réseau local, jamais exposé à
        # internet (voir avertissement sécurité en haut de ce fichier).
        os.environ["ERP_ALLOWED_HOSTS_SUPPLEMENTAIRES"] = "*"

    erp_project_dir = os.path.join(BASE_DIR, "erp_project")
    sys.path.insert(0, erp_project_dir)

    # Intégrité de l'installation (édition complète) : la liste signée à la fabrication doit correspondre aux fichiers présents.
    # Un fichier modifié ou supprimé arrête le démarrage avec un message clair (voir licences/integrite.py). Ignoré hors exécutable fabriqué.
    if getattr(sys, "frozen", False):
        try:
            from licences.integrite import IntegriteRompue, controler_installation
            controler_installation(BASE_DIR)
        except IntegriteRompue as e:
            _arreter_avec_message("Installation modifiée", str(e))

    import django
    django.setup()

    from django.core.management import call_command
    print("[offline] Vérification / création de la base locale...")
    call_command("migrate", interactive=False, verbosity=0)
    print("[offline] Base locale prête.")

    # Sauvegarde automatique locale : une copie vérifiée au plus toutes les 20 h (au démarrage puis en tâche de fond),
    # gardée 30 jours dans %APPDATA%\\LoubaERP\\sauvegardes. Restaurable depuis Administration > Sauvegarde et restauration.
    def _sauvegarde_auto_locale():
        import glob
        import time
        dossier = str(_dossier_donnees() / "sauvegardes")
        os.environ.setdefault("SAUVEGARDE_DOSSIER", dossier)
        os.environ.setdefault("SAUVEGARDE_CONSERVER_JOURS", "30")
        while True:
            try:
                recentes = [f for f in glob.glob(os.path.join(dossier, "sauvegarde_*.zip*")) if time.time() - os.path.getmtime(f) < 20 * 3600]
                if not recentes:
                    call_command("sauvegarde_auto", verbosity=0)
            except Exception as e:  # ne jamais bloquer l'application pour une sauvegarde
                print(f"[offline] Sauvegarde automatique impossible : {e}")
            time.sleep(6 * 3600)

    threading.Thread(target=_sauvegarde_auto_locale, daemon=True).start()

    from waitress import serve
    from config.wsgi import application

    def _run():
        serve(application, host=host, port=DJANGO_LOCAL_PORT)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()

    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", DJANGO_LOCAL_PORT), timeout=0.5)
            break
        except OSError:
            time.sleep(0.2)


class Api:
    def __init__(self, config):
        self.config = config

    def nouvelle_fenetre(self, url=None):
        """
        Ouvre une nouvelle fenêtre indépendante de l'application. `url` (facultative) est la page à y afficher ;
        elle n'est acceptée que si elle pointe vers le même serveur que la fenêtre d'origine (en ligne, serveur local
        ou poste voisin) -- jamais vers un site quelconque. Les fenêtres partagent la même session de connexion.
        """
        global _compteur_fenetres
        if _compteur_fenetres + 1 >= MAX_FENETRES:
            return False
        cible = self._url_autorisee(url) or self.config["url"]
        _compteur_fenetres += 1
        titre = f"{self.config['title']} — Fenêtre {_compteur_fenetres + 1}"
        creer_fenetre(self.config, titre, url=_url_avec_token(cible, _charger_token_local()))
        return True

    def _url_autorisee(self, url):
        if not url or not isinstance(url, str):
            return None
        from urllib.parse import urlparse
        try:
            demande = urlparse(url)
            if demande.scheme not in ("http", "https") or not demande.hostname:
                return None
            autorises = {"127.0.0.1", "localhost"}
            for base in (self.config.get("url"), self.config.get("serveur_local_url"), DJANGO_LOCAL_URL):
                if base:
                    h = urlparse(base).hostname
                    if h:
                        autorises.add(h)
            return url if demande.hostname in autorises else None
        except ValueError:
            return None

    def enregistrer_token(self, access=None, refresh=None):
        donnees = _charger_token_local() or {}
        if access:
            donnees["access"] = access
        if refresh:
            donnees["refresh"] = refresh
        with open(_chemin_token(), "w", encoding="utf-8") as f:
            json.dump(donnees, f)
        return True

    def connecter_en_ligne(self):
        """
        Appelé depuis le frontend (menu Aide -> "Se connecter en ligne"),
        pensé pour le mode offline_pur : ouvre une fenêtre séparée pointant
        vers Render, à la demande explicite de l'utilisateur. Ne démarre
        jamais de synchro automatique -- l'utilisateur travaille ensuite
        normalement dans cette fenêtre en ligne (ex: gérer sa licence), qui
        se ferme simplement quand il a terminé.
        """
        if not internet_disponible(self.config["serveur_backend"]):
            return {"ok": False, "detail": "Aucune connexion internet détectée."}
        titre = f"{self.config['title']} — En ligne"
        creer_fenetre(self.config, titre, url=self.config["url"])
        return {"ok": True}

    def synchroniser_maintenant(self):
        """
        Appelé depuis le frontend (menu Aide -> "Synchroniser maintenant").
        Déclenche UNE SEULE synchronisation (push des documents en attente +
        pull du référentiel -- utilisateurs, tiers, comptes, licence...) avec
        Render, puis s'arrête : pas de boucle, pas de répétition automatique
        (voir sync_worker.synchroniser_une_fois, utilisé aussi par la boucle
        du mode "complete"). C'est le seul moyen, en mode offline_pur, de
        faire apparaître un compte/des données dans la base locale -- à
        utiliser au moins une fois après "Se connecter en ligne", avant de
        pouvoir se connecter localement en étant totalement hors-ligne.
        """
        if not internet_disponible(self.config["serveur_backend"]):
            return {"ok": False, "detail": "Aucune connexion internet détectée."}
        from sync_worker import synchroniser_une_fois
        try:
            synchroniser_une_fois(
                self.config["serveur_backend"], DJANGO_LOCAL_URL, _device_id(self.config)
            )
        except Exception as e:
            return {"ok": False, "detail": f"Échec de la synchronisation : {e}"}
        return {"ok": True}

    def nom_utilisateur_windows(self):
        """
        Pour l'assistant de premier démarrage (PremierDemarragePage.jsx,
        option "Utiliser le compte Windows de ce poste") : renvoie le nom de
        la session Windows/OS courante, pour pré-remplir le champ nom
        d'utilisateur. Ne renvoie jamais d'erreur -- une chaîne vide laisse
        simplement le champ à remplir manuellement.
        """
        import getpass
        try:
            return getpass.getuser()
        except Exception:
            return ""

    def valider_compte_central(self, identifiant, mot_de_passe):
        """
        Pour l'assistant de premier démarrage, option "Rattacher un compte
        existant" : vérifie les identifiants directement auprès du serveur
        central (Render) depuis Python -- et non depuis le frontend --
        pour éviter tout problème de CORS lorsque la page est servie
        localement (127.0.0.1:8813 en hors-ligne). Renvoie le profil complet
        si valide ; le frontend s'en sert ensuite pour créer la copie locale
        de ce compte (voir demarrage/views.py côté Django local).
        """
        import requests
        if not internet_disponible(self.config["serveur_backend"]):
            return {"ok": False, "detail": "Aucune connexion internet détectée."}
        try:
            reponse = requests.post(
                f"{self.config['serveur_backend']}/api/auth/token/",
                json={"username": identifiant, "password": mot_de_passe},
                timeout=10,
            )
            if reponse.status_code != 200:
                return {"ok": False, "detail": "Identifiant ou mot de passe incorrect."}
            access = reponse.json().get("access")
            profil = requests.get(
                f"{self.config['serveur_backend']}/api/utilisateurs/me/",
                headers={"Authorization": f"Bearer {access}"},
                timeout=10,
            )
            profil.raise_for_status()
            donnees_profil = profil.json()
            societe_nom = ""
            try:
                societe = requests.get(
                    f"{self.config['serveur_backend']}/api/entreprise/",
                    headers={"Authorization": f"Bearer {access}"},
                    timeout=10,
                )
                if societe.status_code == 200:
                    societe_nom = societe.json().get("nom", "")
            except requests.RequestException:
                pass
            donnees_profil["societe_nom"] = societe_nom
            return {"ok": True, "profil": donnees_profil}
        except requests.RequestException as e:
            return {"ok": False, "detail": f"Connexion au serveur impossible : {e}"}


def creer_fenetre(config, titre=None, url=None):
    return webview.create_window(
        title=titre or config["title"],
        url=url or config["url"],
        width=config["width"],
        height=config["height"],
        min_size=(config["min_width"], config["min_height"]),
        text_select=True,
        resizable=True,
        js_api=Api(config),
    )


def _url_avec_token(url_base, token):
    """
    Ajoute le token sauvegardé (s'il existe) comme paramètres de requête sur
    l'URL de la fenêtre, AVANT sa création — donc avant que la moindre ligne
    de JavaScript ne s'exécute. erp-frontend/src/main.jsx lit ces paramètres
    et les copie dans localStorage avant le premier rendu de React, ce qui
    évite la course avec AuthContext (voir note en tête de fichier).

    Remplace l'ancienne approche (_injecter_token_dans_page / evaluate_js sur
    l'événement "loaded"), qui arrivait toujours trop tard.
    """
    if not token or not token.get("access"):
        return url_base
    parametres = {"access_token": token["access"]}
    if token.get("refresh"):
        parametres["refresh_token"] = token["refresh"]
    separateur = "&" if "?" in url_base else "?"
    return f"{url_base}{separateur}{urlencode(parametres)}"


_LOCAL_PRET = threading.Event()


def _bandeau_coupure(fenetre, afficher):
    """Message discret en haut de la page pendant l'attente du serveur local (aucune erreur si la page est morte)."""
    try:
        if afficher:
            fenetre.evaluate_js(
                "(function(){if(document.getElementById('erp-coupure'))return;var d=document.createElement('div');"
                "d.id='erp-coupure';d.style.cssText='position:fixed;top:0;left:0;right:0;z-index:2147483647;"
                "background:#B45309;color:#fff;font:14px Arial;padding:10px;text-align:center';"
                "d.textContent='Connexion Internet perdue. Passage en mode hors ligne dans quelques instants, ne fermez pas la fenêtre.';"
                "document.body.appendChild(d);})()")
        else:
            fenetre.evaluate_js("(function(){var d=document.getElementById('erp-coupure');if(d)d.remove();})()")
    except Exception:
        pass


def _surveiller_coupure_internet(config, fenetre):
    """
    Mode 2 : la fenêtre affiche le site (Render). Si Internet est coupé EN COURS
    de session, la page ne peut plus rien charger : les écrans pas encore
    ouverts restent BLANCS (leurs fichiers viennent du site) et les listes
    affichent « connexion au serveur impossible ».

    On bascule alors la fenêtre sur le serveur local de ce poste (qui sert
    l'application ET les données locales). Il faut que le serveur local soit
    prêt (sinon un message prévient l'utilisateur et la bascule a lieu dès que le serveur local est prêt) ; on ne bascule qu'après deux échecs consécutifs, pour ne pas réagir
    à une micro-coupure. Une fois basculé on reste en local : le worker de
    synchronisation renvoie les documents au retour d'Internet.
    """
    import time
    echecs = 0
    bandeau = False
    while True:
        time.sleep(4)
        if internet_disponible(config["serveur_backend"], timeout=3):
            echecs = 0
            if bandeau:  # Internet est revenu avant la bascule : on retire le message
                _bandeau_coupure(fenetre, False)
                bandeau = False
            continue
        echecs += 1
        if echecs < 2:
            continue
        if not _LOCAL_PRET.is_set():
            # Coupure pendant la première minute : le serveur local n'est pas encore prêt. Avant, on ignorait la
            # coupure (écran blanc). Maintenant on prévient l'utilisateur et on bascule dès que le local est prêt.
            if not bandeau:
                _bandeau_coupure(fenetre, True)
                bandeau = True
            continue
        try:
            # La page tourne encore : on récupère son jeton pour que la connexion
            # locale se fasse sans ressaisie (le jeton n'a pas toujours été
            # enregistré si l'utilisateur était déjà connecté au lancement).
            try:
                acces = fenetre.evaluate_js("localStorage.getItem('access_token')")
                refresh = fenetre.evaluate_js("localStorage.getItem('refresh_token')")
                if acces:
                    Api(config).enregistrer_token(acces, refresh)
            except Exception:
                pass
            url_locale = _url_avec_token(DJANGO_LOCAL_URL, _charger_token_local())
            print("[mode] Internet coupé : bascule de la fenêtre sur le serveur local.")
            fenetre.load_url(url_locale)
        except Exception:
            import traceback
            traceback.print_exc()
        return


def _surveiller_vpn(config, fenetre):
    """Tant qu'un VPN est actif, la fenêtre n'affiche pas le serveur : elle montre un message. Dès que le VPN est coupé, le serveur est rechargé.
    Seulement quand la fenêtre parle au serveur en ligne : le serveur local du poste (hors ligne) ne dépend pas de ce contrôle."""
    import time
    import garde_vpn
    bloque = False
    while True:
        try:
            vpn = garde_vpn.vpn_actif()
            if vpn and not bloque:
                print(f"[vpn] VPN actif ({vpn}) : communication avec le serveur suspendue.")
                fenetre.load_html(garde_vpn.PAGE_VPN)
                bloque = True
            elif not vpn and bloque:
                print("[vpn] VPN coupé : reprise.")
                fenetre.load_url(config["url"])
                bloque = False
        except Exception:
            pass
        time.sleep(8)


def _preparer_hors_ligne_en_arriere_plan(config):
    """
    Mode 2 (en ligne) : démarre le serveur Django local puis le worker de
    synchronisation, dans un thread à part, pendant que la fenêtre affiche
    Render.

    Auparavant ce travail se faisait AVANT webview.start() : la fenêtre
    n'apparaissait qu'une fois la base locale mise à jour (plusieurs dizaines
    de secondes au premier lancement d'une nouvelle version, le temps des
    migrations), et la moindre erreur locale (base verrouillée ou abîmée,
    migration impossible, module manquant) faisait planter l'application
    ENTIÈRE -- alors que le travail en ligne n'a pas besoin de la base locale.
    Désormais une erreur ici suspend seulement la préparation du mode hors
    ligne pour cette session ; la fenêtre en ligne reste utilisable.
    """
    try:
        print("[mode] Démarrage du serveur local en tâche de fond (pour la synchronisation)...")
        demarrer_django_local(host="127.0.0.1")

        # CORRECTIF N°4 : sync_worker.py lit le token via la variable
        # d'environnement ERP_TOKEN_PATH, positionnée comme simple effet de
        # bord de _chemin_token() (voir plus haut). Mais rien dans ce Mode 2
        # n'appelait jamais cette fonction : si l'utilisateur était DÉJÀ
        # connecté (token encore valide dans le localStorage du navigateur
        # embarqué, donc Api.enregistrer_token jamais rappelé cette session),
        # la variable d'environnement restait vide et le worker de synchro
        # ne pouvait JAMAIS s'authentifier -- "Aucun token disponible" en
        # boucle, la base locale ne se remplissait donc jamais, même après
        # des heures en ligne : c'était la vraie cause de l'échec
        # systématique de la connexion hors ligne.
        _charger_token_local()

        from sync_worker import demarrer_boucle_synchro
        demarrer_boucle_synchro(config["serveur_backend"], DJANGO_LOCAL_URL, _device_id(config))
        _LOCAL_PRET.set()
        print("[mode] Serveur local et synchronisation démarrés.")
    except Exception:
        import traceback
        print("[mode] Serveur local indisponible : l'application continue EN LIGNE, "
              "mais le mode hors ligne n'est pas préparé pendant cette session.")
        traceback.print_exc()


def _edition_legere():
    """Édition PUBLIQUE : aucun code serveur n'est livré (build.py crée le fichier marqueur EDITION_LEGERE à côté de l'exe)."""
    return os.path.exists(os.path.join(BASE_DIR, "EDITION_LEGERE"))


_PAGE_SANS_RESEAU = """<!doctype html><meta charset="utf-8"><title>ERP GROUPE ACTIFSYS</title>
<body style="font-family:system-ui,sans-serif;background:#f4f5f4;color:#0f172a;display:grid;place-items:center;height:100vh;margin:0">
<div style="max-width:460px;text-align:center;padding:24px"><h2>Connexion à Internet requise</h2>
<p>Cette version se connecte au serveur ACTIFSYS. Vérifiez votre connexion puis fermez et rouvrez l'application.</p>
<p style="color:#475569;font-size:14px">Besoin d'un fonctionnement sans Internet (serveur sur votre site) ? Contactez-nous pour l'édition hors ligne sous licence.</p></div></body>"""


def _ouvrir_client_leger(config):
    """Client léger : coquille de fenêtre vers le serveur en ligne. Toute la logique (et la licence) reste côté serveur."""
    if internet_disponible(config["serveur_backend"]):
        fenetre = creer_fenetre(config, url=config["url"])
        threading.Thread(target=_surveiller_vpn, args=(config, fenetre), daemon=True).start()
    else:
        webview.create_window(title=config["title"], html=_PAGE_SANS_RESEAU, width=700, height=480)
    webview.start()


def main():
    config = charger_config()
    if _edition_legere():
        _ouvrir_client_leger(config)
        return
    type_installation = config.get("type_installation", "complete")

    # --- Mode OFFLINE PUR : jamais de bascule/synchro automatique --------
    # Build séparée (voir build_offline_pur.py) pour les postes qui doivent
    # rester strictement locaux au quotidien : pas de détection internet au
    # démarrage, pas de serveur local partagé entre collègues, pas de
    # sync_worker. L'utilisateur peut tout de même ouvrir une connexion en
    # ligne À LA DEMANDE (Api.connecter_en_ligne, déclenché depuis le menu
    # Aide du frontend) -- mais rien n'est automatique.
    if type_installation == "offline_pur":
        print("[mode] Offline pur -- démarrage local, aucune synchro automatique.")
        demarrer_django_local(host="127.0.0.1")
        token = _charger_token_local()
        url_affichee = _url_avec_token(DJANGO_LOCAL_URL, token)
        creer_fenetre(config, url=url_affichee)
        webview.start()
        return

    role = config.get("role_reseau", "auto")
    serveur_local_url = (config.get("serveur_local_url") or "").strip()

    # --- Mode 1 : CLIENT d'un collègue en serveur_local sur le même réseau ---
    if role != "serveur_local" and serveur_local_url and adresse_joignable(serveur_local_url):
        print(f"[mode] Réseau local — connexion au poste serveur : {serveur_local_url}")
        token = _charger_token_local()
        url_affichee = _url_avec_token(serveur_local_url, token)
        fenetre = creer_fenetre(config, url=url_affichee)
        # Pas de Django local, pas de base locale, pas de worker de synchro
        # sur CE poste : le poste serveur s'en charge pour tout le bureau.
        webview.start()
        return

    # --- Mode 2 : EN LIGNE ---
    en_ligne = internet_disponible(config["serveur_backend"])
    if en_ligne and role != "serveur_local":
        print("[mode] En ligne — utilisation directe du serveur Render.")
        fenetre = creer_fenetre(config, url=config["url"])

        # Voir correctif n°2 en tête de fichier : le serveur Django local
        # doit tourner MAINTENANT, pendant qu'on est en ligne, sinon le
        # worker de synchro (juste en dessous) n'a personne à qui parler et
        # la base locale reste vide pour toujours — c'était la vraie cause
        # de l'échec de connexion et des données manquantes hors ligne.
        # Invisible pour l'utilisateur : la fenêtre affichée ci-dessus
        # continue de pointer vers Render, seul un serveur en tâche de fond
        # démarre en plus, sur 127.0.0.1 uniquement (jamais exposé au
        # réseau local ici — ce n'est pas le rôle "serveur_local").
        # Lancé dans un thread (voir _preparer_hors_ligne_en_arriere_plan) :
        # la fenêtre en ligne s'ouvre tout de suite et ne dépend jamais de la
        # base locale.
        threading.Thread(
            target=_preparer_hors_ligne_en_arriere_plan, args=(config,), daemon=True
        ).start()
        threading.Thread(
            target=_surveiller_coupure_internet, args=(config, fenetre), daemon=True
        ).start()
        threading.Thread(target=_surveiller_vpn, args=(config, fenetre), daemon=True).start()
        webview.start()
        return

    # --- Mode 3 : SERVEUR LOCAL (bureau partagé) ou ISOLÉ ---
    host_ecoute = "0.0.0.0" if role == "serveur_local" else "127.0.0.1"
    if role == "serveur_local":
        print("[mode] Serveur local — démarrage, les collègues du bureau pourront s'y connecter.")
    else:
        print("[mode] Isolé — démarrage du serveur local (synchronisation différée).")

    demarrer_django_local(host=host_ecoute)

    token = _charger_token_local()
    if token and token.get("access"):
        print("[offline] Token local trouvé — connexion automatique.")
    else:
        print("[offline] Aucun token local trouvé — l'utilisateur devra se "
              "connecter au moins une fois EN LIGNE avant de pouvoir "
              "utiliser ce mode.")
    url_affichee = _url_avec_token(DJANGO_LOCAL_URL, token)
    fenetre = creer_fenetre(config, url=url_affichee)

    if role == "serveur_local":
        ip = obtenir_ip_locale()
        print(f"[mode] Adresse à donner aux collègues du bureau : http://{ip}:{DJANGO_LOCAL_PORT}")

    from sync_worker import demarrer_boucle_synchro
    demarrer_boucle_synchro(config["serveur_backend"], DJANGO_LOCAL_URL, _device_id(config))

    webview.start()


if __name__ == "__main__":
    main()
