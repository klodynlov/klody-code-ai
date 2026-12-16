"""Aperçus Blender affichés dans le chat de l'app.

Vécu le 2026-12-13 : par le WebSocket de l'app, « crée moi un homme en costume »
réussit en 21 s — et le chat n'affiche que `/var/folders/…/apercu_Homme.png`,
un chemin que l'app ne sait pas ouvrir. L'utilisateur devait aller regarder la
fenêtre Blender pour savoir si c'était bon.

Le chat rend déjà le markdown, images comprises, et l'app parle à cette API.
Deux pièces suffisent donc, sans toucher à l'app :

1. une route qui sert les aperçus du dossier `klody_blender` (et rien d'autre) ;
2. une ligne ajoutée au RÉSULTAT de l'outil, qui donne au modèle l'image
   markdown prête à recopier. Sortie d'outil, pas consigne de prompt : c'est le
   seul canal qui a fait changer la conduite du modèle dans ce dépôt.

Seul le chemin WebSocket ajoute cette ligne : en CLI ou par iMessage, une
adresse `127.0.0.1` dans la réponse ne servirait à rien.

2026-12-16 : même besoin pour ZBrush (`klody_mcp/zbrush_server.py`, aperçus dans
`$TMPDIR/klody_zbrush`). Une SOURCE = un préfixe d'outil, un dossier, une route ;
chaque route ne sert que son dossier.
"""
from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, PlainTextResponse, Response

PREFIXE_OUTIL = "mcp__blender__"
ROUTE = "/api/blender/apercu"
# Même dossier que `render_preview` (integrations/blender/personnage_runtime.py).
NOM_DOSSIER = "klody_blender"
# Trois images au plus : au-delà, la réponse devient une planche que personne
# n'a demandée (un seul appel n'en produit qu'une ou deux).
MAX_IMAGES = 3
# préfixe d'outil -> (dossier sous le temporaire, route). Blender reste décrit par
# les constantes ci-dessus, relues par ses tests.
SOURCES: dict[str, tuple[str, str]] = {
    PREFIXE_OUTIL: (NOM_DOSSIER, ROUTE),
    "mcp__zbrush__": ("klody_zbrush", "/api/zbrush/apercu"),
}

_CHEMIN_PNG = re.compile(r'"((?:/|~)[^"\n]{1,400}\.png)"')


def dossier(nom_dossier: str = NOM_DOSSIER) -> Path:
    """Dossier des aperçus, relu à l'appel (les tests redirigent le temporaire)."""
    return Path(tempfile.gettempdir()) / nom_dossier


def base_url() -> str:
    """Adresse de cette API vue par l'app (klody-ui : `API_BASE`, en dur)."""
    return os.getenv("KLODY_API_URL", "http://127.0.0.1:8000").rstrip("/")


def _apercu_servi(nom: str, nom_dossier: str = NOM_DOSSIER) -> Path | None:
    """Le fichier du dossier d'aperçus qui porte EXACTEMENT ce nom, ou None.

    Anti-traversée, même patron que `/api/files` : le chemin rendu vient de
    `iterdir()`, jamais de l'entrée (un nom à `/` n'égale aucun fichier). Un
    lien symbolique est écarté — il permettrait de faire servir n'importe quel
    fichier par un nom en `.png`.
    """
    base = dossier(nom_dossier)
    if not nom.lower().endswith(".png") or not base.is_dir():
        return None
    for fichier in base.iterdir():
        if fichier.name == nom and fichier.is_file() and not fichier.is_symlink():
            return fichier
    return None


def _apercus_cites(resultat: str, nom_dossier: str = NOM_DOSSIER) -> list[Path]:
    """Aperçus EXISTANTS du dossier que ce résultat d'outil nomme, sans doublon."""
    try:
        base = dossier(nom_dossier).resolve()
    except OSError:
        return []
    trouves: list[Path] = []
    for brut in _CHEMIN_PNG.findall(resultat):
        try:
            chemin = Path(brut).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        # Un `output_path` choisi par l'utilisateur vit ailleurs : pas de lien,
        # la route ne le servirait pas — un lien mort serait pire que le chemin.
        if chemin.parent != base:
            continue
        servi = _apercu_servi(chemin.name, nom_dossier)
        if servi is not None and servi not in trouves:
            trouves.append(servi)
    return trouves[:MAX_IMAGES]


def note_pour_le_chat(nom_outil: str, resultat: str) -> str:
    """Ligne à ajouter au résultat d'un outil Blender, ou "" s'il n'y a rien à montrer.

    L'adresse porte la date de modification du fichier : `apercu_Homme.png` est
    réécrit à chaque rendu sous le même nom, et sans elle l'app réafficherait
    l'ancienne image depuis son cache.
    """
    source = next((v for k, v in SOURCES.items() if nom_outil.startswith(k)), None)
    if source is None:
        return ""
    nom_dossier, route = source
    lignes = []
    for fichier in _apercus_cites(resultat, nom_dossier):
        try:
            version = fichier.stat().st_mtime_ns
        except OSError:
            continue
        lignes.append(f"![Aperçu {fichier.stem}]({base_url()}{route}/{fichier.name}?v={version})")
    if not lignes:
        return ""
    return (
        "\n\n[affichage] L'utilisateur ne voit PAS cette image tant qu'elle n'est pas "
        "dans la réponse. Pour la lui montrer, recopier telle quelle, sur sa propre "
        "ligne, sans bloc de code :\n" + "\n".join(lignes)
    )


def _route(nom_dossier: str) -> Callable[[str], Awaitable[Response]]:
    async def apercu(nom: str) -> Response:
        fichier = _apercu_servi(nom, nom_dossier)
        if fichier is None:
            return PlainTextResponse("Aperçu introuvable", status_code=404)
        # `no-store` : le fichier change sous le même nom (cf. note_pour_le_chat).
        return FileResponse(fichier, media_type="image/png", headers={"Cache-Control": "no-store"})
    return apercu


def installer(app: FastAPI) -> None:
    """Branche une route d'aperçu par source (Blender, ZBrush) sur l'application."""
    for nom_dossier, route in SOURCES.values():
        app.add_api_route(route + "/{nom}", _route(nom_dossier), methods=["GET"])
