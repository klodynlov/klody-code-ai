"""Serveur MCP ZBrush : ce qui se juge sans ZBrush ouvert.

Le chemin réel (pont dans ZBrush 2026.1.2, créature construite et rendue) a été
rejoué à la main le 2026-12-16 ; ici on verrouille les décisions du serveur :
squelette refusé AVANT d'envoyer quoi que ce soit, appels modaux refusés, image
vide jamais annoncée comme réussie, délai dépassé NOMMÉ, ZBrush ouvert jamais
relancé, plugin AJOUTÉ (jamais écrasé) à ZBRUSH_PLUGIN_PATH.
"""
from __future__ import annotations

import json
import math
import socket
import subprocess
import threading
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest
from klody_mcp import zbrush_server as zs
from PIL import Image
from tools.context_selection import select_servers


def _squelette() -> list[dict]:
    return [
        {"name": "bassin", "parent": None, "x": 0, "y": 0, "z": 0, "radius": 0.5},
        {"name": "dos", "parent": "bassin", "x": 0.9, "y": 0.1, "z": 0, "radius": 0.6},
        {"name": "tete", "parent": "dos", "x": 1.8, "y": 0.8, "z": 0, "radius": 0.35},
    ]


class TestSquelette:
    def test_squelette_valide_normalise(self):
        propres = zs.valider_squelette(_squelette())
        assert [n["name"] for n in propres] == ["bassin", "dos", "tete"]
        assert propres[0]["parent"] is None and propres[2]["radius"] == 0.35

    @pytest.mark.parametrize("casse, cause", [
        (lambda s: [*s, dict(s[1])], "double"),
        (lambda s: [s[0], s[2], s[1]], "APRÈS"),
        (lambda s: [*s, {"name": "x", "parent": None, "x": 0, "y": 0, "z": 0, "radius": 1}], "UNE racine"),
        (lambda s: [*s[:2], {**s[2], "radius": 0}], "rayon"),
        (lambda s: [*s[:2], {**s[2], "x": "loin"}], "numériques"),
        (lambda s: s[:1], "entre 2 et 300"),
    ])
    def test_squelette_refuse_avec_cause_nommee(self, casse, cause):
        with pytest.raises(ValueError, match=cause):
            zs.valider_squelette(casse(_squelette()))

    def test_le_code_inverse_y_et_coupe_le_dynamesh(self):
        # Repère ZSphere y vers le BAS (vécu) ; DynaMesh ≠ 0 fige les facettes (vécu).
        code = zs._code_creature(zs.valider_squelette(_squelette()), 4, [10, 20, 30], "SkinShade4")
        assert '-nd["y"]' in code
        assert 'zbc.set("Tool:Adaptive Skin:DynaMesh Resolution", 0)' in code
        compile(code, "<creature>", "exec")

    def test_code_objet_compile(self):
        compile(zs._code_objet("Cube3D", None, "BasicMaterial"), "<objet>", "exec")


class TestRefusModal:
    @pytest.mark.parametrize("code", [
        'zbc.press("Tool:Surface:Noise")',
        "zbc.press('Tool:Rename')",
        'zbc.message_ok("x")',
        'zbc.ask_string("nom")',
        'zbc.press("LightBox")',
    ])
    def test_appel_modal_refuse(self, code):
        assert zs.refus_modal(code)

    @pytest.mark.parametrize("code", [
        'zbc.press("Tool:Surface:Apply To Mesh")',
        'zbc.set("Tool:Surface:Scale", 2)',
        'result = zbc.get_active_tool_path()',
    ])
    def test_appel_ordinaire_passe(self, code):
        assert zs.refus_modal(code) == ""

    def test_l_outil_refuse_sans_rien_envoyer(self, monkeypatch):
        envoye = []
        monkeypatch.setattr(zs, "appeler", lambda code: envoye.append(code) or {"ok": True})
        import asyncio
        rep = asyncio.run(zs.execute_zbrush_code.fn('zbc.press("Tool:Surface:Noise")')
                          if hasattr(zs.execute_zbrush_code, "fn")
                          else zs.execute_zbrush_code('zbc.press("Tool:Surface:Noise")'))
        assert rep["ok"] is False and "NoiseMaker" in rep["error"] and envoye == []


class TestCouverture:
    @staticmethod
    def _fond(h=120, w=160) -> np.ndarray:
        # Dégradé VERTICAL, comme le canvas ZBrush.
        ligne = np.linspace(0, 70, h, dtype=np.uint8)[:, None, None]
        return np.repeat(np.repeat(ligne, w, axis=1), 3, axis=2)

    def test_fond_seul_est_vide(self, tmp_path):
        p = tmp_path / "vide.png"
        Image.fromarray(self._fond()).save(p)
        assert zs.couverture_pct(p) < zs.COUVERTURE_MIN_PCT

    def test_objet_mesure(self, tmp_path):
        img = self._fond()
        img[40:80, 50:110] = (60, 140, 50)  # 40×60 sur 120×160 = 12,5 %
        p = tmp_path / "objet.png"
        Image.fromarray(img).save(p)
        assert 11 < zs.couverture_pct(p) < 14

    def test_image_vide_jamais_un_succes(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

        def faux_appel(code):
            chemin = Path(tmp_path / zs.NOM_DOSSIER_APERCUS / "apercu_x.png")
            chemin.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(self._fond()).save(chemin)
            return {"ok": True, "result": {"exporte": True, "outil": "Skin_ZSphere_1", "edit": True}}

        monkeypatch.setattr(zs, "appeler", faux_appel)
        rep = zs.rendre_apercu("x")
        assert rep["status"] == "vide" and "IMAGE VIDE" in rep["error"]


class TestPont:
    def test_delai_depasse_est_nomme(self, monkeypatch):
        # Un pont qui accepte et ne répond jamais = ZBrush bloqué par un modal.
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        monkeypatch.setattr(zs, "PONT_PORT", srv.getsockname()[1])
        tenu = []
        threading.Thread(target=lambda: tenu.append(srv.accept()), daemon=True).start()
        rep = zs._appel_brut({"op": "ping"}, delai=0.3)
        srv.close()
        assert rep["timeout"] is True and "MODAL" in rep["error"] and "zbrush_status" in rep["error"]

    def test_reponse_lue(self, monkeypatch):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        monkeypatch.setattr(zs, "PONT_PORT", srv.getsockname()[1])

        def repondre():
            conn, _ = srv.accept()
            with conn:
                conn.recv(1024)
                conn.sendall(json.dumps({"ok": True, "result": 42}).encode() + b"\n")

        threading.Thread(target=repondre, daemon=True).start()
        assert zs._appel_brut({"op": "ping"}, delai=2) == {"ok": True, "result": 42}
        srv.close()

    def test_port_ferme_leve_injoignable(self, monkeypatch):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        monkeypatch.setattr(zs, "PONT_PORT", port)
        with pytest.raises(zs.PontInjoignable):
            zs._appel_brut({"op": "ping"})

    def test_zbrush_ouvert_sans_pont_jamais_relance(self, monkeypatch):
        lances = []
        monkeypatch.setattr(zs, "_processus_zbrush", lambda: True)
        monkeypatch.setattr(zs, "_appel_brut", lambda *a, **k: (_ for _ in ()).throw(zs.PontInjoignable("x")))
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: lances.append(a))
        rep = zs.lancer_zbrush()
        assert rep["status"] == "erreur" and "ne ferme jamais" in rep["error"] and lances == []


class TestCheminPlugin:
    def _faux_launchctl(self, monkeypatch, actuel: str) -> list[list[str]]:
        appels: list[list[str]] = []

        def run(cmd, **_k):
            appels.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=actuel + "\n" if cmd[1] == "getenv" else "")

        monkeypatch.setattr(subprocess, "run", run)
        return appels

    def test_ajoute_sans_ecraser(self, monkeypatch):
        appels = self._faux_launchctl(monkeypatch, "/autre/plugins")
        valeur = zs.poser_chemin_plugin()
        assert valeur == f"/autre/plugins:{zs.DOSSIER_PLUGIN}"
        assert appels[-1] == ["/bin/launchctl", "setenv", "ZBRUSH_PLUGIN_PATH", valeur]

    def test_deja_present_rien_a_ecrire(self, monkeypatch):
        appels = self._faux_launchctl(monkeypatch, str(zs.DOSSIER_PLUGIN))
        zs.poser_chemin_plugin()
        assert all(c[1] != "setenv" for c in appels)


class TestRoutage:
    DISPO: ClassVar[set[str]] = {"blender", "zbrush", "web"}

    @pytest.mark.parametrize("demande, attendu", [
        ("crée une créature en 3D", {"zbrush"}),
        ("Crée moi un dragon dans ZBrush", {"zbrush"}),
        ("sculpte un crâne", {"zbrush"}),
        ("cree moi un enfant en 3D", {"blender"}),
        ("une créature dans Blender", {"blender", "zbrush"}),
    ])
    def test_zbrush_l_emporte_sur_les_alias_generiques(self, demande, attendu):
        assert select_servers(demande, self.DISPO) == attendu


class TestListesEnChaine:
    """Vécu le 2026-12-16 : Qwen envoie `"couleur": "[139, 0, 0]"` et répète l'appel refusé."""

    def test_couleur_et_vue_en_chaine_json(self):
        assert zs._couleur("[139, 0, 0]") == [139, 0, 0]
        assert zs._couleur([139.0, 0.0, 0.0]) == [139, 0, 0]
        assert zs._vue("[-25, 30, 0]") == [-25.0, 30.0, 0.0]

    def test_squelette_en_chaine_json(self):
        propres = zs.valider_squelette(zs._liste(json.dumps(_squelette()), "squelette"))
        assert len(propres) == 3

    @pytest.mark.parametrize("brut", ["rouge", "[1, 2]", "{\"r\": 1}", "[300, 0, 0]"])
    def test_couleur_illisible_refusee_avec_cause(self, brut):
        with pytest.raises(ValueError, match="couleur"):
            zs._couleur(brut)

    def test_l_outil_accepte_les_chaines(self, monkeypatch):
        import asyncio
        vus = {}

        def faux_appel(code):
            vus["code"] = code
            return {"ok": True, "result": {"peau": "Skin_ZSphere_9", "points": 1}}

        monkeypatch.setattr(zs, "appeler", faux_appel)
        monkeypatch.setattr(zs, "rendre_apercu", lambda nom, vue, cadrer=True: {"status": "ok", "vue": vue})
        outil = getattr(zs.create_creature, "fn", zs.create_creature)
        rep = asyncio.run(outil(json.dumps(_squelette()), couleur="[139, 0, 0]", vue="[-25, 30, 0]"))
        assert rep["status"] == "ok" and rep["apercu"]["vue"] == [-25.0, 30.0, 0.0]
        assert "[139, 0, 0]" in vus["code"]


class TestPontGardeChemins:
    """Vécu le 2026-12-16 : `zbc.set` sur un chemin inventé réussissait en silence,
    Klody a renvoyé 5 fois le même script sans effet."""

    @pytest.fixture
    def pont(self, monkeypatch):
        import importlib.util

        chemin = zs.DOSSIER_PLUGIN / "klody_zbrush_bridge.py"
        spec = importlib.util.spec_from_file_location("klody_zbrush_bridge_test", chemin)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # hors ZBrush : zbc = None, start() non appelé

        class FauxZbc:
            def __init__(self):
                self.poses = []

            def exists(self, chemin):
                return chemin == "Tool:Deformation:Taper"

            def set(self, chemin, valeur):
                self.poses.append((chemin, valeur))

            def get_active_tool_path(self):
                return "PM3D_Cylinder3D"

        faux = FauxZbc()
        monkeypatch.setattr(mod, "zbc", faux)
        return mod, faux

    def test_chemin_inexistant_nomme(self, pont):
        mod, faux = pont
        rep = mod._exec('zbc.set("Tool:Deformation:Transpose X", 0.3)')
        assert rep["ok"] is False
        assert "Tool:Deformation:Transpose X" in rep["error"] and "introuvable" in rep["error"]
        assert faux.poses == []

    def test_chemin_reel_passe(self, pont):
        mod, faux = pont
        rep = mod._exec('zbc.set("Tool:Deformation:Taper", 50)\nresult = zbc.get_active_tool_path()')
        assert rep["ok"] is True and rep["result"] == "PM3D_Cylinder3D"
        assert faux.poses == [("Tool:Deformation:Taper", 50)]


class TestGoZ:
    """Vécu le 2026-12-16 : `Tool:Selection:All` → GoZ ▸ Tout → dialogues Photoshop."""

    @pytest.mark.parametrize("code", [
        'zbc.press("Tool:Selection:All")', 'zbc.press("Tool:GoZ")',
        "zbc.press('Tool:Bidon:Visible')", 'zbc.press("Tool:R")'])
    def test_serveur_refuse_la_rangee_goz(self, code):
        assert "GoZ" in zs.refus_modal(code)

    @pytest.mark.parametrize("code", [
        'zbc.set("Tool:Deformation:Taper", 30)', 'zbc.press("Tool:Polypaint:Colorize")',
        'zbc.set("Tool:Geometry:SDiv", 3)', 'zbc.press("Tool:Make PolyMesh3D")'])
    def test_serveur_laisse_passer_le_reste(self, code):
        assert zs.refus_modal(code) == ""

    def test_pont_refuse_un_chemin_goz_construit(self, monkeypatch):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "klody_zbrush_bridge_goz", zs.DOSSIER_PLUGIN / "klody_zbrush_bridge.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        presses = []

        class FauxZbc:
            def exists(self, chemin):
                return True  # ZBrush résout « Tool:X:All » en Tool:All

            def press(self, chemin):
                presses.append(chemin)

        monkeypatch.setattr(mod, "zbc", FauxZbc())
        rep = mod._exec('p = "Tool:" + "Selection" + ":All"\nzbc.press(p)')
        assert rep["ok"] is False and "GoZ" in rep["error"]
        assert presses == []
        assert mod._exec('zbc.press("Tool:Deformation:Taper")')["ok"] is True


VASE = [[0.5, 0], [0.9, 0.6], [1.1, 1.4], [0.8, 2.2], [0.38, 2.9], [0.36, 3.4], [0.6, 3.7]]


def _aretes(faces):
    from collections import Counter

    return Counter(tuple(sorted((f[i], f[(i + 1) % len(f)]))) for f in faces for i in range(len(f)))


def _volume_signe(verts, faces):
    vol = 0.0
    for f in faces:
        a = verts[f[0]]
        for b, c in ((verts[f[i]], verts[f[i + 1]]) for i in range(1, len(f) - 1)):
            vol += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                    + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6
    return vol


class TestRevolution:
    """Vécu le 2026-12-16 : « vase » → cylindre bombé, puis gourde. Le tour donne le profil."""

    def test_profil_rayons_seuls_espaces_de_0_5(self):
        assert zs.valider_profil([1, 2, 1]) == [(1.0, 0.0), (2.0, 0.5), (1.0, 1.0)]

    @pytest.mark.parametrize("profil, motif", [
        ([1], "entre 2"),
        ([[1, 0], [1, 0]], "croissantes"),
        ([[1, 1], [1, 0]], "croissantes"),
        ([1, 0, 1], "milieu"),
        ([1, -2], r"\[0, 50\]"),
        ([1, "a"], "rayon"),
        ([[1, 0], [1, 2, 3]], "rayon"),
        ([1, float("nan")], r"\[0, 50\]"),
    ])
    def test_profil_refuse_avec_cause(self, profil, motif):
        with pytest.raises(ValueError, match=motif):
            zs.valider_profil(profil)

    def test_lissage_passe_par_chaque_point_et_reste_monotone(self):
        pts = zs.valider_profil(VASE)
        lisse = zs.lisser_profil(pts, 4)
        for p in pts:
            assert any(abs(p[0] - q[0]) < 1e-9 and abs(p[1] - q[1]) < 1e-9 for q in lisse)
        hauteurs = [h for _, h in lisse]
        assert hauteurs == sorted(set(hauteurs)) and all(r > 0 for r, _ in lisse)
        assert len(lisse) == (len(pts) - 1) * 4 + 1

    def test_vase_epais_est_etanche_et_oriente_vers_l_exterieur(self):
        verts, faces = zs.construire_revolution(zs.lisser_profil(zs.valider_profil(VASE), 4), 32, 0.07, True)
        assert set(_aretes(faces).values()) == {2}       # étanche : chaque arête vue 2 fois
        assert _volume_signe(verts, faces) > 0           # normales vers l'extérieur

    def test_volume_de_la_paroi_est_celui_attendu(self):
        # Cylindre r=1, h=2, paroi 0,1, fond : V = π(1²·2 − 0,9²·1,9), à la facettisation près.
        verts, faces = zs.construire_revolution([(1.0, 0.0), (1.0, 2.0)], 128, 0.1, True)
        attendu = math.pi * (1 * 2 - 0.81 * 1.9)
        assert _volume_signe(verts, faces) == pytest.approx(attendu, rel=0.01)

    def test_tube_ouvert_sans_fond_est_etanche(self):
        verts, faces = zs.construire_revolution([(1.0, 0.0), (1.2, 1.0)], 16, 0.1, False)
        assert set(_aretes(faces).values()) == {2} and _volume_signe(verts, faces) > 0

    def test_toupie_pointue_aux_deux_bouts_est_pleine_et_fermee(self):
        verts, faces = zs.construire_revolution([(0, 0), (1, 0.5), (0.2, 1.2), (0, 1.5)], 24, 0.0, True)
        assert set(_aretes(faces).values()) == {2} and _volume_signe(verts, faces) > 0

    def test_pointe_au_sommet_avec_epaisseur_refusee(self):
        with pytest.raises(ValueError, match="plein"):
            zs.construire_revolution([(1, 0), (0, 1)], 16, 0.1, True)

    @pytest.mark.parametrize("segments", [7, 129])
    def test_segments_bornes(self, segments):
        with pytest.raises(ValueError, match="segments"):
            zs.construire_revolution([(1, 0), (1, 1)], segments)

    def test_obj_ecrit_et_relisible(self, tmp_path):
        verts, faces = zs.construire_revolution([(1, 0), (1, 1)], 8, 0.0, True)
        chemin = tmp_path / "t.obj"
        zs.ecrire_obj(chemin, verts, faces)
        lignes = chemin.read_text().splitlines()
        assert sum(1 for x in lignes if x.startswith("v ")) == len(verts)
        indices = [int(i) for x in lignes if x.startswith("f ") for i in x.split()[1:]]
        assert min(indices) == 1 and max(indices) == len(verts)

    def test_outil_accepte_chaine_et_importe_sur_primitive(self, monkeypatch, tmp_path):
        import asyncio

        vus = {}

        def faux_appel(code):
            vus["code"] = code
            return {"ok": True, "result": {"outil_actif": "!:vase", "points": 1}}

        monkeypatch.setattr(zs, "appeler", faux_appel)
        monkeypatch.setattr(zs, "dossier_apercus", lambda: tmp_path)
        monkeypatch.setattr(zs, "rendre_apercu", lambda nom, vue, cadrer=True: {"status": "ok"})
        outil = getattr(zs.create_revolution, "fn", zs.create_revolution)
        rep = asyncio.run(outil(json.dumps(VASE), nom="vase", couleur="[40, 70, 130]"))
        assert rep["status"] == "ok" and rep["epaisseur"] == pytest.approx(0.066)
        assert (tmp_path / "vase.obj").exists()
        assert "[40, 70, 130]" in vus["code"]

    @pytest.mark.parametrize("edit", [True, False])
    def test_import_toujours_sur_une_primitive_parametrique(self, edit, tmp_path):
        """Importer sur un PolyMesh REMPLACE son maillage : le travail de l'utilisateur."""
        actions = []

        class FauxZbc:
            outils: ClassVar[list[str]] = ["Skin_Utilisateur"]
            actif = "Skin_Utilisateur"

            def get(self, chemin):
                return {"Transform:Edit": edit, "Document:Width": 960, "Document:Height": 720}[chemin]

            def exists(self, chemin):
                return True

            def press(self, chemin):
                actions.append(("press", chemin, self.actif))
                if chemin == "Tool:Import":
                    self.outils.append("!:vase")
                elif chemin.startswith("Tool:") and chemin[5:] in ("Cube3D", "!:vase"):
                    self.actif = chemin[5:]

            def get_tool_count(self):
                return len(self.outils)

            def get_tool_path(self, i):
                return self.outils[i]

            def get_active_tool_path(self):
                return self.actif

            def query_mesh3d(self, *a):
                return [0.0] * 6

            def __getattr__(self, nom):
                return lambda *a, **k: actions.append((nom, a, self.actif))

        env = {"zbc": FauxZbc()}
        exec(compile(zs._code_revolution(tmp_path / "v.obj", [1, 2, 3], "SkinShade4", 1),
                     "<revolution>", "exec"), env)
        imports = [a for a in actions if a[:2] == ("press", "Tool:Import")]
        assert len(imports) == 1 and imports[0][2] == "Cube3D"
        assert env["result"]["importe"] == "!:vase"

    def test_outil_refuse_sans_toucher_zbrush(self, monkeypatch):
        import asyncio

        monkeypatch.setattr(zs, "appeler", lambda code: pytest.fail("ZBrush appelé"))
        outil = getattr(zs.create_revolution, "fn", zs.create_revolution)
        rep = asyncio.run(outil([1, 0, 1]))
        assert rep["status"] == "erreur" and "milieu" in rep["error"]
        rep = asyncio.run(outil([1, 1], epaisseur=5))
        assert rep["status"] == "erreur" and "epaisseur" in rep["error"]
