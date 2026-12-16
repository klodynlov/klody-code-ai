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
import struct
import subprocess
import threading
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest
from klody_mcp import zbrush_server as zs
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


class _ZbcEnregistreur:
    """Faux `zbrush.commands` : rejoue le code de create_creature, consigne l'ordre."""

    def __init__(self, avec_classique=True):
        self.appels: list[tuple] = []
        self.avec_classique = avec_classique
        self.outils = ["ZSphere"]

    def exists(self, chemin):
        return chemin != "Tool:Adaptive Skin:Use Classic Skinning" or self.avec_classique

    def get(self, chemin):
        return {"Document:Width": 800, "Document:Height": 600, "Transform:Edit": 1}.get(chemin, 0)

    def set(self, chemin, valeur):
        self.appels.append(("set", chemin, valeur))

    def press(self, chemin):
        self.appels.append(("press", chemin))
        if chemin == "Tool:Adaptive Skin:Make Adaptive Skin":
            self.outils.append("Skin_ZSphere")

    def edit_zsphere(self, fonction, _garder):
        fonction()

    def get_zsphere(self, *_):
        return 1

    def add_zsphere(self, *_):
        return 1

    def set_zsphere(self, *_):
        pass

    def delete_zsphere(self, *_):
        pass

    def get_active_tool_path(self):
        return self.outils[-1]

    def get_tool_count(self):
        return len(self.outils)

    def get_tool_path(self, i):
        return self.outils[i]

    def set_color(self, *_):
        pass

    def canvas_click(self, *_):
        pass

    def query_mesh3d(self, _):
        return [18148]


class TestPeauClassique:
    """Vécu le 2026-12-16 : l'Adaptive Skin MODERNE fige ZBrush (scorpion, 5/5)."""

    def _rejouer(self, zbc):
        code = zs._code_creature(zs.valider_squelette(_squelette()), 4, None, "SkinShade4")
        env = {"zbc": zbc}
        exec(compile(code, "<creature>", "exec"), env)  # nosec B102 — code généré par le serveur
        return env["result"]

    def test_classique_pose_avant_la_peau(self):
        zbc = _ZbcEnregistreur()
        res = self._rejouer(zbc)
        classique = zbc.appels.index(("set", "Tool:Adaptive Skin:Use Classic Skinning", 1))
        peau = zbc.appels.index(("press", "Tool:Adaptive Skin:Make Adaptive Skin"))
        zsphere = zbc.appels.index(("press", "Tool:ZSphere"))
        # Le réglage n'existe que l'outil ZSphere ACTIF : après lui, avant la peau.
        assert zsphere < classique < peau
        assert res["peau"] == "Skin_ZSphere"

    def test_reglage_absent_ne_casse_pas_la_creation(self):
        # Chemin renommé par une future version de ZBrush : la peau se fait quand même.
        zbc = _ZbcEnregistreur(avec_classique=False)
        res = self._rejouer(zbc)
        assert not any(a[1] == "Tool:Adaptive Skin:Use Classic Skinning" for a in zbc.appels)
        assert res["peau"] == "Skin_ZSphere"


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


def _ecrire_bmp(chemin, rgb, bits=24, de_haut_en_bas=False):
    """Écrit un BMP non compressé comme Document:Export de ZBrush (24 bits, bas en haut)."""
    h, w, _ = rgb.shape
    octets = bits // 8
    pas = (w * bits + 31) // 32 * 4
    lignes = np.zeros((h, pas), dtype=np.uint8)
    pixels = rgb[:, :, ::-1]  # RGB → BGR
    if octets == 4:
        pixels = np.concatenate([pixels, np.full((h, w, 1), 255, np.uint8)], axis=2)
    lignes[:, : w * octets] = pixels.reshape(h, w * octets)
    if not de_haut_en_bas:
        lignes = lignes[::-1]
    donnees = lignes.tobytes()
    entete = struct.pack("<2sIHHI", b"BM", 54 + len(donnees), 0, 0, 54)
    dib = struct.pack("<IiiHHIIiiII", 40, w, -h if de_haut_en_bas else h, 1, bits, 0,
                      len(donnees), 2835, 2835, 0, 0)
    chemin.write_bytes(entete + dib + donnees)


class TestCouverture:
    """Jugé sur un BMP lu par numpy seul. Vécu le 2026-12-16 (PR #359) : avec
    Pillow, absent du lock, ce module n'était même pas collecté en CI."""

    @staticmethod
    def _fond(h=120, w=161) -> np.ndarray:
        # Dégradé VERTICAL, comme le canvas ZBrush ; largeur impaire = lignes complétées.
        ligne = np.linspace(0, 70, h, dtype=np.uint8)[:, None, None]
        return np.repeat(np.repeat(ligne, w, axis=1), 3, axis=2)

    def test_fond_seul_est_vide(self, tmp_path):
        p = tmp_path / "vide.bmp"
        _ecrire_bmp(p, self._fond())
        assert zs.couverture_pct(p) < zs.COUVERTURE_MIN_PCT

    def test_objet_mesure(self, tmp_path):
        img = self._fond()
        img[40:80, 50:110] = (60, 140, 50)  # 40×60 sur 120×161 ≈ 12,4 %
        p = tmp_path / "objet.bmp"
        _ecrire_bmp(p, img)
        assert 11 < zs.couverture_pct(p) < 14

    @pytest.mark.parametrize("bits, de_haut_en_bas", [(24, False), (24, True), (32, False)])
    def test_lecture_bmp_exacte(self, tmp_path, bits, de_haut_en_bas):
        rng = np.random.default_rng(0)
        img = rng.integers(0, 256, (7, 13, 3), dtype=np.uint8)
        p = tmp_path / "t.bmp"
        _ecrire_bmp(p, img, bits, de_haut_en_bas)
        assert np.array_equal(zs.lire_bmp_rgb(p), img.astype(np.int16))

    @pytest.mark.parametrize("contenu", [b"", b"PNG" + bytes(60), b"BM" + bytes(52)])
    def test_fichier_illisible_jamais_juge(self, tmp_path, contenu):
        p = tmp_path / "x.bmp"
        p.write_bytes(contenu)
        assert zs.couverture_pct(p) is None
        assert zs.couverture_pct(tmp_path / "absent.bmp") is None

    def test_bmp_tronque_jamais_juge(self, tmp_path):
        p = tmp_path / "t.bmp"
        _ecrire_bmp(p, self._fond())
        p.write_bytes(p.read_bytes()[:-500])
        assert zs.couverture_pct(p) is None

    def _rendre(self, tmp_path, monkeypatch, img):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
        vus = {}

        def faux_appel(code):
            vus["code"] = code
            dossier = Path(tmp_path / zs.NOM_DOSSIER_APERCUS)
            dossier.mkdir(parents=True, exist_ok=True)
            (dossier / "apercu_x.png").write_bytes(b"png")
            if img is not None:
                _ecrire_bmp(dossier / "apercu_x.bmp", img)
            return {"ok": True, "result": {"exporte": True, "outil": "Skin_ZSphere_1", "edit": True}}

        monkeypatch.setattr(zs, "appeler", faux_appel)
        return zs.rendre_apercu("x"), vus["code"]

    def test_image_vide_jamais_un_succes(self, tmp_path, monkeypatch):
        rep, code = self._rendre(tmp_path, monkeypatch, self._fond())
        assert rep["status"] == "vide" and "IMAGE VIDE" in rep["error"]
        # Le script exporte bien les DEUX fichiers, et le BMP de jugement est effacé.
        assert code.count('zbc.press("Document:Export")') == 2 and "apercu_x.bmp" in code
        assert not (tmp_path / zs.NOM_DOSSIER_APERCUS / "apercu_x.bmp").exists()

    def test_objet_visible_est_ok(self, tmp_path, monkeypatch):
        img = self._fond()
        img[30:90, 40:120] = (200, 40, 40)
        rep, _ = self._rendre(tmp_path, monkeypatch, img)
        assert rep["status"] == "ok" and rep["apercu"].endswith("apercu_x.png")

    def test_bmp_absent_non_juge_jamais_ok(self, tmp_path, monkeypatch):
        rep, _ = self._rendre(tmp_path, monkeypatch, None)
        assert rep["status"] == "non_juge" and "BMP" in rep["note"]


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

    def test_delai_nomme_aussi_zbrush_fige(self):
        # Vécu le 2026-12-16 : ZBrush figé (Adaptive Skin moderne), Klody demandait de
        # fermer un dialogue inexistant. Indiscernables de l'extérieur (fil principal
        # à 100 % CPU dans les deux cas, mesuré) : le message nomme les DEUX, fait
        # demander à l'utilisateur, et ne laisse jamais Klody forcer l'arrêt.
        msg = zs.message_delai(45)
        assert "MODAL" in msg and "FIGÉ" in msg and "arrêt forcé" in msg
        assert "Demander à l'utilisateur" in msg and "jamais lui-même" in msg
        assert "plus fréquente" not in msg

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
        monkeypatch.setattr(zs, "rendre_apercu", lambda nom, vue, cadrer=True, fond_blanc=False: {"status": "ok", "vue": vue})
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


# --------------------------------------------------------------------------- #
# Couleur par partie, fond blanc, avertissements (vécu le 2026-12-16 : araignée)
# --------------------------------------------------------------------------- #

# Squelette réellement envoyé par Klody pour « une araignée géante » : pattes de
# 1,2 unité aux racines serrées, rendu en 3-4 moignons soudés.
_ARAIGNEE_KLODY = [
    ('cephalothorax', None, 0, 0, 0, 0.5),
    ('abdomen1', 'cephalothorax', -0.7, 0, 0, 0.6),
    ('abdomen2', 'abdomen1', -1.3, 0, 0, 0.7),
    ('abdomen3', 'abdomen2', -1.9, 0, 0, 0.65),
    ('abdomen4', 'abdomen3', -2.4, 0, 0, 0.5),
    ('patte_gauche1_e', 'cephalothorax', 0.2, -0.15, 0.5, 0.2),
    ('patte_gauche1_c', 'patte_gauche1_e', 0.3, -0.25, 0.8, 0.15),
    ('patte_gauche1_p', 'patte_gauche1_c', 0.2, -0.35, 1.1, 0.12),
    ('patte_gauche2_e', 'cephalothorax', 0, -0.15, 0.6, 0.2),
    ('patte_gauche2_c', 'patte_gauche2_e', 0.1, -0.3, 0.9, 0.15),
    ('patte_gauche2_p', 'patte_gauche2_c', 0, -0.45, 1.2, 0.12),
    ('patte_gauche3_e', 'cephalothorax', -0.2, -0.15, 0.5, 0.2),
    ('patte_gauche3_c', 'patte_gauche3_e', -0.3, -0.3, 0.8, 0.15),
    ('patte_gauche3_p', 'patte_gauche3_c', -0.4, -0.45, 1.1, 0.12),
    ('patte_gauche4_e', 'abdomen1', -0.8, -0.15, 0.4, 0.2),
    ('patte_gauche4_c', 'patte_gauche4_e', -0.9, -0.3, 0.7, 0.15),
    ('patte_gauche4_p', 'patte_gauche4_c', -1.0, -0.45, 1.0, 0.12),
    ('patte_droite1_e', 'cephalothorax', 0.2, -0.15, -0.5, 0.2),
    ('patte_droite1_c', 'patte_droite1_e', 0.3, -0.25, -0.8, 0.15),
    ('patte_droite1_p', 'patte_droite1_c', 0.2, -0.35, -1.1, 0.12),
    ('patte_droite2_e', 'cephalothorax', 0, -0.15, -0.6, 0.2),
    ('patte_droite2_c', 'patte_droite2_e', 0.1, -0.3, -0.9, 0.15),
    ('patte_droite2_p', 'patte_droite2_c', 0, -0.45, -1.2, 0.12),
    ('patte_droite3_e', 'cephalothorax', -0.2, -0.15, -0.5, 0.2),
    ('patte_droite3_c', 'patte_droite3_e', -0.3, -0.3, -0.8, 0.15),
    ('patte_droite3_p', 'patte_droite3_c', -0.4, -0.45, -1.1, 0.12),
    ('patte_droite4_e', 'abdomen1', -0.8, -0.15, -0.4, 0.2),
    ('patte_droite4_c', 'patte_droite4_e', -0.9, -0.3, -0.7, 0.15),
    ('patte_droite4_p', 'patte_droite4_c', -1.0, -0.45, -1.0, 0.12),
    ('crochet_gauche', 'cephalothorax', 0.5, 0.1, 0.25, 0.18),
    ('crochet_droit', 'cephalothorax', 0.5, 0.1, -0.25, 0.18)
]


def _noeuds(tuples):
    return [{"name": n, "parent": p, "x": x, "y": y, "z": z, "radius": r} for n, p, x, y, z, r in tuples]


def _araignee_reference():
    """Araignée aux proportions réelles (58 ZSpheres), rendue proprement le 2026-12-16."""
    n = []

    def add(name, parent, x, y, z, r):
        n.append({"name": name, "parent": parent, "x": x, "y": y, "z": z, "radius": r})

    add("ceph", None, 0, 0, 0, 0.42)
    add("pedicelle", "ceph", -0.45, 0.02, 0, 0.18)
    add("abd1", "pedicelle", -0.85, 0.12, 0, 0.55)
    add("abd2", "abd1", -1.3, 0.2, 0, 0.72)
    add("abd3", "abd2", -1.75, 0.18, 0, 0.62)
    add("abd4", "abd3", -2.1, 0.12, 0, 0.35)
    for cote, s in (("g", 1), ("d", -1)):
        for i, ang in enumerate((35, 70, 105, 145)):
            a = math.radians(ang)
            par = "ceph"
            for k, (d, y, r) in enumerate([(0.48, 0.0, 0.09), (1.0, 0.55, 0.08), (1.55, 0.95, 0.075),
                                           (2.15, 0.55, 0.065), (2.75, -0.15, 0.055), (3.25, -0.6, 0.04)]):
                nom = f"p{cote}{i + 1}_{k}"
                add(nom, par, math.cos(a) * d, y, s * math.sin(a) * d, r)
                par = nom
    for cote, s in (("g", 1), ("d", -1)):
        add(f"chel{cote}", "ceph", 0.42, -0.1, s * 0.13, 0.11)
        add(f"croc{cote}", f"chel{cote}", 0.58, -0.32, s * 0.1, 0.05)
    return n


class TestCouleurParNoeud:
    def test_couleur_gardee_et_validee(self):
        sq = _squelette()
        sq[1]["couleur"] = "[90, 45, 30]"
        propres = zs.valider_squelette(sq)
        assert propres[1]["couleur"] == [90, 45, 30] and "couleur" not in propres[0]

    def test_couleur_invalide_nomme_la_zsphere(self):
        sq = _squelette()
        sq[2]["couleur"] = [300, 0, 0]
        with pytest.raises(ValueError, match=r"'tete'.*0-255"):
            zs.valider_squelette(sq)

    def test_couleur_heritee_par_les_descendants(self):
        sq = _squelette()
        sq[1]["couleur"] = [1, 2, 3]
        propres = zs.valider_squelette(sq)
        # racine : défaut global ; dos : la sienne ; tête : héritée de dos.
        assert zs.couleurs_par_noeud(propres, [9, 9, 9]) == [[9, 9, 9], [1, 2, 3], [1, 2, 3]]
        assert zs.couleurs_par_noeud(propres, None)[0] == zs.COULEUR_PAR_DEFAUT

    def test_le_code_zbrush_ne_recoit_pas_les_couleurs(self):
        sq = _squelette()
        sq[1]["couleur"] = [1, 2, 3]
        code = zs._code_creature(zs.valider_squelette(sq), 4, None, "SkinShade4")
        assert "'couleur'" not in code
        compile(code, "<creature>", "exec")


class TestTaches:
    def test_taches_valides(self):
        t = zs.valider_taches('[{"centre": [0, 1, 0], "rayon": 0.2, "couleur": [200, 0, 0]}]')
        assert t == [{"centre": [0.0, 1.0, 0.0], "rayon": 0.2, "couleur": [200, 0, 0]}]
        assert zs.valider_taches(None) == []

    @pytest.mark.parametrize("taches, cause", [
        ([{"centre": [0, 0, 0], "rayon": 0.2}], "couleur"),
        ([{"centre": [0, 0], "rayon": 0.2, "couleur": [1, 2, 3]}], "centre"),
        ([{"centre": [0, 0, 0], "rayon": 0, "couleur": [1, 2, 3]}], "rayon"),
        ([{"centre": "x", "rayon": 1, "couleur": [1, 2, 3]}], "centre"),
        (["rouge"], "objet"),
        ([{"centre": [0, 0, 0], "rayon": 1, "couleur": [1, 2, 3]}] * 31, "au plus 30"),
    ])
    def test_taches_refusees(self, taches, cause):
        with pytest.raises(ValueError, match=cause):
            zs.valider_taches(taches)


def _obj_sur(noeuds, tmp_path, echelle=1.0):
    """OBJ façon ZBrush : sommets à la surface de chaque ZSphere, #MRGB d'origine."""
    lignes = ["# File exported by ZBrush version 2026", "g Group1"]
    n_v = 0
    for nd in noeuds:
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            r = nd["radius"]
            lignes.append(f"v {(nd['x'] + dx * r) * echelle} {(nd['y'] + dy * r) * echelle} "
                          f"{(nd['z'] + dz * r) * echelle}")
            n_v += 1
    lignes.append("#MRGB " + "ff464646" * n_v)
    lignes += ["f 1 2 3", "f 4 5 6"]
    src = tmp_path / "peau.obj"
    src.write_text("\n".join(lignes) + "\n")
    return src, n_v


def _couleurs_mrgb(chemin):
    hexa = "".join(ligne[6:] for ligne in chemin.read_text().splitlines() if ligne.startswith("#MRGB "))
    return [tuple(int(hexa[i + k:i + k + 2], 16) for k in (2, 4, 6)) for i in range(0, len(hexa), 8)]


class TestPeindreObj:
    def test_chaque_sommet_prend_la_couleur_de_sa_zsphere(self, tmp_path):
        noeuds = zs.valider_squelette([
            {"name": "a", "parent": None, "x": 0, "y": 0, "z": 0, "radius": 0.5},
            {"name": "b", "parent": "a", "x": 3, "y": 0, "z": 0, "radius": 0.5},
            {"name": "c", "parent": "b", "x": 6, "y": 0, "z": 0, "radius": 0.5}])
        src, n_v = _obj_sur(noeuds, tmp_path)
        cible = tmp_path / "peint.obj"
        stats = zs.peindre_obj(src, cible, noeuds, [[10, 0, 0], [0, 20, 0], [0, 0, 30]], [])
        couleurs = _couleurs_mrgb(cible)
        assert stats["sommets"] == n_v == len(couleurs)
        assert couleurs == [(10, 0, 0)] * 6 + [(0, 20, 0)] * 6 + [(0, 0, 30)] * 6
        texte = cible.read_text().splitlines()
        # Ancien #MRGB remplacé, nouveau placé juste après le dernier sommet.
        assert "ff464646" not in cible.read_text()
        dernier_v = max(i for i, ligne in enumerate(texte) if ligne.startswith("v "))
        assert texte[dernier_v + 1].startswith("#MRGB ") and texte[-1] == "f 4 5 6"

    def test_les_taches_peignent_par_dessus(self, tmp_path):
        noeuds = zs.valider_squelette(_squelette())
        src, _ = _obj_sur(noeuds, tmp_path)
        tete = noeuds[2]
        tache = {"centre": [tete["x"], tete["y"] + tete["radius"], tete["z"]], "rayon": 0.05,
                 "couleur": [255, 0, 0]}
        stats = zs.peindre_obj(src, tmp_path / "p.obj", noeuds, [[1, 1, 1]] * 3, [tache])
        couleurs = _couleurs_mrgb(tmp_path / "p.obj")
        assert stats["taches_sommets"] == 1 and couleurs.count((255, 0, 0)) == 1
        assert couleurs[12 + 2] == (255, 0, 0)  # le sommet « haut » de la tête

    def test_tache_ramenee_sur_la_peau(self, tmp_path):
        # Centre visé 0,4 AU-DESSUS de la tête : la tache est quand même posée sur elle.
        noeuds = zs.valider_squelette(_squelette())
        src, _ = _obj_sur(noeuds, tmp_path)
        tete = noeuds[2]
        tache = {"centre": [tete["x"], tete["y"] + tete["radius"] + 0.4, tete["z"]], "rayon": 0.05,
                 "couleur": [255, 0, 0]}
        stats = zs.peindre_obj(src, tmp_path / "p.obj", noeuds, [[1, 1, 1]] * 3, [tache])
        assert stats["taches_sommets"] == 1 and _couleurs_mrgb(tmp_path / "p.obj")[12 + 2] == (255, 0, 0)

    def test_repere_different_refuse_au_lieu_de_peindre_au_hasard(self, tmp_path):
        noeuds = zs.valider_squelette(_squelette())
        src, _ = _obj_sur(noeuds, tmp_path, echelle=10.0)
        with pytest.raises(ValueError, match="repère"):
            zs.peindre_obj(src, tmp_path / "p.obj", noeuds, [[1, 1, 1]] * 3, [])
        assert not (tmp_path / "p.obj").exists()


class TestAvertissements:
    def test_araignee_de_klody_denoncee(self):
        av = zs.avertissements_squelette(zs.valider_squelette(_noeuds(_ARAIGNEE_KLODY)), maximum=50)
        assert len(av) == 4
        assert all("soude" in a and "patte_" in a for a in av)

    @pytest.mark.parametrize("squelette", [_araignee_reference, _squelette])
    def test_squelettes_sains_silencieux(self, squelette):
        assert zs.avertissements_squelette(zs.valider_squelette(squelette())) == []

    def test_racines_de_membres_qui_se_touchent_toleres(self):
        # Deux enfants DIRECTS du même parent se touchant au départ du corps : normal.
        sq = [{"name": "c", "parent": None, "x": 0, "y": 0, "z": 0, "radius": 0.5},
              {"name": "a", "parent": "c", "x": 0.5, "y": 0, "z": 0.1, "radius": 0.2},
              {"name": "b", "parent": "c", "x": 0.5, "y": 0, "z": -0.1, "radius": 0.2}]
        assert zs.avertissements_squelette(zs.valider_squelette(sq)) == []
        sq += [{"name": "a2", "parent": "a", "x": 1.0, "y": 0, "z": 0.05, "radius": 0.15},
               {"name": "b2", "parent": "b", "x": 1.0, "y": 0, "z": -0.05, "radius": 0.15}]
        assert zs.avertissements_squelette(zs.valider_squelette(sq)) == [
            "a2 et b2 se chevauchent (écart 0.10 < rayons 0.30) : la peau les soude"]

    def test_plafond(self):
        av = zs.avertissements_squelette(zs.valider_squelette(_noeuds(_ARAIGNEE_KLODY)), maximum=2)
        assert len(av) == 2


class _ZbcApercu:
    def __init__(self):
        self.appels = []
        self.valeurs = {"Document:Width": 800, "Document:Height": 600, "Document:Back": 40.2,
                        "Document:Range": 0.5, "Color:R": 70, "Color:G": 70, "Color:B": 75,
                        "Transform:Edit": 1}

    def get(self, k):
        return self.valeurs.get(k, 0)

    def set(self, k, v):
        self.appels.append(("set", k, v))

    def press(self, k):
        self.appels.append(("press", k))

    def set_color(self, *rgb):
        self.appels.append(("color", *rgb))

    def set_next_filename(self, f):
        self.appels.append(("fichier", f))

    def get_transform(self):
        return [0] * 9

    def set_transform(self, *a):
        pass

    def query_mesh3d(self, *_):
        return [0, 0, 0, 1, 1, 1]

    def get_active_tool_path(self):
        return "Skin_ZSphere"


class TestFondBlanc:
    def _rejouer(self, tmp_path, fond_blanc):
        zbc = _ZbcApercu()
        env = {"zbc": zbc}
        exec(compile(zs._code_apercu(tmp_path / "a.png", [0, 0, 0], True, fond_blanc),  # nosec B102
                     "<apercu>", "exec"), env)
        return zbc.appels

    def test_blanc_avant_export_puis_gris_restaure(self, tmp_path):
        a = self._rejouer(tmp_path, True)
        exports = [i for i, x in enumerate(a) if x == ("press", "Document:Export")]
        blanc = a.index(("color", 255, 255, 255))
        assert a[blanc + 1] == ("press", "Document:Back") and blanc < exports[0]
        assert ("set", "Document:Range", 0) in a[:blanc]
        # Après les deux exports : dégradé, fond gris (canal relu) et couleur principale remis.
        assert a[exports[-1] + 1:] == [("set", "Document:Range", 0.5), ("color", 40, 40, 40),
                                       ("press", "Document:Back"), ("color", 70, 70, 75)]

    def test_par_defaut_fond_intouche(self, tmp_path):
        a = self._rejouer(tmp_path, False)
        assert ("press", "Document:Back") not in a and not any(x[0] == "color" for x in a)

    def test_fond_inconnu_refuse(self):
        import asyncio
        outil = getattr(zs.create_creature, "fn", zs.create_creature)
        rep = asyncio.run(outil(_squelette(), fond="noir"))
        assert rep["status"] == "erreur" and "fond" in rep["error"]
        apercu = getattr(zs.render_preview, "fn", zs.render_preview)
        assert asyncio.run(apercu(fond="rose"))["status"] == "erreur"


class TestCreaturePeinte:
    def _monter(self, monkeypatch, tmp_path, export_ok=True, import_ok=True):
        import re as _re
        codes = []

        def faux_appel(code):
            codes.append(code)
            if "Make Adaptive Skin" in code:
                return {"ok": True, "result": {"peau": "Skin_ZSphere", "points": 9}}
            if "Tool:Export" in code:
                if not export_ok:
                    return {"ok": False, "error": "pont muet"}
                out = Path(_re.search(r"out = '([^']+)'", code).group(1))
                noeuds = zs.valider_squelette(_squelette())
                src, _ = _obj_sur(noeuds, tmp_path)
                out.write_text(src.read_text())
                return {"ok": True, "result": {"exporte": True, "points": 18}}
            if "Tool:Import" in code:
                return ({"ok": True, "result": {"peinte": "!:/tmp/creature_peint", "points": 18}}
                        if import_ok else {"ok": False, "error": "import refusé"})
            raise AssertionError(code[:80])

        monkeypatch.setattr(zs, "appeler", faux_appel)
        monkeypatch.setattr(zs, "dossier_apercus", lambda: tmp_path / "apercus")
        vus = {}
        monkeypatch.setattr(zs, "rendre_apercu", lambda nom, vue, cadrer=True, fond_blanc=False:
                            vus.update(fond_blanc=fond_blanc) or {"status": "ok"})
        return codes, vus

    def _creer(self, **kw):
        import asyncio
        outil = getattr(zs.create_creature, "fn", zs.create_creature)
        return asyncio.run(outil(**kw))

    def test_couleur_par_partie_export_peinture_import(self, monkeypatch, tmp_path):
        codes, vus = self._monter(monkeypatch, tmp_path)
        sq = _squelette()
        sq[2]["couleur"] = [200, 0, 0]
        rep = self._creer(squelette=sq, couleur=[50, 50, 50], fond="blanc")
        assert rep["status"] == "ok" and rep["peinte"] == "!:/tmp/creature_peint"
        assert "18 sommets peints" in rep["peinture"] and vus["fond_blanc"] is True
        assert ["Make Adaptive Skin" in codes[0], "Tool:Export" in codes[1], "Tool:Import" in codes[2]] == [True] * 3
        # Fichiers de travail effacés.
        assert list((tmp_path / "apercus").glob("*.obj")) == []

    def test_sans_couleur_par_partie_rien_n_est_exporte(self, monkeypatch, tmp_path):
        codes, vus = self._monter(monkeypatch, tmp_path)
        rep = self._creer(squelette=_squelette(), couleur=[50, 50, 50])
        assert len(codes) == 1 and "peinte" not in rep and vus["fond_blanc"] is False

    @pytest.mark.parametrize("export_ok, import_ok, cause", [(False, True, "export"), (True, False, "import")])
    def test_echec_de_peinture_nomme_sans_casser_la_creature(self, monkeypatch, tmp_path,
                                                             export_ok, import_ok, cause):
        self._monter(monkeypatch, tmp_path, export_ok, import_ok)
        rep = self._creer(squelette=_squelette(), taches=[{"centre": [0, 0, 0], "rayon": 1,
                                                           "couleur": [1, 2, 3]}])
        assert rep["status"] == "ok" and rep["peau"] == "Skin_ZSphere" and "peinte" not in rep
        assert rep["peinture"].startswith("non faite") and cause in rep["peinture"]

    def test_avertissements_remontes(self, monkeypatch, tmp_path):
        self._monter(monkeypatch, tmp_path)
        rep = self._creer(squelette=_noeuds(_ARAIGNEE_KLODY))
        assert len(rep["avertissements"]) == 4
