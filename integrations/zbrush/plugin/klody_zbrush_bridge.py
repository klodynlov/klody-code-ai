"""Klody ZBrush Bridge — serveur TCP local exécuté DANS ZBrush 2026 (Python 3.11 embarqué).

Chargé au démarrage de ZBrush via ZBRUSH_PLUGIN_PATH (qui exécute tous les *.py du
dossier). Écoute 127.0.0.1:9879 (9876 = Blender, 9877 = KlodyBridge, 9878 = Ableton).

Protocole : une requête JSON par ligne, une réponse JSON par ligne.
    {"op": "ping"}
    {"op": "exec", "code": "..."}
Le code reçoit `zbc` (zbrush.commands), `zbu` (zbrush.utils) et un `print` capturé ;
il affecte son résultat à la variable `result` (sérialisable JSON, sinon repr).

POURQUOI un timer GCD et pas un fil : vécu le 2026-12-16, première version à fil
`threading` — le port s'ouvrait mais même `ping` restait sans réponse. ZBrush garde
le GIL sur le fil principal quand aucun script ne tourne : un fil Python n'est
jamais ordonnancé. L'API n'offre ni minuterie ni file d'événements. On pose donc
un timer libdispatch sur la FILE PRINCIPALE (ctypes) : son rappel s'exécute sur le
fil principal de ZBrush, entre deux événements de l'interface — même modèle que le
`bpy.app.timers` de l'addon Blender. Bénéfice : les appels `zbc` partent du fil qui
les attend, aucune question de sûreté entre fils. Coût au repos : un `accept`
non bloquant toutes les 50 ms.

Le code exécuté bloque l'interface pendant sa durée, comme tout script ZBrush.

Refuse tout hôte autre que 127.0.0.1. Ce n'est PAS un bac à sable : le code a tous
les droits du processus ZBrush.
"""
from __future__ import annotations

import ctypes
import json
import re
import socket
import time
import traceback

try:
    from zbrush import commands as zbc
    from zbrush import utils as zbu
except ImportError:  # hors ZBrush (tests)
    zbc = None
    zbu = None

HOST = "127.0.0.1"
PORT = 9879
VERSION = "0.3.1"
PERIODE_NS = 50_000_000  # 50 ms
MAX_REQUETE = 8 * 1024 * 1024

# Survit aux rechargements du module dans la VM persistante de ZBrush.
import builtins as _b  # noqa: E402

_STATE: dict = getattr(_b, "_klody_zbrush_state", None) or {}
_b._klody_zbrush_state = _STATE


def _jsonable(value):
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return repr(value)


# Fonctions de `zbc` qui prennent un chemin d'interface en premier argument.
_A_CHEMIN = frozenset({"press", "un_press", "toggle", "set", "get", "get_max", "get_min",
                       "set_max", "set_min", "click"})


# Rangée GoZ de la palette Tool (GoZ | All | Visible | R) : chaque bouton envoie le
# maillage vers une appli externe et ouvre des dialogues MODAUX en chaîne.
# Vécu le 2026-12-16 : le modèle a écrit `zbc.press("Tool:Selection:All")` pour
# « tout sélectionner ». ZBrush IGNORE les composants intermédiaires inconnus
# (mesuré : exists("Tool:Bidon:Bidule:GoZ") = True) et a pressé Tool:All = GoZ ▸ Tout
# → « No version of Photoshop found! » → recherche Cinema 4D → choix d'appli GoZ,
# qu'aucun clic en arrière-plan ne ferme. ZBrush a dû être quitté.
_GOZ = re.compile(r"^\s*tool\s*:(?:.*:)?\s*(?:goz|all|visible|r)\s*$", re.IGNORECASE)


class _ZbcGarde:
    """`zbc` qui NOMME un chemin d'interface inexistant au lieu de l'ignorer.

    Vécu le 2026-12-16, premier essai réel par l'app : `zbc.set("Tool:Deformation:
    Transpose X", 0.3)` (chemin inventé par le modèle) réussissait EN SILENCE ;
    Klody a renvoyé 5 fois le même script sans effet, puis conclu que « l'API ne
    supporte pas la sculpture ». `press` levait, lui, « Interface item could not be
    found » — sans dire lequel.
    """

    def __getattr__(self, nom):
        fonction = getattr(zbc, nom)
        if nom not in _A_CHEMIN:
            return fonction

        def gardee(chemin, *args, **kwargs):
            if isinstance(chemin, str) and _GOZ.match(chemin):
                raise PermissionError(
                    f"{chemin!r} est (ou se résout en) un bouton GoZ de la palette Tool : "
                    "il ouvre des dialogues modaux qui bloquent ZBrush. Refusé. ZBrush "
                    "ignore les sous-palettes inconnues d'un chemin ; il n'existe pas de "
                    "« tout sélectionner » à presser avant une déformation.")
            if isinstance(chemin, str) and not zbc.exists(chemin):
                raise LookupError(
                    f"élément d'interface introuvable : {chemin!r}. Ne pas deviner un "
                    "chemin : vérifier avec zbc.exists(...) (certains n'existent que pour "
                    "l'outil actif, ex. Tool:Adaptive Skin pour un ZSphere).")
            return fonction(chemin, *args, **kwargs)
        return gardee


def _exec(code: str) -> dict:
    out: list[str] = []

    def _print(*args, sep=" ", end="\n", **_kw):
        out.append(sep.join(str(a) for a in args) + end)

    env = {"zbc": _ZbcGarde() if zbc is not None else None, "zbu": zbu, "print": _print,
           "result": None, "__name__": "__klody__"}
    t0 = time.monotonic()
    try:
        # Exécuter le code reçu EST la fonction du pont (outil execute_zbrush_code) :
        # écoute sur 127.0.0.1 seul, connexions d'ailleurs refusées.
        exec(compile(code, "<klody>", "exec"), env)  # nosec B102
        ok, err = True, None
    except Exception:
        ok, err = False, traceback.format_exc(limit=8)
    return {
        "ok": ok,
        "result": _jsonable(env.get("result")),
        "stdout": "".join(out)[-20000:],
        "error": err,
        "duration_s": round(time.monotonic() - t0, 3),
    }


def _repondre(req: dict) -> dict:
    op = req.get("op")
    if op == "ping":
        return {"ok": True, "result": {"bridge": "klody-zbrush", "version": VERSION,
                                       "started": _STATE.get("started"),
                                       "ticks": _STATE.get("ticks", 0),
                                       "zbrush_api": zbc is not None}}
    if op == "exec":
        return _exec(str(req.get("code", "")))
    if op == "reload":
        # Relit ce fichier dans le MÊME espace de noms : le timer appelle `_tick`, qui
        # résout `_servir`/`_exec` par leur nom à chaque appel → nouvelle version prise.
        fichier = _STATE.get("fichier")
        espace = _STATE.get("globals")
        if not fichier or espace is None:
            return {"ok": False, "error": "rechargement impossible : relancer ZBrush"}
        with open(fichier, encoding="utf-8") as f:
            exec(compile(f.read(), fichier, "exec"), espace)  # nosec B102 — ce fichier-ci
        return {"ok": True, "result": {"version": espace.get("VERSION")}}
    return {"ok": False, "error": f"op inconnue : {op!r}"}


def _servir(conn: socket.socket) -> None:
    with conn:
        # Le client écrit sa ligne d'un trait : une attente courte suffit, et borne
        # le gel de l'interface si un client ouvre sans rien envoyer.
        conn.settimeout(5)
        buf = b""
        try:
            while b"\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
                if len(buf) > MAX_REQUETE:
                    return
        except OSError:
            return
        try:
            resp = _repondre(json.loads(buf.split(b"\n", 1)[0]))
        except Exception:
            resp = {"ok": False, "error": traceback.format_exc(limit=4)}
        try:
            conn.settimeout(30)
            conn.sendall(json.dumps(resp).encode() + b"\n")
        except OSError:
            # Client parti avant la réponse (délai dépassé côté MCP) : rien à qui
            # répondre, et `_servir` tourne dans le timer de ZBrush — ne jamais lever.
            return


def _tick(_ctx) -> None:
    """Rappel du timer, sur le fil principal de ZBrush. Ne lève jamais."""
    try:
        _STATE["ticks"] = _STATE.get("ticks", 0) + 1
        srv = _STATE.get("server")
        if srv is None:
            return
        for _ in range(4):  # quelques connexions en attente au plus par tick
            try:
                conn, addr = srv.accept()
            except (BlockingIOError, OSError):
                return
            if addr[0] != HOST:
                conn.close()
                continue
            conn.setblocking(True)
            _servir(conn)
    except Exception:
        traceback.print_exc()


def _armer_timer() -> None:
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.dispatch_source_create.restype = ctypes.c_void_p
    lib.dispatch_source_create.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    lib.dispatch_source_set_timer.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64]
    lib.dispatch_source_set_event_handler_f.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.dispatch_resume.argtypes = [ctypes.c_void_p]
    lib.dispatch_time.restype = ctypes.c_uint64
    lib.dispatch_time.argtypes = [ctypes.c_uint64, ctypes.c_int64]
    type_timer = ctypes.addressof(ctypes.c_char.in_dll(lib, "_dispatch_source_type_timer"))
    file_principale = ctypes.addressof(ctypes.c_char.in_dll(lib, "_dispatch_main_q"))
    src = lib.dispatch_source_create(type_timer, 0, 0, file_principale)
    if not src:
        raise RuntimeError("dispatch_source_create a échoué")
    rappel = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(_tick)
    lib.dispatch_source_set_event_handler_f(src, ctypes.cast(rappel, ctypes.c_void_p))
    lib.dispatch_source_set_timer(src, lib.dispatch_time(0, PERIODE_NS), PERIODE_NS, 10_000_000)
    lib.dispatch_resume(src)
    # Garder des références : un rappel ctypes ramassé = plantage de ZBrush.
    _STATE.update(lib=lib, source=src, rappel=rappel)


def start() -> bool:
    if _STATE.get("server") is not None:
        return True
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((HOST, PORT))
    except OSError as e:
        print(f"[klody-zbrush] port {PORT} occupé : {e}")
        srv.close()
        return False
    srv.listen(8)
    srv.setblocking(False)
    _STATE.update(server=srv, started=time.strftime("%Y-%m-%dT%H:%M:%S"))
    if _STATE.get("source") is None:
        _armer_timer()
    print(f"[klody-zbrush] pont {VERSION} à l'écoute sur {HOST}:{PORT} (timer file principale)")
    return True


if zbc is not None:
    if "__file__" in globals():
        _STATE["fichier"] = __file__
    _STATE["globals"] = globals()
    start()
