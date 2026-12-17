"""KlodyZBrush MCP — pilote ZBrush 2026 (Maxon) ouvert, comme le MCP Blender.

Chaîne :

    Klody API → http://127.0.0.1:8106/mcp → 127.0.0.1:9879 → ZBrush ouvert

Le pont côté ZBrush est `integrations/zbrush/plugin/klody_zbrush_bridge.py`,
chargé au démarrage de ZBrush par `ZBRUSH_PLUGIN_PATH` (qui exécute tous les
`*.py` du dossier). ZBrush 2026 embarque CPython 3.11 et l'API
`zbrush.commands` : c'est elle que le code envoyé appelle.

Ce serveur pose `ZBRUSH_PLUGIN_PATH` dans l'environnement launchd de la
session (`launchctl setenv`) à son démarrage : un ZBrush ouvert depuis le Dock
ou le Finder charge alors le pont, sans rien copier dans /Applications. Un
ZBrush déjà ouvert AVANT ce réglage n'a pas le pont : il faut le relancer (le
statut le dit, jamais « pont absent » sans cause).

Pièges relevés le 2026-12-16, à la mise au point sur ZBrush 2026.1.2 :

- Un fil Python n'est jamais ordonnancé dans ZBrush (GIL gardé par le fil
  principal au repos) ; le pont sonde donc son socket depuis un timer de la
  file principale (voir le pont).
- Le repère local des ZSpheres a **y vers le bas** : un squelette décrit
  « y vers le haut » sortait la créature pattes en l'air. `create_creature`
  prend y vers le haut et inverse.
- `Tool:Adaptive Skin` avec une résolution DynaMesh non nulle remaille la peau
  basse densité et FIGE ses facettes (450 k points, aspect polygonal). Peau
  faite à résolution 0 et densité ≥ 3 : subdivisions lisses.
- Certains boutons ouvrent un dialogue MODAL (`Tool:Surface:Noise` ouvre
  NoiseMaker) : ZBrush ne rend plus la main au timer, le pont se tait jusqu'à
  ce que quelqu'un clique. `execute_zbrush_code` refuse les appels connus pour
  ça.
- L'Adaptive Skin MODERNE boucle sans fin sur certains squelettes (scorpion de
  43 nœuds) : fil principal à 100 % CPU, pont muet, seul un arrêt forcé le
  libère. `create_creature` force l'algorithme classique. Vu de l'extérieur,
  figé et modal sont indiscernables (fil principal à 100 % CPU dans les deux) :
  un délai dépassé nomme les deux et fait demander à l'utilisateur ce qu'il voit.

Démarrage :
    python -m klody_mcp.zbrush_server                              # stdio
    ZBRUSH_MCP_TRANSPORT=http python -m klody_mcp.zbrush_server    # :8106
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import math
import os
import re
import socket
import subprocess  # nosec B404 — `open` et `launchctl`, arguments fixes
import tempfile
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastmcp import FastMCP

from klody_mcp.health import register_health_route

load_dotenv()

logger = logging.getLogger(__name__)

RACINE = Path(__file__).resolve().parents[1]
DOSSIER_PLUGIN = RACINE / "integrations" / "zbrush" / "plugin"
APP_ZBRUSH = os.getenv("KLODY_ZBRUSH_APP", "/Applications/Maxon ZBrush 2026/ZBrush.app")
PONT_HOTE = "127.0.0.1"
PONT_PORT = int(os.getenv("KLODY_ZBRUSH_BRIDGE_PORT", "9879"))
# Sous le délai d'outil de Klody (60 s). Un délai dépassé n'annule PAS le code
# qui tourne dans ZBrush : relire l'état avant de relancer une écriture.
DELAI_APPEL_S = 45.0
DELAI_LANCEMENT_S = 90.0
# Même rôle que `klody_blender` (api/apercu_blender.py) : seul dossier servi.
NOM_DOSSIER_APERCUS = "klody_zbrush"
DOSSIER_EXPORTS = Path.home() / "Documents" / "Klody-ZBrush"
# Sous ce pourcentage d'image couverte par l'objet, l'aperçu est VIDE : jamais
# un succès (leçon Blender du 2026-12-13, rendu gris annoncé comme réussi).
COUVERTURE_MIN_PCT = 0.5

PRIMITIVES = ("Sphere3D", "Cube3D", "Cylinder3D", "Cone3D", "Ring3D", "Helix3D",
              "Spiral3D", "Terrain3D", "Plane3D", "Gear3D", "Arrow3D")

# Appels qui ouvrent un dialogue modal : ZBrush ne rend plus la main et le
# pont se tait (vécu : `Tool:Surface:Noise` → NoiseMaker, 120 s sans réponse).
_MODAUX = (
    (re.compile(r"""["']Tool:Surface:Noise["']"""), "Tool:Surface:Noise ouvre NoiseMaker"),
    (re.compile(r"""["']Tool:Rename["']"""), "Tool:Rename demande un nom dans un dialogue"),
    (re.compile(r"""["'](?:LightBox|Tool:Load Tool|File:Open)["']"""), "ouvre un navigateur de fichiers"),
    (re.compile(r"\bzbc\.(?:message_\w+|ask_\w+)\s*\("), "message_*/ask_* attendent l'utilisateur"),
    # Rangée GoZ (le pont la refuse aussi à l'exécution, chemins construits compris).
    (re.compile(r"""["']Tool:(?:[^"']*:)?\s*(?:GoZ|All|Visible|R)["']""", re.IGNORECASE),
     "bouton GoZ (GoZ/All/Visible/R) : dialogues modaux Photoshop/Cinema 4D"),
)

mcp = FastMCP(
    "ZBrush",
    instructions=(
        "Pilote ZBrush ouvert (sculpture 3D). Si ZBrush est fermé, les outils l'ouvrent "
        "eux-mêmes ; ne jamais demander à l'utilisateur de l'ouvrir. Pour une créature : "
        "create_creature avec un squelette de ZSpheres (y vers le haut, x vers l'avant). "
        "Pour un objet simple : create_object. Après toute création, l'aperçu est rendu et "
        "jugé : n'annoncer un succès que si son statut est ok. execute_zbrush_code pour le "
        "reste (API zbrush.commands, affecter `result`). Un délai dépassé n'annule rien : "
        "appeler zbrush_status avant de relancer."
    ),
)


# --------------------------------------------------------------------------- #
# Pont                                                                        #
# --------------------------------------------------------------------------- #


class PontInjoignable(RuntimeError):
    """Le port du pont refuse la connexion : ZBrush fermé, ou ouvert sans le pont."""


def _appel_brut(requete: dict, delai: float = DELAI_APPEL_S) -> dict:
    try:
        sock = socket.create_connection((PONT_HOTE, PONT_PORT), timeout=3)
    except (ConnectionRefusedError, OSError) as e:
        raise PontInjoignable(str(e)) from e
    with sock:
        sock.settimeout(delai)
        sock.sendall(json.dumps(requete).encode() + b"\n")
        tampon = b""
        try:
            while not tampon.endswith(b"\n"):
                morceau = sock.recv(65536)
                if not morceau:
                    break
                tampon += morceau
        except TimeoutError:
            return {"ok": False, "error": message_delai(delai), "timeout": True}
    if not tampon:
        return {"ok": False, "error": "le pont ZBrush a fermé la connexion sans répondre"}
    return json.loads(tampon)


def _processus_zbrush() -> bool:
    r = subprocess.run(["/usr/bin/pgrep", "-x", "ZBrush"], capture_output=True, check=False)  # nosec B603
    return r.returncode == 0



def message_delai(delai: float) -> str:
    """Délai dépassé : nomme les DEUX causes et le seul signe qui les sépare.

    Vécu le 2026-12-16 : le message accusait « un dialogue MODAL » ; ZBrush était en
    fait FIGÉ dans l'Adaptive Skin moderne, et Klody a demandé à l'utilisateur de
    fermer un dialogue qui n'existait pas. Vu de l'extérieur, les deux cas sont
    INDISCERNABLES (mesuré le même jour) : fil principal à 100 % CPU dans les deux
    (la boucle modale de ZBrush tourne à vide), et NoiseMaker est dessiné dans la
    fenêtre principale — aucune fenêtre de plus. Seul l'utilisateur, qui VOIT
    l'écran, peut trancher : le message lui fait poser la question.
    """
    return (
        f"ZBrush n'a pas répondu en {delai:.0f} s. Deux causes possibles, que Klody ne "
        "peut pas distinguer : (1) un dialogue MODAL ouvert dans ZBrush, à fermer à la "
        "main ; (2) ZBrush FIGÉ dans un calcul sans fin (vécu : Adaptive Skin moderne), "
        "aucun dialogue visible, seul un arrêt forcé le libère (travail non enregistré "
        "perdu). Demander à l'utilisateur si un dialogue est affiché dans ZBrush ; "
        "l'arrêt forcé se PROPOSE, Klody ne le fait jamais lui-même. Le code n'est PAS "
        "annulé : appeler zbrush_status avant de relancer.")


def poser_chemin_plugin() -> str:
    """Ajoute le dossier du pont à ZBRUSH_PLUGIN_PATH de la session launchd.

    Rend la valeur posée ("" si launchctl est indisponible). Une valeur déjà
    présente est conservée : on AJOUTE, on n'écrase pas les plugins d'autrui.
    """
    dossier = str(DOSSIER_PLUGIN)
    try:
        actuel = subprocess.run(["/bin/launchctl", "getenv", "ZBRUSH_PLUGIN_PATH"],  # nosec B603
                                capture_output=True, text=True, check=False, timeout=5).stdout.strip()
        if dossier in actuel.split(os.pathsep):
            return actuel
        valeur = f"{actuel}{os.pathsep}{dossier}" if actuel else dossier
        subprocess.run(["/bin/launchctl", "setenv", "ZBRUSH_PLUGIN_PATH", valeur],  # nosec B603
                       check=False, timeout=5)
        return valeur
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("ZBRUSH_PLUGIN_PATH non posé : %s", e)
        return ""


def lancer_zbrush() -> dict:
    """Ouvre ZBrush avec le pont et attend qu'il réponde. Ne relance JAMAIS un ZBrush ouvert."""
    if _processus_zbrush():
        try:
            return {"status": "ok", "deja_ouvert": True, "pont": _appel_brut({"op": "ping"}, 5)["result"]}
        except PontInjoignable:
            return {"status": "erreur", "error": (
                "ZBrush est ouvert mais SANS le pont Klody (lancé avant que le pont soit "
                "installé, ou depuis un autre chemin). Le fermer en enregistrant son travail, "
                "puis rappeler launch_zbrush. Klody ne ferme jamais ZBrush lui-même : travail "
                "non enregistré possible.")}
    if not Path(APP_ZBRUSH).exists():
        return {"status": "erreur", "error": f"ZBrush introuvable : {APP_ZBRUSH} (KLODY_ZBRUSH_APP)"}
    poser_chemin_plugin()
    subprocess.run(["/usr/bin/open", "-a", APP_ZBRUSH, "--env",  # nosec B603
                    f"ZBRUSH_PLUGIN_PATH={DOSSIER_PLUGIN}"], check=False, timeout=15)
    t0 = time.monotonic()
    while time.monotonic() - t0 < DELAI_LANCEMENT_S:
        time.sleep(2)
        try:
            ping = _appel_brut({"op": "ping"}, 5)
            return {"status": "ok", "deja_ouvert": False,
                    "duree_s": round(time.monotonic() - t0, 1), "pont": ping.get("result"),
                    "klody_note": "ZBrush vient d'être ouvert : document vierge."}
        except PontInjoignable:
            continue
    return {"status": "erreur", "error": (
        f"ZBrush lancé mais le pont ne répond pas après {DELAI_LANCEMENT_S:.0f} s. Fenêtre "
        "de licence Maxon ou de première ouverture à valider par l'utilisateur ?")}


def appeler(code: str) -> dict:
    """Exécute `code` dans ZBrush ; l'ouvre s'il est fermé (un REFUS seul est rejoué)."""
    try:
        return _appel_brut({"op": "exec", "code": code})
    except PontInjoignable:
        lancement = lancer_zbrush()
        if lancement.get("status") != "ok":
            return {"ok": False, "error": lancement["error"]}
        reponse = _appel_brut({"op": "exec", "code": code})
        reponse["klody_note"] = lancement.get("klody_note", "")
        return reponse


def refus_modal(code: str) -> str:
    """Raison du refus si le code appelle un élément connu pour ouvrir un dialogue modal."""
    for motif, raison in _MODAUX:
        if motif.search(code):
            return raison
    return ""


# --------------------------------------------------------------------------- #
# Aperçu jugé                                                                 #
# --------------------------------------------------------------------------- #


def dossier_apercus() -> Path:
    """Relu à l'appel : les tests redirigent le temporaire."""
    return Path(tempfile.gettempdir()) / NOM_DOSSIER_APERCUS


def _nom_fichier(nom: str) -> str:
    propre = re.sub(r"[^\w-]+", "_", nom, flags=re.UNICODE).strip("_")[:60]
    return propre or "objet"


def lire_bmp_rgb(chemin: Path) -> Any:
    """BMP non compressé (24 ou 32 bits) → tableau numpy RGB int16, ou None.

    Pourquoi BMP : vécu le 2026-12-16 (PR #359), la mesure lisait le PNG avec
    Pillow, absent de requirements.lock — présent par hasard dans le venv local,
    absent en CI (module de test non collecté) et dans tout venv réinstallé, où
    chaque aperçu serait tombé en « non jugé ». ZBrush exporte aussi en BMP
    (10 ms, mesuré) : numpy seul suffit, aucune dépendance de plus.
    """
    import numpy as np

    try:
        brut = chemin.read_bytes()
    except OSError:
        return None
    if len(brut) < 54 or brut[:2] != b"BM":
        return None
    debut = int.from_bytes(brut[10:14], "little")
    largeur = int.from_bytes(brut[18:22], "little", signed=True)
    hauteur = int.from_bytes(brut[22:26], "little", signed=True)
    bits = int.from_bytes(brut[28:30], "little")
    compression = int.from_bytes(brut[30:34], "little")
    if largeur <= 0 or hauteur == 0 or bits not in (24, 32) or compression not in (0, 3):
        return None
    octets = bits // 8
    pas = (largeur * bits + 31) // 32 * 4
    h = abs(hauteur)
    if debut + pas * h > len(brut):
        return None
    lignes = np.frombuffer(brut, dtype=np.uint8, count=pas * h, offset=debut).reshape(h, pas)
    bgr = lignes[:, : largeur * octets].reshape(h, largeur, octets)[:, :, :3]
    if hauteur > 0:  # lignes stockées de bas en haut
        bgr = bgr[::-1]
    return bgr[:, :, ::-1].astype(np.int16)


def couverture_pct(chemin: Path) -> float | None:
    """Part de l'image (BMP) occupée par l'objet, ou None si on ne peut pas juger.

    Le fond du canvas ZBrush est un dégradé VERTICAL : chaque ligne est
    uniforme. Un pixel qui s'écarte de la médiane de sa ligne de plus de 18
    niveaux est un pixel d'objet.
    """
    try:
        import numpy as np
    except ImportError:
        return None
    a = lire_bmp_rgb(chemin)
    if a is None:
        return None
    fond = np.median(a, axis=1, keepdims=True)
    objet = np.abs(a - fond).max(axis=2) > 18
    return round(float(objet.mean()) * 100, 2)


def _code_apercu(chemin: Path, vue: list[float] | None, cadrer: bool, fond_blanc: bool = False) -> str:
    return f"""
import os
w, h = zbc.get("Document:Width"), zbc.get("Document:Height")
fond_blanc = {fond_blanc!r}
if fond_blanc:
    # `Document:Back` ne se RELIT qu'en partie (canal rouge seul, mesuré le
    # 2026-12-16) : on restaure un gris neutre de même valeur. Le fond par défaut
    # de ZBrush est gris, donc restauré à l'identique ; un fond coloré, non.
    principale = [int(round(zbc.get(c))) for c in ("Color:R", "Color:G", "Color:B")]
    fond_avant = int(round(zbc.get("Document:Back")))
    degrade_avant = zbc.get("Document:Range")
    zbc.set("Document:Range", 0)
    zbc.set_color(255, 255, 255)
    zbc.press("Document:Back")
vue = {vue!r}
cadrer = {cadrer!r}
if cadrer or vue is not None:
    t = list(zbc.get_transform())
    rx, ry, rz = (vue if vue is not None else t[6:9])
    s = t[3]
    if cadrer:
        # Le cadrage vise ~60 % de la hauteur du document pour la plus grande dimension.
        b = zbc.query_mesh3d(2, 0)
        taille = max(b[3]-b[0], b[4]-b[1], b[5]-b[2]) or 1.0
        s = 0.6 * min(w, h) / taille
    zbc.set_transform(w/2, h/2, 0, s, s, s, rx, ry, rz)
out = {str(chemin)!r}
juge = {str(chemin.with_suffix(".bmp"))!r}
os.makedirs(os.path.dirname(out), exist_ok=True)
for f in (out, juge):
    if os.path.exists(f):
        os.remove(f)
zbc.set_next_filename(out)
zbc.press("Document:Export")
# Même vue, en BMP : c'est lui qui est jugé (lisible sans Pillow), puis effacé.
zbc.set_next_filename(juge)
zbc.press("Document:Export")
if fond_blanc:
    zbc.set("Document:Range", degrade_avant)
    zbc.set_color(fond_avant, fond_avant, fond_avant)
    zbc.press("Document:Back")
    zbc.set_color(*principale)
result = {{"exporte": os.path.exists(out), "outil": zbc.get_active_tool_path(),
          "edit": bool(zbc.get("Transform:Edit"))}}
"""


def rendre_apercu(nom: str, vue: list[float] | None = None, cadrer: bool = True,
                  fond_blanc: bool = False) -> dict:
    chemin = dossier_apercus() / f"apercu_{_nom_fichier(nom)}.png"
    rep = appeler(_code_apercu(chemin, vue, cadrer, fond_blanc))
    if not rep.get("ok"):
        return {"status": "erreur", "error": rep.get("error")}
    if not rep["result"].get("exporte"):
        return {"status": "erreur", "error": "Document:Export n'a écrit aucun fichier"}
    juge = chemin.with_suffix(".bmp")
    pct = couverture_pct(juge)
    juge.unlink(missing_ok=True)
    if pct is None:
        statut = "non_juge"
    elif pct < COUVERTURE_MIN_PCT:
        statut = "vide"
    else:
        statut = "ok"
    sortie: dict[str, Any] = {"status": statut, "apercu": str(chemin), "couverture_pct": pct,
                              "outil": rep["result"]["outil"]}
    if statut == "vide":
        sortie["error"] = "IMAGE VIDE : aucun objet visible sur le canvas. Ne pas annoncer de succès."
    elif statut == "non_juge":
        sortie["note"] = "BMP de jugement absent ou illisible (ou numpy absent) : image écrite mais non jugée."
    return sortie


# --------------------------------------------------------------------------- #
# Squelette de créature                                                        #
# --------------------------------------------------------------------------- #


def valider_squelette(noeuds: list[dict]) -> list[dict]:
    """Normalise et vérifie le squelette. Lève ValueError avec une cause nommée."""
    if not isinstance(noeuds, list) or not 2 <= len(noeuds) <= 300:
        raise ValueError("squelette : entre 2 et 300 ZSpheres")
    vus: set[str] = set()
    racines = 0
    propres = []
    for i, n in enumerate(noeuds):
        if not isinstance(n, dict):
            raise ValueError(f"ZSphere n°{i} : objet attendu")
        nom = str(n.get("name", "")).strip()
        if not nom or nom in vus:
            raise ValueError(f"ZSphere n°{i} : nom vide ou en double ({nom!r})")
        parent = n.get("parent")
        if parent in (None, ""):
            racines += 1
            parent = None
        elif parent not in vus:
            raise ValueError(f"ZSphere {nom!r} : parent {parent!r} inconnu ou déclaré APRÈS elle")
        try:
            x, y, z, r = (float(n.get(k, 0.0)) for k in ("x", "y", "z", "radius"))
        except (TypeError, ValueError) as e:
            raise ValueError(f"ZSphere {nom!r} : coordonnées non numériques") from e
        if not 0 < r <= 50 or max(abs(x), abs(y), abs(z)) > 500:
            raise ValueError(f"ZSphere {nom!r} : rayon dans ]0, 50], coordonnées dans ±500")
        vus.add(nom)
        propre: dict[str, Any] = {"name": nom, "parent": parent, "x": x, "y": y, "z": z, "radius": r}
        if n.get("couleur") is not None:
            try:
                propre["couleur"] = _couleur(n["couleur"])
            except ValueError as e:
                raise ValueError(f"ZSphere {nom!r} : {e}") from e
        propres.append(propre)
    if racines != 1 or propres[0]["parent"] is not None:
        raise ValueError("squelette : exactement UNE racine, et en premier")
    return propres


# --------------------------------------------------------------------------- #
# Couleur par partie                                                          #
# --------------------------------------------------------------------------- #

# ZBrush n'offre aucune peinture par sommet en script : `Color:FillObject` remplit
# TOUT l'outil d'une couleur. Vécu le 2026-12-16 (araignée « corps brun, pattes
# grises, croix rouge ») : la peau est exportée en OBJ, chaque sommet prend la
# couleur de la ZSphere la plus proche, puis l'OBJ revient avec ses `#MRGB`
# (format de polypaint que ZBrush écrit et relit). Mesuré : l'OBJ exporté est dans
# le repère du squelette, y vers le haut, échelle 1 (boîte englobante à 1-3 %).
COULEUR_PAR_DEFAUT = [180, 180, 180]
# Sous ce nombre de points, la peinture bave (une tache de 0,07 sur l'abdomen,
# croix illisible) : la peau est subdivisée une fois avant l'export.
POINTS_MIN_PEINTURE = 50_000
MAX_TACHES = 30


def couleurs_par_noeud(noeuds: list[dict], defaut: list[int] | None) -> list[list[int]]:
    """Couleur de chaque ZSphere : la sienne, sinon celle de son parent (héritée)."""
    base = defaut or COULEUR_PAR_DEFAUT
    resolues: dict[str, list[int]] = {}
    for n in noeuds:
        resolues[n["name"]] = n.get("couleur") or (resolues[n["parent"]] if n["parent"] else base)
    return [resolues[n["name"]] for n in noeuds]


def valider_taches(taches: Any) -> list[dict]:
    """Taches de couleur sphériques : `{"centre": [x, y, z], "rayon": r, "couleur": [r, g, b]}`."""
    lu = _liste(taches, "taches")
    if lu is None:
        return []
    if len(lu) > MAX_TACHES:
        raise ValueError(f"taches : au plus {MAX_TACHES}")
    propres = []
    for i, t in enumerate(lu):
        if not isinstance(t, dict):
            raise ValueError(f"tache n°{i} : objet attendu")
        try:
            centre = [float(v) for v in _liste(t.get("centre"), f"tache n°{i} centre")]
            rayon = float(t.get("rayon", 0))
        except (TypeError, ValueError) as e:
            raise ValueError(f"tache n°{i} : centre [x, y, z] et rayon numériques") from e
        if len(centre) != 3 or not 0 < rayon <= 50:
            raise ValueError(f"tache n°{i} : centre [x, y, z], rayon dans ]0, 50]")
        try:
            rgb = _couleur(t.get("couleur"))
        except ValueError as e:
            raise ValueError(f"tache n°{i} : {e}") from e
        if rgb is None:
            raise ValueError(f"tache n°{i} : couleur [r, g, b] obligatoire")
        propres.append({"centre": centre, "rayon": rayon, "couleur": rgb})
    return propres


def peindre_obj(source: Path, cible: Path, noeuds: list[dict], couleurs: list[list[int]],
                taches: list[dict]) -> dict:
    """Écrit `cible` = `source` avec un `#MRGB` par sommet, couleur de la ZSphere la plus proche.

    Lève ValueError si l'OBJ n'est pas dans le repère du squelette : peindre au
    hasard en annonçant « corps brun, pattes grises » serait pire que ne rien peindre.
    """
    import numpy as np  # dépendance du venv ; importée ici comme couverture_pct

    lignes = source.read_text(errors="replace").splitlines()
    sommets = [ligne for ligne in lignes if ligne.startswith("v ")]
    if not sommets:
        raise ValueError("OBJ exporté sans sommet")
    v = np.array([[float(c) for c in ligne.split()[1:4]] for ligne in sommets])
    centres = np.array([[n["x"], n["y"], n["z"]] for n in noeuds])
    rayons = np.array([n["radius"] for n in noeuds])
    proche = np.empty(len(v), dtype=int)
    ecart = np.empty(len(v))
    # Par paquets : 84 k sommets × 300 ZSpheres × 3 en un bloc = 600 Mo.
    for i in range(0, len(v), 4096):
        d = np.linalg.norm(v[i:i + 4096, None, :] - centres[None], axis=2) - rayons[None]
        proche[i:i + 4096] = d.argmin(1)
        ecart[i:i + 4096] = d.min(1)
    taille = float(np.ptp(centres, axis=0).max() + 2 * rayons.max())
    if float(np.median(np.abs(ecart))) > 0.1 * taille:
        raise ValueError("l'OBJ exporté n'est pas dans le repère du squelette : peinture annulée")
    c = np.array(couleurs)[proche]
    touches = 0
    for t in taches:
        # Centre RAMENÉ au point de peau le plus proche. Vécu le 2026-12-16 : 9 taches
        # posées « sur le dos » d'après les ZSpheres n'effleuraient que 19 sommets —
        # la peau passe sous le sommet théorique des sphères — et la croix sortait
        # en points épars. Le modèle ne connaît pas la peau ; il désigne un endroit.
        ancre = v[np.linalg.norm(v - np.array(t["centre"]), axis=1).argmin()]
        dedans = np.linalg.norm(v - ancre, axis=1) <= t["rayon"]
        c[dedans] = t["couleur"]
        touches += int(dedans.sum())
    hexa = [f"ff{int(r):02x}{int(g):02x}{int(b):02x}" for r, g, b in c]
    mrgb = ["#MRGB " + "".join(hexa[i:i + 64]) for i in range(0, len(hexa), 64)]
    gardees = [ligne for ligne in lignes if not ligne.startswith("#MRGB")]
    # ZBrush écrit ses `#MRGB` juste après les sommets ; on les remet au même endroit.
    dernier = max(i for i, ligne in enumerate(gardees) if ligne.startswith("v "))
    cible.write_text("\n".join(gardees[:dernier + 1] + mrgb + gardees[dernier + 1:]) + "\n")
    return {"sommets": len(v), "taches_sommets": touches}


def _code_export_peau(peau: str, chemin: Path) -> str:
    return f"""
import os
zbc.press("Tool:" + {peau!r})
if zbc.query_mesh3d(0)[0] < {POINTS_MIN_PEINTURE}:
    zbc.press("Tool:Geometry:Divide")
out = {str(chemin)!r}
if os.path.exists(out):
    os.remove(out)
zbc.set_next_filename(out)
zbc.press("Tool:Export")
result = {{"exporte": os.path.exists(out), "points": zbc.query_mesh3d(0)[0]}}
"""


def _code_import_peint(chemin: Path, materiau: str) -> str:
    return f"""
src = {str(chemin)!r}
souche = src.rsplit("/", 1)[-1].rsplit(".", 1)[0]
avant = [zbc.get_tool_path(i) for i in range(zbc.get_tool_count())]
# Import sur une primitive PARAMÉTRIQUE : ZBrush crée un outil neuf (cf. revolution).
zbc.press("Tool:Cube3D")
zbc.set_next_filename(src)
zbc.press("Tool:Import")
outils = [zbc.get_tool_path(i) for i in range(zbc.get_tool_count())]
# Un import du même fichier REMPLACE l'outil de même nom au lieu d'en créer un.
peints = [t for t in outils if t not in avant] or [t for t in outils if t.endswith(souche)]
if not peints:
    raise RuntimeError("Tool:Import n'a créé aucun outil")
zbc.press("Tool:" + peints[-1])
zbc.set("Tool:Polypaint:Colorize", 1)
if zbc.exists("Material:{materiau}"):
    zbc.press("Material:{materiau}")
result = {{"peinte": zbc.get_active_tool_path(), "points": zbc.query_mesh3d(0)[0]}}
"""


def _ancetres(noeuds: list[dict]) -> dict[str, list[str]]:
    parents = {n["name"]: n["parent"] for n in noeuds}
    chaines: dict[str, list[str]] = {}
    for n in noeuds:
        chaine, p = [], n["parent"]
        while p is not None:
            chaine.append(p)
            p = parents[p]
        chaines[n["name"]] = chaine
    return chaines


def avertissements_squelette(noeuds: list[dict], maximum: int = 8) -> list[str]:
    """Parties de branches DIFFÉRENTES dont les sphères se chevauchent : la peau les fond.

    Vécu le 2026-12-16 : araignée de Klody, pattes de 1,2 unité aux racines
    espacées de 0,2 ; la peau a soudé les pattes en 3-4 moignons et Klody a
    annoncé « 8 pattes articulées ». On ne juge que les ZSpheres à 2 niveaux ou
    plus sous leur ancêtre commun : des racines de membres qui se touchent au
    départ du corps sont normales (araignée de référence : 0 avertissement).
    """
    anc = _ancetres(noeuds)
    profond = [(n, set(anc[n["name"]]), anc[n["name"]]) for n in noeuds]
    sortie: list[str] = []
    for i, (a, anc_a, chaine_a) in enumerate(profond):
        for b, anc_b, chaine_b in profond[i + 1:]:
            if a["name"] in anc_b or b["name"] in anc_a:
                continue
            commun = next(p for p in chaine_a if p in anc_b) if anc_a & anc_b else None
            if commun is None:
                continue
            if chaine_a.index(commun) < 1 or chaine_b.index(commun) < 1:
                continue
            d = math.dist((a["x"], a["y"], a["z"]), (b["x"], b["y"], b["z"]))
            if d < a["radius"] + b["radius"]:
                sortie.append(f"{a['name']} et {b['name']} se chevauchent (écart {d:.2f} < "
                              f"rayons {a['radius'] + b['radius']:.2f}) : la peau les soude")
                if len(sortie) >= maximum:
                    return sortie
    return sortie


def _code_creature(noeuds: list[dict], densite: int, couleur: list[int] | None,
                   materiau: str) -> str:
    noeuds = [{k: v for k, v in n.items() if k != "couleur"} for n in noeuds]
    return f"""
noeuds = {noeuds!r}
w, h = zbc.get("Document:Width"), zbc.get("Document:Height")
# Nouveau ZSphere : en mode Edit, choisir l'outil REMPLACE l'objet affiché (le
# précédent reste intact dans la palette). Hors Edit, dessiner sur un canvas vidé.
if zbc.get("Transform:Edit"):
    zbc.press("Tool:ZSphere")
else:
    if zbc.exists("Layer:Clear"):
        zbc.press("Layer:Clear")
    zbc.press("Tool:ZSphere")
    zbc.canvas_click(w/2, h/2, w/2 + 120, h/2 + 120)
    zbc.press("Transform:Edit")
outil_zs = zbc.get_active_tool_path()
idx = {{}}
def construire():
    n = int(zbc.get_zsphere(0, 0, 0))
    for i in reversed(range(1, n)):
        zbc.delete_zsphere(i)
    for nd in noeuds:
        # Repère local ZSphere : y vers le BAS (vécu 2026-12-16) -> on inverse.
        if nd["parent"] is None:
            for p, v in ((1, nd["x"]), (2, -nd["y"]), (3, nd["z"]), (4, nd["radius"])):
                zbc.set_zsphere(p, 0, v)
            idx[nd["name"]] = 0
        else:
            idx[nd["name"]] = zbc.add_zsphere(nd["x"], -nd["y"], nd["z"], nd["radius"], idx[nd["parent"]])
zbc.edit_zsphere(construire, True)
rates = [k for k, v in idx.items() if v < 0]
avant = {{zbc.get_tool_path(i) for i in range(zbc.get_tool_count())}}
# Algorithme CLASSIQUE : vécu le 2026-12-16, l'Adaptive Skin moderne de ZBrush
# 2026.1.2 boucle SANS FIN sur certains squelettes (scorpion de 43 nœuds : 5/5,
# dès la densité 2, DynaMesh 0 ou 128). Le fil principal tourne à 100 % CPU, le
# GIL ne se libère plus, le pont se tait : seul un arrêt forcé rend la main. Le
# classique peaule le même squelette en 0,06 s, et rend un dragon identique au
# moderne. Réglage n'existant que si l'outil actif est un ZSphere : posé ICI.
if zbc.exists("Tool:Adaptive Skin:Use Classic Skinning"):
    zbc.set("Tool:Adaptive Skin:Use Classic Skinning", 1)
# Résolution DynaMesh 0 : sinon la peau garde les facettes de la basse densité.
zbc.set("Tool:Adaptive Skin:DynaMesh Resolution", 0)
zbc.set("Tool:Adaptive Skin:Density", {densite})
zbc.press("Tool:Adaptive Skin:Make Adaptive Skin")
nouveaux = [zbc.get_tool_path(i) for i in range(zbc.get_tool_count())]
peaux = [t for t in nouveaux if t not in avant and t.startswith("Skin_")]
peau = peaux[-1] if peaux else None
if peau:
    zbc.press("Tool:" + peau)
    if zbc.exists("Material:{materiau}"):
        zbc.press("Material:{materiau}")
    couleur = {couleur!r}
    if couleur:
        zbc.set("Tool:Polypaint:Colorize", 1)
        zbc.set_color(*couleur)
        zbc.press("Color:FillObject")
result = {{"zsphere_tool": outil_zs, "zspheres": len(idx),
          "rates": rates, "peau": peau, "outil_actif": zbc.get_active_tool_path(),
          "points": zbc.query_mesh3d(0)[0], "subdiv": zbc.get("Tool:Geometry:SDiv")}}
"""


def _code_objet(primitive: str, couleur: list[int] | None, materiau: str) -> str:
    return f"""
w, h = zbc.get("Document:Width"), zbc.get("Document:Height")
avant = {{zbc.get_tool_path(i) for i in range(zbc.get_tool_count())}}
if zbc.get("Transform:Edit"):
    zbc.press("Tool:{primitive}")
else:
    if zbc.exists("Layer:Clear"):
        zbc.press("Layer:Clear")
    zbc.press("Tool:{primitive}")
    zbc.canvas_click(w/2, h/2, w/2 + 120, h/2 + 120)
    zbc.press("Transform:Edit")
# Primitive paramétrique -> PolyMesh3D sculptable (nouvel outil PM3D_*).
zbc.press("Tool:Make PolyMesh3D")
apres = [zbc.get_tool_path(i) for i in range(zbc.get_tool_count())]
pm = [t for t in apres if t not in avant and t.startswith("PM3D_")]
if pm:
    zbc.press("Tool:" + pm[-1])
if zbc.exists("Material:{materiau}"):
    zbc.press("Material:{materiau}")
couleur = {couleur!r}
if couleur:
    zbc.set("Tool:Polypaint:Colorize", 1)
    zbc.set_color(*couleur)
    zbc.press("Color:FillObject")
result = {{"outil_actif": zbc.get_active_tool_path(), "polymesh": pm[-1] if pm else None,
          "points": zbc.query_mesh3d(0)[0]}}
"""


# --------------------------------------------------------------------------- #
# Révolution (tour) : profil de rayons → OBJ → Tool:Import                     #
# --------------------------------------------------------------------------- #
#
# Pourquoi un maillage calculé ici plutôt qu'un outil ZBrush : vécu le
# 2026-12-16, un « vase » demandé à Klody est sorti en cylindre bombé (les
# curseurs Tool:Deformation agissent sur TOUT le maillage) puis en gourde (la
# peau adaptative d'une chaîne de ZSpheres arrondit tout et étrangle le col).
# Un profil tourné donne exactement le col et la lèvre demandés. Import mesuré :
# sur une primitive paramétrique, Tool:Import crée un NOUVEL outil (le maillage
# en cours n'est pas touché), sans dialogue, en 0,14 s.

SEGMENTS_MIN, SEGMENTS_MAX = 8, 128
PROFIL_MAX = 64


def valider_profil(profil: list) -> list[tuple[float, float]]:
    """Profil = rayons (hauteurs espacées de 0,5) OU paires [rayon, hauteur].

    Hauteurs strictement croissantes, y vers le HAUT, du pied vers l'ouverture.
    """
    if not isinstance(profil, list) or not 2 <= len(profil) <= PROFIL_MAX:
        raise ValueError(f"profil : entre 2 et {PROFIL_MAX} points")
    points: list[tuple[float, float]] = []
    for i, p in enumerate(profil):
        if isinstance(p, int | float) and not isinstance(p, bool):
            r, h = float(p), i * 0.5
        elif (isinstance(p, list | tuple) and len(p) == 2
              and all(isinstance(v, int | float) and not isinstance(v, bool) for v in p)):
            r, h = float(p[0]), float(p[1])
        else:
            raise ValueError(f"profil[{i}] : un rayon, ou [rayon, hauteur]")
        if not (math.isfinite(r) and math.isfinite(h)) or not 0 <= r <= 50 or abs(h) > 500:
            raise ValueError(f"profil[{i}] : rayon dans [0, 50], hauteur dans [-500, 500]")
        if points and h <= points[-1][1]:
            raise ValueError(f"profil[{i}] : hauteurs strictement croissantes (pied → ouverture)")
        points.append((r, h))
    if any(r <= 0 for r, _ in points[1:-1]):
        raise ValueError("profil : rayon nul seulement aux extrémités (pointe), jamais au milieu")
    if max(r for r, _ in points) <= 0:
        raise ValueError("profil : au moins un rayon > 0")
    return points


def lisser_profil(points: list[tuple[float, float]], pas: int) -> list[tuple[float, float]]:
    """Catmull-Rom : `pas` sous-points par segment, passe par chaque point donné."""
    if pas <= 1 or len(points) < 3:
        return list(points)
    etendu = [points[0], *points, points[-1]]
    sortie: list[tuple[float, float]] = []
    for k in range(1, len(etendu) - 2):
        p0, p1, p2, p3 = etendu[k - 1], etendu[k], etendu[k + 1], etendu[k + 2]
        for s in range(pas):
            t = s / pas
            t2, t3 = t * t, t * t * t
            r, h = (0.5 * (2 * a1 + (-a0 + a2) * t + (2 * a0 - 5 * a1 + 4 * a2 - a3) * t2
                           + (-a0 + 3 * a1 - 3 * a2 + a3) * t3)
                    for a0, a1, a2, a3 in zip(p0, p1, p2, p3, strict=True))
            sortie.append((r, h))
    sortie.append(points[-1])
    # Catmull-Rom peut dépasser : rayon jamais négatif, hauteur jamais rétrograde.
    propre: list[tuple[float, float]] = []
    for r, h in sortie:
        if propre and h <= propre[-1][1]:
            continue
        propre.append((max(r, 0.0), h))
    # Une extrémité à rayon nul reste une pointe exacte ; ailleurs, jamais de rayon nul.
    return [(r if (i in (0, len(propre) - 1) and r == 0) else max(r, 1e-3), h)
            for i, (r, h) in enumerate(propre)]


def construire_revolution(points: list[tuple[float, float]], segments: int = 48,
                          epaisseur: float = 0.0, fond: bool = True
                          ) -> tuple[list[tuple[float, float, float]], list[tuple[int, ...]]]:
    """Maillage tourné autour de y. Normales vers l'EXTÉRIEUR (volume signé > 0).

    `epaisseur` > 0 : paroi intérieure décalée vers l'axe, reliée à l'extérieur par
    la lèvre ; avec `fond`, solide fermé (étanche, imprimable). 0 : simple surface.
    Faces en quads, triangles seulement autour d'un pôle (rayon nul ou fond).
    """
    if not SEGMENTS_MIN <= segments <= SEGMENTS_MAX:
        raise ValueError(f"segments : entre {SEGMENTS_MIN} et {SEGMENTS_MAX}")
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    angles = [2 * math.pi * j / segments for j in range(segments)]

    def anneau(r: float, h: float) -> list[int]:
        if r <= 0:
            verts.append((0.0, h, 0.0))
            return [len(verts) - 1] * segments
        debut = len(verts)
        verts.extend((r * math.cos(a), h, r * math.sin(a)) for a in angles)
        return list(range(debut, debut + segments))

    def relier(bas: list[int], haut: list[int], vers_exterieur: bool = True) -> None:
        for j in range(segments):
            k = (j + 1) % segments
            quad = [bas[j], haut[j], haut[k], bas[k]]
            if not vers_exterieur:
                quad.reverse()
            sans_doublon = [v for n, v in enumerate(quad) if v not in quad[:n]]
            if len(sans_doublon) >= 3:
                faces.append(tuple(sans_doublon))

    def bouchon(cercle: list[int], h: float, vers_le_bas: bool) -> None:
        verts.append((0.0, h, 0.0))
        c = len(verts) - 1
        for j in range(segments):
            k = (j + 1) % segments
            faces.append((c, cercle[j], cercle[k]) if vers_le_bas else (c, cercle[k], cercle[j]))

    ext = [anneau(r, h) for r, h in points]
    for a, b in itertools.pairwise(ext):
        relier(a, b)
    pied_pointu = points[0][0] <= 0
    if epaisseur <= 0:
        if fond and not pied_pointu:
            bouchon(ext[0], points[0][1], vers_le_bas=True)
        return verts, faces

    if points[-1][0] <= 0:
        raise ValueError("epaisseur : un profil fermé en pointe au sommet est plein (epaisseur 0)")
    h0 = points[0][1] + (epaisseur if fond else 0.0)
    interieurs = [(max(r - epaisseur, 1e-3), h) for r, h in points if h > h0]
    if not interieurs or interieurs[-1][1] != points[-1][1]:
        raise ValueError("epaisseur : trop grande pour ce profil")
    if fond:
        interieurs.insert(0, (max(points[0][0] - epaisseur, 1e-3), h0))
    inter = [anneau(r, h) for r, h in interieurs]
    for a, b in itertools.pairwise(inter):
        relier(a, b, vers_exterieur=False)
    relier(ext[-1], inter[-1], vers_exterieur=True)   # lèvre : extérieur → intérieur
    if fond:
        if not pied_pointu:
            bouchon(ext[0], points[0][1], vers_le_bas=True)
        bouchon(inter[0], h0, vers_le_bas=False)
    else:
        relier(inter[0], ext[0], vers_exterieur=True)  # tube ouvert : anneau du pied
    return verts, faces


def ecrire_obj(chemin: Path, verts: list[tuple[float, float, float]],
               faces: list[tuple[int, ...]]) -> None:
    lignes = [f"v {x:.5f} {y:.5f} {z:.5f}" for x, y, z in verts]
    lignes += ["f " + " ".join(str(i + 1) for i in f) for f in faces]
    chemin.write_text("# Klody — révolution\n" + "\n".join(lignes) + "\n", encoding="utf-8")


def _code_revolution(obj: Path, couleur: list[int] | None, materiau: str, subdiv: int) -> str:
    return f"""
w, h = zbc.get("Document:Width"), zbc.get("Document:Height")
avant = {{zbc.get_tool_path(i) for i in range(zbc.get_tool_count())}}
# Import sur une primitive PARAMÉTRIQUE : ZBrush crée un nouvel outil au lieu de
# remplacer le maillage de l'outil actif (mesuré le 2026-12-16).
if zbc.get("Transform:Edit"):
    zbc.press("Tool:Cube3D")
else:
    if zbc.exists("Layer:Clear"):
        zbc.press("Layer:Clear")
    zbc.press("Tool:Cube3D")
    zbc.canvas_click(w/2, h/2, w/2 + 120, h/2 + 120)
    zbc.press("Transform:Edit")
zbc.set_next_filename({str(obj)!r})
zbc.press("Tool:Import")
apres = [zbc.get_tool_path(i) for i in range(zbc.get_tool_count())]
neufs = [t for t in apres if t not in avant]
if not neufs:
    raise RuntimeError("Tool:Import n'a créé aucun outil")
if zbc.exists("Tool:" + neufs[-1]):
    zbc.press("Tool:" + neufs[-1])
for _ in range({subdiv}):
    zbc.press("Tool:Geometry:Divide")
if zbc.exists("Material:{materiau}"):
    zbc.press("Material:{materiau}")
couleur = {couleur!r}
if couleur:
    zbc.set("Tool:Polypaint:Colorize", 1)
    zbc.set_color(*couleur)
    zbc.press("Color:FillObject")
result = {{"outil_actif": zbc.get_active_tool_path(), "importe": neufs[-1],
          "points": zbc.query_mesh3d(0)[0], "faces": zbc.query_mesh3d(1)[0],
          "boite": zbc.query_mesh3d(2, 0)}}
"""


def _liste(valeur: Any, quoi: str) -> Any:
    """Accepte une liste, ou sa forme JSON en CHAÎNE.

    Vécu le 2026-12-16, premier essai réel par l'app : Qwen passait
    `"couleur": "[139, 0, 0]"` ; pydantic refusait, et le modèle a renvoyé
    TROIS fois le même appel sans corriger. Le schéma accepte donc les deux.
    """
    if valeur is None or isinstance(valeur, list):
        return valeur
    if isinstance(valeur, str):
        try:
            lu = json.loads(valeur)
        except ValueError as e:
            raise ValueError(f"{quoi} : liste JSON attendue, reçu {valeur[:60]!r}") from e
        if isinstance(lu, list):
            return lu
    raise ValueError(f"{quoi} : liste attendue")


def _vue(vue: Any) -> list[float] | None:
    lu = _liste(vue, "vue")
    if lu is None:
        return None
    if len(lu) != 3 or not all(isinstance(v, int | float) for v in lu):
        raise ValueError("vue : [rx, ry, rz] en degrés")
    return [float(v) for v in lu]


def _couleur(rgb: Any) -> list[int] | None:
    rgb = _liste(rgb, "couleur")
    if rgb is None:
        return None
    if all(isinstance(c, float) and c.is_integer() for c in rgb):
        rgb = [int(c) for c in rgb]
    if not isinstance(rgb, list) or len(rgb) != 3 or not all(isinstance(c, int) and 0 <= c <= 255 for c in rgb):
        raise ValueError("couleur : [r, g, b] entiers 0-255")
    return rgb


# --------------------------------------------------------------------------- #
# Outils MCP                                                                  #
# --------------------------------------------------------------------------- #


@mcp.tool
async def zbrush_status() -> dict:
    """État de ZBrush : ouvert ou non, pont joignable, outil actif, mode Edit, maillage.

    À appeler en premier, et après tout délai dépassé avant de relancer une écriture.
    N'ouvre PAS ZBrush.
    """
    def _faire() -> dict:
        if not _processus_zbrush():
            return {"zbrush": "ferme", "note": "les outils de création l'ouvriront eux-mêmes"}
        try:
            # Vécu le 2026-12-16 : sur un ZBrush tout juste ouvert (aucun outil 3D en
            # mode Edit), query_mesh3d lève « Unable to begin a Script tool
            # editing-session » ; le statut disait alors « pont occupé » et Klody
            # tournait en rond. Le maillage est donc interrogé À PART.
            rep = _appel_brut({"op": "exec", "code": (
                "result = {'outil': zbc.get_active_tool_path(), 'edit': bool(zbc.get('Transform:Edit')),"
                " 'subtools': zbc.get_subtool_count(),"
                " 'document': [zbc.get('Document:Width'), zbc.get('Document:Height')]}\n"
                "try:\n"
                "    result['points'] = zbc.query_mesh3d(0)[0]\n"
                "    result['faces'] = zbc.query_mesh3d(1)[0]\n"
                "except Exception:\n"
                "    result['maillage'] = ('aucun outil 3D en mode Edit (document vierge) : '\n"
                "                          'create_object ou create_creature en pose un')\n")},
                10)
        except PontInjoignable:
            return {"zbrush": "ouvert", "pont": "absent",
                    "error": "ZBrush ouvert sans le pont Klody : à relancer (voir launch_zbrush)."}
        if not rep.get("ok"):
            return {"zbrush": "ouvert", "pont": "occupe", "error": rep.get("error")}
        return {"zbrush": "ouvert", "pont": "ok", **rep["result"]}
    return await asyncio.to_thread(_faire)


@mcp.tool
async def launch_zbrush() -> dict:
    """Ouvre ZBrush avec le pont Klody et attend qu'il réponde (≤ 90 s).

    Ne ferme ni ne relance jamais un ZBrush déjà ouvert.
    """
    return await asyncio.to_thread(lancer_zbrush)


@mcp.tool
async def execute_zbrush_code(code: str) -> dict:
    """Exécute du Python DANS ZBrush (API `zbrush.commands` disponible sous `zbc`).

    Affecter le résultat (JSON) à la variable `result` ; `print` est capturé.
    Les éléments d'interface se pilotent par leur chemin : `zbc.press("Tool:Cube3D")`,
    `zbc.set("Tool:Geometry:SDiv", 3)`, `zbc.get("Transform:Edit")`, `zbc.exists(...)`.
    Un chemin inexistant LÈVE une erreur qui le nomme : ne jamais inventer un chemin,
    tester `zbc.exists(...)`. Interdit (dialogue modal qui bloque ZBrush) :
    Tool:Surface:Noise, Tool:Rename, LightBox, File:Open, zbc.message_*, zbc.ask_*.
    Bloque l'interface pendant l'exécution ; rester sous ~40 s.

    Mettre en forme l'outil actif (vérifié sur ZBrush 2026) : curseurs
    `Tool:Deformation:<nom>`, valeur -100..100, APPLIQUÉS dès `zbc.set` (cumulatifs :
    chaque appel redéforme). Noms : Taper, Inflate, Inflate Balloon, Size, Bend, SBend,
    Twist, Squeeze, Spherize, Gravity, Flatten, RFlatten, Skew, SSkew, Offset, Rotate,
    Perspective, Noise, Smooth, Polish, Relax. Subdivision : `Tool:Geometry:SDiv`.
    Relire l'effet : `zbc.query_mesh3d(2, 0)` (boîte englobante), puis render_preview.
    """
    raison = refus_modal(code)
    if raison:
        return {"ok": False, "error": f"Refusé : {raison} (dialogue modal, ZBrush bloquerait)."}
    return await asyncio.to_thread(appeler, code)


@mcp.tool
async def create_creature(
    squelette: list[dict] | str,
    nom: str = "creature",
    densite: int = 4,
    couleur: list[int] | str | None = None,
    materiau: str = "SkinShade4",
    vue: list[float] | str | None = None,
    taches: list[dict] | str | None = None,
    fond: str = "defaut",
) -> dict:
    """Crée une créature 3D : squelette de ZSpheres → peau adaptative lisse → couleur → aperçu jugé.

    `squelette` : liste ordonnée de ZSpheres `{"name", "parent", "x", "y", "z", "radius"}`.
    La première est la racine (parent null) ; chaque parent est déclaré AVANT ses
    enfants. Repère : x vers l'avant (tête), y vers le HAUT, z vers le côté gauche ;
    unités ~ rayon du corps 0.5. Les rayons font le volume : cou fin, ventre large.
    Un membre = une chaîne d'au moins 3 ZSpheres (épaule → coude → patte).
    Proportions (vécu 2026-12-16 : 34 ZSpheres tassées dans ±1 unité = une boule) :
    tronc bassin → poitrail ≈ 2 unités en 3 ZSpheres de rayon 0.5-0.6 ; pattes ≈ 1.5
    de long, pieds à y ≈ -1.5 ; cou + tête ≈ 1.5 vers l'avant et le haut ; queue 3-4
    unités en 4-6 ZSpheres de rayon décroissant ; ailes = chaîne fine (rayon 0.08-0.15)
    déployée en z jusqu'à ±2.5. Deux ZSpheres liées doivent être écartées d'au moins
    la somme de leurs rayons, sinon elles fondent en une boule. Côtés symétriques :
    z > 0 à gauche, z < 0 à droite, mêmes x et y.
    Membres FINS et LONGS (araignée, insecte, échassier) : pattes 2-3 fois la
    longueur du corps, rayon 0.04-0.1, genou AU-DESSUS du corps puis pied au sol ;
    racines espacées autour du corps (angles 35°, 70°, 105°, 145° pour 4 paires).
    Vécu 2026-12-16 : pattes de 1,2 unité serrées à 0,2 d'écart = 3-4 moignons
    soudés. `avertissements` nomme les sphères de branches différentes qui se
    chevauchent (la peau les soude) : écarter puis relancer.
    `densite` 3-5 (lissage de la peau). `couleur` [r, g, b] : couleur de tout le
    corps. Couleur PAR PARTIE : clé `couleur` [r, g, b] sur une ZSphere, HÉRITÉE par
    ses descendants (la poser sur la racine d'une patte colore toute la patte).
    `taches` : marques rondes `[{"centre": [x, y, z], "rayon": r, "couleur": [r, g, b]}]`
    (yeux, points, motif sur le dos ; une croix = 5-9 taches alignées qui se
    recouvrent), peintes par-dessus ; le centre est ramené au point de peau le plus
    proche (le viser juste au-dessus de la zone suffit). `fond` "blanc" pour l'aperçu (sinon fond de
    ZBrush). `vue` [rx, ry, rz] en degrés (défaut 3/4 : [-20, 35, 0] ; vue de
    dessus en 3/4 : [-35, -35, 0]).

    Rend `peau` (outil créé), `points`, `peinte` (outil peint, si couleurs par
    partie ou taches), et l'aperçu : n'annoncer un succès que si `apercu.status`
    vaut "ok", et ne décrire que ce que l'aperçu montre. Ne touche à aucun outil
    existant (nouveaux outils).
    """
    try:
        noeuds = valider_squelette(_liste(squelette, "squelette"))
        rgb = _couleur(couleur)
        angles = _vue(vue)
        marques = valider_taches(taches)
        if not 1 <= int(densite) <= 6:
            raise ValueError("densite : entre 1 et 6")
        if not re.fullmatch(r"[\w ]{1,40}", materiau):
            raise ValueError("materiau : nom de matériau ZBrush (ex. SkinShade4)")
        if fond not in ("defaut", "blanc"):
            raise ValueError('fond : "defaut" ou "blanc"')
    except ValueError as e:
        return {"status": "erreur", "error": str(e)}
    par_partie = bool(marques) or any("couleur" in n for n in noeuds)
    alertes = avertissements_squelette(noeuds)

    def _faire() -> dict:
        rep = appeler(_code_creature(noeuds, int(densite), rgb, materiau))
        if not rep.get("ok"):
            return {"status": "erreur", "error": rep.get("error")}
        res = rep["result"]
        if not res.get("peau"):
            return {"status": "erreur", "error": "Make Adaptive Skin n'a créé aucun outil Skin_*", **res}
        sortie: dict[str, Any] = {**res}
        if par_partie:
            sortie.update(_peindre_par_partie(res["peau"], nom, noeuds, rgb, marques, materiau))
        apercu = rendre_apercu(nom, angles if angles is not None else [-20, 35, 0],
                               fond_blanc=fond == "blanc")
        statut = "ok" if apercu.get("status") == "ok" else apercu.get("status", "erreur")
        if alertes:
            sortie["avertissements"] = alertes
        return {"status": statut, **sortie, "apercu": apercu, "klody_note": rep.get("klody_note", "")}
    return await asyncio.to_thread(_faire)


def _peindre_par_partie(peau: str, nom: str, noeuds: list[dict], rgb: list[int] | None,
                        marques: list[dict], materiau: str) -> dict:
    """Export → couleur par sommet → import. Un échec est NOMMÉ, la peau unie reste."""
    dossier = dossier_apercus()
    dossier.mkdir(parents=True, exist_ok=True)
    brut, peint = dossier / f"{_nom_fichier(nom)}_peau.obj", dossier / f"{_nom_fichier(nom)}_peint.obj"
    exp = appeler(_code_export_peau(peau, brut))
    if not exp.get("ok") or not exp["result"].get("exporte"):
        return {"peinture": f"non faite : export de la peau impossible ({exp.get('error') or 'aucun fichier'})"}
    try:
        stats = peindre_obj(brut, peint, noeuds, couleurs_par_noeud(noeuds, rgb), marques)
    except (ValueError, OSError, ImportError) as e:
        return {"peinture": f"non faite : {e}"}
    finally:
        brut.unlink(missing_ok=True)
    imp = appeler(_code_import_peint(peint, materiau))
    peint.unlink(missing_ok=True)
    if not imp.get("ok"):
        return {"peinture": f"non faite : import de l'OBJ peint impossible ({imp.get('error')})"}
    return {"peinte": imp["result"]["peinte"], "points": imp["result"]["points"],
            "peinture": f"{stats['sommets']} sommets peints par partie, {stats['taches_sommets']} par les taches"}


@mcp.tool
async def create_object(
    primitive: str = "Sphere3D",
    nom: str = "objet",
    couleur: list[int] | str | None = None,
    materiau: str = "BasicMaterial",
    vue: list[float] | str | None = None,
) -> dict:
    """Pose une primitive ZBrush convertie en PolyMesh3D sculptable, puis rend un aperçu jugé.

    `primitive` : Sphere3D, Cube3D, Cylinder3D, Cone3D, Ring3D, Helix3D, Spiral3D,
    Terrain3D, Plane3D, Gear3D, Arrow3D. Mise en forme ensuite par
    execute_zbrush_code (curseurs Tool:Deformation, voir sa description).
    Les curseurs Deformation agissent sur TOUT le maillage : ils gonflent, tordent,
    effilent un cylindre, ils ne dessinent pas un col ni une lèvre. Vécu le
    2026-12-16 : « vase » = cylindre + Inflate/Bend/Smooth → un bloc bombé, annoncé
    « col rétréci, lèvre évasée ». Décrire ce que montre l'APERÇU, pas l'intention.
    Forme de révolution ARRONDIE (gourde, bouteille, quille) : create_creature avec
    une chaîne verticale de ZSpheres (x = z = 0, y croissant) ; la peau adaptative
    lisse tout et étrangle les passages fins. Profil net (vase à col et lèvre, bol,
    colonne) : create_revolution.
    """
    if primitive not in PRIMITIVES:
        return {"status": "erreur", "error": f"primitive inconnue ; choisir parmi {', '.join(PRIMITIVES)}"}
    try:
        rgb = _couleur(couleur)
        angles = _vue(vue)
        if not re.fullmatch(r"[\w ]{1,40}", materiau):
            raise ValueError("materiau : nom de matériau ZBrush")
    except ValueError as e:
        return {"status": "erreur", "error": str(e)}

    def _faire() -> dict:
        rep = appeler(_code_objet(primitive, rgb, materiau))
        if not rep.get("ok"):
            return {"status": "erreur", "error": rep.get("error")}
        apercu = rendre_apercu(nom, angles if angles is not None else [-20, 35, 0])
        statut = "ok" if apercu.get("status") == "ok" else apercu.get("status", "erreur")
        return {"status": statut, **rep["result"], "apercu": apercu}
    return await asyncio.to_thread(_faire)


@mcp.tool
async def create_revolution(
    profil: list | str,
    nom: str = "revolution",
    epaisseur: float | None = None,
    fond: bool = True,
    segments: int = 48,
    lissage: int = 4,
    subdiv: int = 1,
    couleur: list[int] | str | None = None,
    materiau: str = "BasicMaterial",
    vue: list[float] | str | None = None,
) -> dict:
    """Objet de RÉVOLUTION (vase, bol, bouteille, tasse, colonne, pied de lampe, vis
    sans filet, toupie, pion) : un profil tourné autour de l'axe vertical, importé
    dans ZBrush comme nouvel outil PolyMesh sculptable, puis aperçu jugé.

    `profil` : du PIED vers l'OUVERTURE, y vers le haut. Soit des rayons (hauteurs
    espacées de 0,5), soit des paires [rayon, hauteur] pour régler les hauteurs.
    Le profil passe EXACTEMENT par ces points (lissé entre eux, `lissage` 1-8).
    Rayon 0 permis aux extrémités seulement (pointe de toupie, flèche).
    Ex. vase : [[0.5,0],[0.9,0.6],[1.1,1.4],[0.8,2.2],[0.38,2.9],[0.36,3.4],[0.6,3.7]]
    (pied, ventre, épaule, col étroit, lèvre évasée). Bol : [[0.5,0],[1.2,0.4],[1.6,1.0]].
    Colonne : [[0.6,0],[0.5,0.2],[0.5,3],[0.6,3.2]].

    `epaisseur` : paroi (défaut 6 % du plus grand rayon ; 0 = simple surface). Avec
    `fond`, solide fermé et étanche (imprimable). `fond=False` : tube ouvert aux deux
    bouts. `segments` 8-128 (8 = octogonal, 48 = rond). `subdiv` 0-3 : Divide lissé
    dans ZBrush (×4 faces chaque). Le fichier OBJ source est renvoyé (`obj`).
    """
    try:
        points = valider_profil(_liste(profil, "profil"))
        rgb = _couleur(couleur)
        angles = _vue(vue)
        if not re.fullmatch(r"[\w ]{1,40}", materiau):
            raise ValueError("materiau : nom de matériau ZBrush")
        if not 1 <= int(lissage) <= 8 or not 0 <= int(subdiv) <= 3:
            raise ValueError("lissage dans [1, 8], subdiv dans [0, 3]")
        rmax = max(r for r, _ in points)
        if epaisseur is not None:
            ep = float(epaisseur)
        else:  # profil fermé en pointe au sommet (toupie, flèche) = objet plein
            ep = 0.0 if points[-1][0] <= 0 else round(0.06 * rmax, 4)
        if not 0 <= ep < rmax:
            raise ValueError("epaisseur : dans [0, plus grand rayon[")
        lisse = lisser_profil(points, int(lissage))
        verts, faces = construire_revolution(lisse, int(segments), ep, bool(fond))
    except (ValueError, TypeError) as e:
        return {"status": "erreur", "error": str(e)}
    obj = dossier_apercus() / f"{_nom_fichier(nom)}.obj"

    def _faire() -> dict:
        ecrire_obj(obj, verts, faces)
        rep = appeler(_code_revolution(obj, rgb, materiau, int(subdiv)))
        if not rep.get("ok"):
            return {"status": "erreur", "error": rep.get("error"), "obj": str(obj)}
        apercu = rendre_apercu(nom, angles if angles is not None else [-15, 30, 0])
        statut = "ok" if apercu.get("status") == "ok" else apercu.get("status", "erreur")
        return {"status": statut, **rep["result"], "obj": str(obj), "epaisseur": ep,
                "profil_points": len(lisse), "apercu": apercu}
    return await asyncio.to_thread(_faire)


@mcp.tool
async def render_preview(nom: str = "vue", vue: list[float] | str | None = None, cadrer: bool = True,
                         fond: str = "defaut") -> dict:
    """Rend le canvas en PNG et JUGE l'image (part couverte par l'objet).

    `vue` [rx, ry, rz] en degrés ; sans `vue`, garde la rotation actuelle.
    `cadrer` recentre et met l'objet à l'échelle du document. `fond` "blanc" pour
    un fond blanc uni (le fond gris de ZBrush est remis après). Statut "vide" =
    rien de visible : ne jamais l'annoncer comme un succès.
    """
    try:
        angles = _vue(vue)
        if fond not in ("defaut", "blanc"):
            raise ValueError('fond : "defaut" ou "blanc"')
    except ValueError as e:
        return {"status": "erreur", "error": str(e)}
    return await asyncio.to_thread(rendre_apercu, nom, angles, cadrer, fond == "blanc")


@mcp.tool
async def export_mesh(nom: str = "objet", dossier: str = "") -> dict:
    """Exporte l'outil actif en OBJ (polypaint compris). Défaut : ~/Documents/Klody-ZBrush/."""
    base = Path(dossier).expanduser() if dossier else DOSSIER_EXPORTS
    try:
        base = base.resolve()
        if Path.home().resolve() not in base.parents and base != Path.home().resolve():
            return {"status": "erreur", "error": "dossier d'export : sous le dossier personnel uniquement"}
        base.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"status": "erreur", "error": f"dossier d'export : {e}"}
    chemin = base / f"{_nom_fichier(nom)}.obj"
    code = f"""
import os
out = {str(chemin)!r}
zbc.set_next_filename(out)
zbc.press("Tool:Export")
result = {{"existe": os.path.exists(out), "octets": os.path.getsize(out) if os.path.exists(out) else 0,
          "outil": zbc.get_active_tool_path(), "points": zbc.query_mesh3d(0)[0], "faces": zbc.query_mesh3d(1)[0]}}
"""
    rep = await asyncio.to_thread(appeler, code)
    if not rep.get("ok"):
        return {"status": "erreur", "error": rep.get("error")}
    if not rep["result"]["existe"]:
        return {"status": "erreur", "error": "Tool:Export n'a écrit aucun fichier", **rep["result"]}
    return {"status": "ok", "fichier": str(chemin), **rep["result"]}


# --------------------------------------------------------------------------- #
# Entrée                                                                      #
# --------------------------------------------------------------------------- #


def main() -> None:
    transport = os.getenv("ZBRUSH_MCP_TRANSPORT", "stdio").lower()
    port = int(os.getenv("ZBRUSH_MCP_PORT", "8106"))
    host = os.getenv("ZBRUSH_MCP_HOST", "127.0.0.1")

    valeur = poser_chemin_plugin()
    logger.info("ZBRUSH_PLUGIN_PATH (session) = %s", valeur or "non posé")
    register_health_route(mcp, "com.klody.zbrush-mcp")
    if transport == "http":
        logger.info("ZBrush MCP HTTP : http://%s:%d", host, port)
        mcp.run(transport="http", host=host, port=port)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
