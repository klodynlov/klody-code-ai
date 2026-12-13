"""Personnage humain et aperçu vérifié (integrations/blender/personnage_*.py).

Vécu le 2026-12-13 : « crée moi un homme en 3D » ⇒ script improvisé par le
modèle, image ENTIÈREMENT grise (caméra sans orientation), succès annoncé quand
même. Le runtime tourne dans Blender (`bpy`) : il est jugé en vrai par
`integrations/blender/verify_personnage_runtime.py`. Ici, ce qui se vérifie sans
Blender : le dispatch, la surface exposée, et l'accord outil ↔ runtime.
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

DOSSIER = Path(__file__).resolve().parents[1] / "integrations" / "blender"


def _charger():
    spec = importlib.util.spec_from_file_location("blender_personnage", DOSSIER / "personnage_tools.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


outils = _charger()
RUNTIME = (DOSSIER / "personnage_runtime.py").read_text()


def _serveur():
    envois = []

    def envoyer(code, strict_json=False):
        envois.append((code, strict_json))
        return {"status": "ok", "result": {"status": "ok"}}

    serveur = FastMCP("test-personnage")
    outils.register(serveur, send_code=envoyer)
    return serveur, envois


def _arguments_envoyes(code):
    """Rejoue le dispatch généré, le runtime Blender remplacé par un témoin."""
    recus = {}

    def temoin(nom):
        def appel(**arguments):
            recus[nom] = arguments
            return {"status": "ok"}
        return appel

    # nosec B102 - exec volontaire : on exécute la SEULE ligne de dispatch
    # produite par make_code, pour vérifier que les arguments y restent des données.
    exec(code[len(RUNTIME):], {n: temoin(n) for n in outils.TOOL_NAMES})  # nosec B102
    return recus


class TestDispatch:
    def test_operation_hors_liste_refusee(self):
        with pytest.raises(ValueError):
            outils.make_code('__import__("os").system', {})

    def test_un_nom_piege_reste_une_donnee(self):
        piege = 'Homme " \\ \'\nraise RuntimeError("injecté")'
        recus = _arguments_envoyes(outils.make_code("create_human_figure", {"name": piege}))
        assert recus == {"create_human_figure": {"name": piege}}

    def test_le_runtime_part_en_tete_du_code(self):
        assert outils.make_code("render_preview", {}).startswith(RUNTIME)


class TestOutils:
    def test_les_trois_outils_sont_enregistres(self):
        serveur, _ = _serveur()
        noms = {o.name for o in asyncio.run(serveur.list_tools())}
        assert noms == {"create_human_figure", "list_human_assets", "render_preview"}

    def test_la_description_nomme_la_demande_de_l_incident(self):
        """Le modèle choisit sur la description : elle doit porter « homme » et « 3D »."""
        serveur, _ = _serveur()
        description = {o.name: o.description for o in asyncio.run(serveur.list_tools())}
        for mot in ("homme", "femme", "personnage", "3D", "tête", "bras", "jambes",
                    "sculpte", "modulable", "articule", "age_years", "rig",
                    "dressed", "outfit", "costume", "skin", "hair", "clothes", "list_human_assets"):
            assert mot in description["create_human_figure"], mot
        assert "vide" in description["render_preview"]

    def test_creer_un_homme_part_avec_ses_arguments(self):
        serveur, envois = _serveur()
        asyncio.run(serveur.call_tool("create_human_figure", {"height_m": 1.75}))
        (code, strict), = envois
        assert strict is True
        recus = _arguments_envoyes(code)["create_human_figure"]
        assert recus["height_m"] == 1.75
        assert recus["gender"] == "homme" and recus["name"] == "" and recus["replace"] is False

    def test_apercu_sans_liste_envoie_une_liste_vide(self):
        """`None` ne traverse pas le runtime : il itère sur object_names."""
        serveur, envois = _serveur()
        asyncio.run(serveur.call_tool("render_preview", {}))
        recus = _arguments_envoyes(envois[0][0])["render_preview"]
        assert recus["object_names"] == [] and recus["use_scene_camera"] is False


class TestAccordAvecLeRuntime:
    """Un argument d'outil que le runtime ne connaît pas = TypeError DANS Blender,
    à l'usage seulement. On le lit dans les deux sources."""

    def _parametres_runtime(self, fonction):
        arbre = ast.parse(RUNTIME)
        definition = next(n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name == fonction)
        return {a.arg for a in definition.args.args}

    @pytest.mark.parametrize("nom", sorted(outils.TOOL_NAMES))
    def test_chaque_argument_d_outil_existe_dans_le_runtime(self, nom):
        serveur, _ = _serveur()
        schema = {o.name: o.inputSchema for o in asyncio.run(serveur.list_tools())}[nom]
        assert set(schema["properties"]) <= self._parametres_runtime(nom)

    def test_le_seuil_d_image_vide_est_un_demi_pour_cent(self):
        """Littéral : l'incident couvrait 0 %, le personnage cadré ~20 %."""
        arbre = ast.parse(RUNTIME)
        valeur = next(n.value.value for n in arbre.body if isinstance(n, ast.Assign)
                      and n.targets[0].id == "_COUVERTURE_MIN")
        assert valeur == 0.005

    def test_une_image_vide_n_est_jamais_dite_ok(self):
        """Le verdict « vide » existe dans les deux sorties : aucun objet, aucun pixel."""
        assert RUNTIME.count("'status': 'vide'") + RUNTIME.count("resultat['status'] = 'vide'") >= 2
        assert "IMAGE VIDE" in RUNTIME


class TestBranchementServeur:
    def test_surface_exposee(self):
        exposes = json.loads((DOSSIER / "tools.json").read_text())
        assert set(exposes) >= outils.TOOL_NAMES

    def test_le_rendu_non_verifie_n_est_plus_expose(self):
        """`render_thumbnail_to_path` rend depuis la caméra de la scène sans rien
        mesurer : c'est lui qui a rendu « ok » sur l'image grise de l'incident."""
        assert "render_thumbnail_to_path" not in json.loads((DOSSIER / "tools.json").read_text())

    def test_le_serveur_enregistre_les_outils(self):
        source = (DOSSIER / "server.py").read_text()
        assert "personnage_tools.register(mcp)" in source
        assert "personnage_tools.TOOL_NAMES" in source
        # Après l'enveloppe d'ouverture automatique : sinon Blender fermé = échec.
        assert source.index("lancement.installer(connection)") < source.index("import personnage_tools")
