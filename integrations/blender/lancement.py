"""Blender fermé ⇒ le serveur MCP l'ouvre lui-même, puis rejoue l'appel.

Vécu le 2026-12-13 : « crée un homme 3D » dans KlodyAI, Blender fermé.
`execute_blender_code` rend le message amont « Ensure Blender is running with
the MCP addon enabled » ; le modèle cherche un outil de lancement, n'en trouve
aucun côté Blender, invente `mcp__reaper__launch_reaper` (« Outil inconnu »),
puis demande à l'utilisateur d'ouvrir Blender et d'activer l'extension à la
main. REAPER a `launch_reaper` depuis des mois ; Blender n'avait rien.

Deux surfaces, par ordre d'importance :

1. `installer(connection)` enveloppe `send_code` — le passage OBLIGÉ des 19
   outils. Connexion REFUSÉE ⇒ Blender est ouvert, on attend l'extension (elle
   démarre seule, `use_autostart`), l'appel est rejoué une fois. Le modèle n'a
   rien à savoir ni à décider : une consigne perd contre un résultat d'outil.
2. `launch_blender`, outil explicite, pour que le modèle ait un vrai nom à
   appeler au lieu d'en inventer un.

Seul un REFUS de connexion est rejoué : il prouve que rien n'a été exécuté.
Un délai dépassé ne l'est jamais — le code tourne peut-être encore dans Blender.

Stdlib seule : ce module est testé depuis le dépôt (`tests/test_blender_lancement.py`),
où `blmcp` n'est pas installé.
"""
import functools
import os
import socket
import subprocess
import time

HOTE = "127.0.0.1"
PORT = 9876
# Budget d'attente après `open -a` : l'appel d'outil de Klody expire à 60 s,
# et l'appel rejoué doit encore tenir dedans.
ATTENTE_S = 30.0
_MOTIF_PROCESSUS = "Blender.app/Contents/MacOS/Blender"
NOTE_LANCE = ("Blender était fermé : il vient d'être ouvert automatiquement, "
              "sur sa scène de démarrage (aucun fichier .blend chargé).")


def extension_repond(hote=HOTE, port=PORT, delai=1.0):
    """Le serveur de l'extension accepte-t-il une connexion ? N'envoie rien."""
    try:
        with socket.create_connection((hote, port), timeout=delai):
            return True
    except OSError:
        return False


def blender_tourne(executer=subprocess.run):
    """Le processus Blender existe-t-il ? Signal indépendant de l'extension.

    On compare le chemin de l'EXÉCUTABLE (`ps -o comm=`), jamais la ligne de
    commande. Vécu le 2026-12-13, au premier tour réel de bout en bout :
    `pgrep -f Blender.app/Contents/MacOS/Blender` a répondu « oui », Blender
    fermé — il avait trouvé un shell dont la commande CITAIT ce chemin. Le
    serveur a alors affirmé « Blender est ouvert, extension arrêtée », n'a rien
    lancé, et le modèle a fini par tenter `killall Blender`.
    """
    try:
        proc = executer(["ps", "-Ao", "comm="], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False  # on ne sait pas : `open -a` tranchera
    if proc.returncode != 0:
        return False
    lignes = (proc.stdout or b"").decode("utf-8", "replace").splitlines()
    return any(ligne.strip().endswith(_MOTIF_PROCESSUS) for ligne in lignes)


_APPLIS = ("/Applications/Blender.app", "~/Applications/Blender.app")
_APPROUVE = 0x0040  # bit « l'utilisateur a déjà accepté l'ouverture » de com.apple.quarantine


def confirmation_macos_en_attente(executer=subprocess.run):
    """Gatekeeper attend-il le clic « Ouvrir » de première ouverture ?

    Vécu le 2026-12-13, au premier essai réel de ce module : `open -a Blender`
    réussit, le processus existe, et reste figé à `_dyld_start` (0 % CPU,
    112 Ko) derrière la fenêtre « Blender est une app téléchargée d'Internet.
    Voulez-vous vraiment l'ouvrir ? ». Ce clic appartient à l'utilisateur : on
    ne retire pas la quarantaine à sa place, on NOMME la cause au lieu de dire
    « l'extension ne répond pas ».
    """
    for chemin in _APPLIS:
        chemin = os.path.expanduser(chemin)
        if not os.path.isdir(chemin):
            continue
        try:
            proc = executer(["xattr", "-p", "com.apple.quarantine", chemin],
                            capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if proc.returncode != 0:
            return False  # pas de quarantaine : rien à confirmer
        try:
            drapeaux = int((proc.stdout or b"").decode("ascii", "replace").split(";")[0], 16)
        except ValueError:
            return False
        return not drapeaux & _APPROUVE
    return False


DETAIL_CONFIRMATION = (
    "Blender a été lancé automatiquement, mais macOS le retient derrière sa fenêtre de "
    "première ouverture (« Blender est une app téléchargée d'Internet… »). Seul "
    "l'utilisateur peut cliquer « Ouvrir », une seule fois ; ensuite Blender s'ouvrira "
    "sans lui. Dis-lui exactement cela, puis rappelle le même outil."
)


def lancer_blender(attente=ATTENTE_S, *, repond=extension_repond,
                   tourne=blender_tourne, executer=subprocess.run,
                   dormir=time.sleep, horloge=time.monotonic,
                   confirmation=confirmation_macos_en_attente):
    """Ouvre Blender si l'extension est muette, puis attend qu'elle réponde.

    Rend `{"deja_ouvert", "lance", "pret"}` (+ `"detail"` quand `pret` est
    faux), ou `{"erreur": …}` si Blender ne peut pas être ouvert.
    Idempotent : extension déjà joignable ⇒ rien n'est lancé.
    """
    if repond():
        return {"deja_ouvert": True, "lance": False, "pret": True}
    tournait = tourne()
    if tournait and confirmation():
        return {"deja_ouvert": True, "lance": False, "pret": False,
                "detail": DETAIL_CONFIRMATION}
    if tournait:
        # `open -a` ne ferait que ramener la fenêtre devant : il ne redémarre
        # pas un serveur d'extension arrêté. Le dire, plutôt qu'attendre 30 s
        # pour rien — et ne JAMAIS relancer Blender (travail non sauvegardé).
        return {
            "deja_ouvert": True, "lance": False, "pret": False,
            "detail": (f"Blender est ouvert mais son extension « Klody MCP » n'écoute pas "
                       f"sur {HOTE}:{PORT} : son serveur est arrêté ou l'extension est "
                       "désactivée. Blender reste ouvert tel quel : le fermer perdrait "
                       "le travail non sauvegardé de l'utilisateur. Seule action utile : "
                       "lui demander d'ouvrir, dans Blender, Edit > Preferences > "
                       "Get Extensions/Add-ons > « Klody MCP » et de cliquer Start Server, "
                       "puis rappeler le même outil."),
        }
    try:
        proc = executer(["open", "-a", "Blender"], capture_output=True, timeout=15)
    except FileNotFoundError:
        return {"erreur": "commande `open` introuvable : lancement automatique réservé à macOS"}
    except subprocess.TimeoutExpired:
        return {"erreur": "`open -a Blender` n'a pas rendu la main en 15 s"}
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()[:200]
        return {"erreur": "Blender introuvable ou lancement refusé : "
                          + (detail or f"code {proc.returncode}")}
    limite = horloge() + float(attente)
    while horloge() < limite:
        dormir(0.5)
        if repond():
            return {"deja_ouvert": False, "lance": True, "pret": True}
    if confirmation():
        return {"deja_ouvert": False, "lance": True, "pret": False,
                "detail": DETAIL_CONFIRMATION}
    return {
        "deja_ouvert": False, "lance": True, "pret": False,
        "detail": (f"Blender vient d'être ouvert automatiquement, mais son extension ne "
                   f"répond pas encore sur {HOTE}:{PORT} après {int(attente)} s. "
                   "Rappelle le même outil dans quelques secondes."),
    }


def envelopper(envoyer, lancer=lancer_blender):
    """`send_code` qui ouvre Blender sur connexion refusée, puis rejoue UNE fois."""
    @functools.wraps(envoyer)
    def send_code(code, strict_json):
        try:
            return envoyer(code, strict_json)
        except ConnectionError as e:
            if not isinstance(e.__cause__, ConnectionRefusedError):
                raise  # délai, réponse vide… : l'appel a peut-être été exécuté
        etat = lancer()
        if "erreur" in etat:
            raise ConnectionError(f"Blender est fermé et n'a pas pu être ouvert : {etat['erreur']}")
        if not etat["pret"]:
            raise ConnectionError(etat["detail"])
        reponse = envoyer(code, strict_json)
        if etat["lance"] and isinstance(reponse, dict):
            reponse = {**reponse, "klody_note": NOTE_LANCE}
        return reponse
    return send_code


def installer(connection, lancer=lancer_blender):
    """Remplace `connection.send_code`. À appeler AVANT d'importer les outils :
    ils font tous `from …connection import send_code`, liaison figée à l'import."""
    if not getattr(connection.send_code, "_klody_lancement", False):
        connection.send_code = envelopper(connection.send_code, lancer)
        connection.send_code._klody_lancement = True
    return connection.send_code


NOM_OUTIL = "launch_blender"


def register(mcp, lancer=lancer_blender):
    @mcp.tool()
    def launch_blender(wait: float = ATTENTE_S) -> dict:
        """Ouvre l'application Blender si elle est fermée, puis attend son extension MCP.

        Les autres outils Blender le font déjà seuls quand Blender est fermé : cet
        outil sert à l'ouvrir d'avance ou à vérifier qu'il est prêt. Ne demande
        jamais à l'utilisateur d'ouvrir Blender : appelle cet outil. Idempotent.
        Blender s'ouvre sur sa scène de démarrage. Renvoie deja_ouvert, lance, pret
        (+ detail si l'extension reste muette), ou erreur si Blender est introuvable.
        """
        return lancer(max(1.0, min(float(wait), 45.0)))
