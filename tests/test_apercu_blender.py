"""Aperçus Blender dans le chat de l'app : note ajoutée au résultat d'outil, route.

Le câblage dans le WebSocket est testé dans
`tests/integration/test_websocket_chat.py::TestApercuBlenderDansLeChat`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from api import apercu_blender
from fastapi import FastAPI
from fastapi.testclient import TestClient

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture
def dossier(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.delenv("KLODY_API_URL", raising=False)
    d = tmp_path / "klody_blender"
    d.mkdir()
    return d


@pytest.fixture
def client(dossier: Path) -> TestClient:
    app = FastAPI()
    apercu_blender.installer(app)
    return TestClient(app)


def _resultat(*chemins: Path | str) -> str:
    return json.dumps({"status": "ok", "result": {"apercus": [str(c) for c in chemins]}}, indent=2)


class TestNote:
    def test_un_apercu_du_dossier_donne_l_image_markdown(self, dossier: Path):
        image = dossier / "apercu_Homme.png"
        image.write_bytes(_PNG)
        note = apercu_blender.note_pour_le_chat("mcp__blender__create_human_figure", _resultat(image))
        version = image.stat().st_mtime_ns
        assert (
            f"![Aperçu apercu_Homme](http://127.0.0.1:8000/api/blender/apercu/apercu_Homme.png?v={version})"
            in note
        )
        assert "ne voit PAS" in note

    def test_l_adresse_change_quand_le_fichier_est_reecrit(self, dossier: Path):
        """Même nom à chaque rendu : sans version, l'app réaffiche l'ancienne image."""
        image = dossier / "apercu_Homme.png"
        image.write_bytes(_PNG)
        avant = apercu_blender.note_pour_le_chat("mcp__blender__render_preview", _resultat(image))
        os.utime(image, ns=(1, 1))
        apres = apercu_blender.note_pour_le_chat("mcp__blender__render_preview", _resultat(image))
        assert avant != apres

    def test_un_autre_outil_n_ajoute_rien(self, dossier: Path):
        image = dossier / "apercu_Homme.png"
        image.write_bytes(_PNG)
        assert apercu_blender.note_pour_le_chat("read_file", _resultat(image)) == ""

    def test_un_chemin_hors_du_dossier_n_ajoute_rien(self, dossier: Path, tmp_path: Path):
        """`output_path` choisi ailleurs : la route ne le servirait pas, pas de lien mort."""
        ailleurs = tmp_path / "rendu.png"
        ailleurs.write_bytes(_PNG)
        sous = dossier / "sous"
        sous.mkdir()
        (sous / "a.png").write_bytes(_PNG)
        # Même nom présent dans le dossier : le lien montrerait une AUTRE image.
        (dossier / "rendu.png").write_bytes(_PNG)
        (dossier / "a.png").write_bytes(_PNG)
        resultat = _resultat(ailleurs, sous / "a.png", dossier / ".." / "rendu.png")
        assert apercu_blender.note_pour_le_chat("mcp__blender__render_preview", resultat) == ""

    def test_un_fichier_absent_n_ajoute_rien(self, dossier: Path):
        resultat = _resultat(dossier / "apercu_Fantome.png")
        assert apercu_blender.note_pour_le_chat("mcp__blender__render_preview", resultat) == ""

    def test_sans_doublon_et_trois_images_au_plus(self, dossier: Path):
        images = [dossier / f"apercu_{i}.png" for i in range(5)]
        for image in images:
            image.write_bytes(_PNG)
        note = apercu_blender.note_pour_le_chat(
            "mcp__blender__render_preview", _resultat(images[0], images[0], *images))
        assert note.count("![Aperçu") == 3
        assert note.count("apercu_0.png") == 1

    def test_l_adresse_de_l_api_se_regle(self, dossier: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("KLODY_API_URL", "http://127.0.0.1:8123/")
        image = dossier / "apercu_Homme.png"
        image.write_bytes(_PNG)
        note = apercu_blender.note_pour_le_chat("mcp__blender__render_preview", _resultat(image))
        assert "(http://127.0.0.1:8123/api/blender/apercu/apercu_Homme.png?v=" in note


class TestRoute:
    def test_sert_l_image(self, client: TestClient, dossier: Path):
        (dossier / "apercu_Homme.png").write_bytes(_PNG)
        reponse = client.get("/api/blender/apercu/apercu_Homme.png?v=12")
        assert reponse.status_code == 200
        assert reponse.headers["content-type"] == "image/png"
        assert reponse.headers["cache-control"] == "no-store"
        assert reponse.content == _PNG

    def test_inconnu_404(self, client: TestClient):
        assert client.get("/api/blender/apercu/rien.png").status_code == 404

    def test_dossier_absent_404(self, client: TestClient, dossier: Path):
        dossier.rmdir()
        assert client.get("/api/blender/apercu/apercu_Homme.png").status_code == 404

    def test_ne_sert_que_des_png(self, client: TestClient, dossier: Path):
        (dossier / "scene.blend").write_bytes(b"BLENDER")
        assert client.get("/api/blender/apercu/scene.blend").status_code == 404

    def test_traversee_refusee(self, client: TestClient, dossier: Path, tmp_path: Path):
        (tmp_path / "secret.png").write_bytes(_PNG)
        for nom in ("..%2Fsecret.png", "%2E%2E%2Fsecret.png", "..%5Csecret.png"):
            assert client.get(f"/api/blender/apercu/{nom}").status_code == 404, nom

    def test_lien_symbolique_refuse(self, client: TestClient, dossier: Path, tmp_path: Path):
        """Un `.png` qui pointe ailleurs ferait servir n'importe quel fichier."""
        secret = tmp_path / "secret.txt"
        secret.write_text("clé")
        (dossier / "piege.png").symlink_to(secret)
        assert client.get("/api/blender/apercu/piege.png").status_code == 404
        assert apercu_blender.note_pour_le_chat(
            "mcp__blender__render_preview", _resultat(dossier / "piege.png")) == ""


class TestApercuZBrush:
    """Même voie pour ZBrush (2026-12-16) : son dossier, sa route, rien d'autre."""

    def test_un_apercu_zbrush_donne_sa_route(self, dossier: Path):
        zdir = dossier.parent / "klody_zbrush"
        zdir.mkdir()
        image = zdir / "apercu_dragon.png"
        image.write_bytes(b"\x89PNG")
        note = apercu_blender.note_pour_le_chat("mcp__zbrush__create_creature", _resultat(image))
        assert "/api/zbrush/apercu/apercu_dragon.png?v=" in note

    def test_un_apercu_blender_cite_par_zbrush_n_est_pas_servi(self, dossier: Path):
        dossier.mkdir(exist_ok=True)
        image = dossier / "apercu_Homme.png"
        image.write_bytes(b"\x89PNG")
        assert apercu_blender.note_pour_le_chat("mcp__zbrush__render_preview", _resultat(image)) == ""

    def test_route_zbrush_ne_sert_que_son_dossier(self, client: TestClient, dossier: Path):
        dossier.mkdir(exist_ok=True)
        (dossier / "apercu_Homme.png").write_bytes(b"\x89PNG")
        assert client.get("/api/zbrush/apercu/apercu_Homme.png").status_code == 404
        zdir = dossier.parent / "klody_zbrush"
        zdir.mkdir()
        (zdir / "apercu_dragon.png").write_bytes(b"\x89PNG")
        r = client.get("/api/zbrush/apercu/apercu_dragon.png")
        assert r.status_code == 200 and r.content == b"\x89PNG"
