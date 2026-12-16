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
