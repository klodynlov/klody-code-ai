"""Blender fermé ⇒ ouvert par le serveur MCP, appel rejoué (integrations/blender/lancement.py).

Vécu le 2026-12-13 : Blender fermé, `execute_blender_code` rend « Ensure Blender
is running… », le modèle demande à l'utilisateur de l'ouvrir. Le module est
chargé par chemin : `integrations/` n'est pas un paquet, et `blmcp` (venv dédié)
n'est pas installé ici — d'où un faux module `connection`.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import types
from pathlib import Path

import pytest

DOSSIER = Path(__file__).resolve().parents[1] / "integrations" / "blender"


def _charger():
    spec = importlib.util.spec_from_file_location("blender_lancement", DOSSIER / "lancement.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lancement = _charger()


def _refus():
    """L'erreur exacte de l'amont quand rien n'écoute sur :9876."""
    try:
        raise ConnectionRefusedError(61, "Connection refused")
    except ConnectionRefusedError as ex:
        try:
            raise ConnectionError("Cannot connect to Blender at 127.0.0.1:9876. Ensure…") from ex
        except ConnectionError as e:
            return e


class Horloge:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def dormir(self, s):
        self.t += s


def _lancer(repond, tourne=False, code=0, stderr=b"", attente=30.0, executer=None,
            confirmation=False):
    h = Horloge()
    appels = []

    def run(cmd, **kw):
        appels.append(cmd)
        return subprocess.CompletedProcess(cmd, code, b"", stderr)

    etat = lancement.lancer_blender(
        attente, repond=repond, tourne=lambda: tourne,
        executer=executer or run, dormir=h.dormir, horloge=h,
        confirmation=lambda: confirmation)
    return etat, appels, h


class TestLancerBlender:
    def test_deja_pret_ne_lance_rien(self):
        etat, appels, _ = _lancer(lambda: True)
        assert etat == {"deja_ouvert": True, "lance": False, "pret": True}
        assert appels == []

    def test_ferme_est_ouvert_puis_attendu(self):
        reponses = iter([False, False, False, True])
        etat, appels, h = _lancer(lambda: next(reponses))
        assert appels == [["open", "-a", "Blender"]]
        assert etat == {"deja_ouvert": False, "lance": True, "pret": True}
        assert h.t == 1.5

    def test_extension_muette_apres_lancement_est_nommee(self):
        etat, _, h = _lancer(lambda: False, attente=30)
        assert etat["lance"] is True and etat["pret"] is False
        assert "30 s" in etat["detail"] and "Rappelle" in etat["detail"]
        assert 30.0 <= h.t <= 30.5

    def test_blender_ouvert_extension_arretee_n_est_jamais_relance(self):
        """Relancer Blender perdrait le travail non sauvegardé."""
        etat, appels, h = _lancer(lambda: False, tourne=True)
        assert appels == []
        assert etat["deja_ouvert"] is True and etat["pret"] is False
        assert "reste ouvert tel quel" in etat["detail"]
        assert h.t == 0.0

    def test_blender_introuvable(self):
        etat, _, _ = _lancer(lambda: False, code=1, stderr=b"Unable to find application named 'Blender'")
        assert "Unable to find application" in etat["erreur"]

    def test_open_absent(self):
        def run(cmd, **kw):
            raise FileNotFoundError("open")
        etat, _, _ = _lancer(lambda: False, executer=run)
        assert "macOS" in etat["erreur"]

    def test_open_bloque(self):
        def run(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 15)
        etat, _, _ = _lancer(lambda: False, executer=run)
        assert "15 s" in etat["erreur"]


class TestBlenderTourne:
    """Vécu au premier tour réel : `pgrep -f <chemin>` trouvait un shell dont la
    commande CITAIT le chemin ⇒ « Blender est ouvert » alors qu'il était fermé."""

    def _ps(self, sortie, code=0):
        return lambda cmd, **kw: subprocess.CompletedProcess(cmd, code, sortie, b"")

    def test_executable_blender_present(self):
        ps = self._ps(b"/sbin/launchd\n/Applications/Blender.app/Contents/MacOS/Blender\n/bin/zsh\n")
        assert lancement.blender_tourne(ps) is True

    def test_un_processus_qui_cite_le_chemin_ne_compte_pas(self):
        """`comm` ne porte que l'exécutable : le shell reste `/bin/zsh`."""
        ps = self._ps(b"/bin/zsh\n/usr/bin/pgrep\n/Applications/Blender.app/Contents/PlugIns/x\n")
        assert lancement.blender_tourne(ps) is False

    def test_on_interroge_les_executables_pas_les_lignes_de_commande(self):
        vus = []

        def ps(cmd, **kw):
            vus.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        lancement.blender_tourne(ps)
        assert vus == [["ps", "-Ao", "comm="]]

    def test_ps_en_panne_ne_dit_pas_ouvert(self):
        assert lancement.blender_tourne(self._ps(b"", code=1)) is False

        def absent(cmd, **kw):
            raise FileNotFoundError("ps")
        assert lancement.blender_tourne(absent) is False


class TestConfirmationMacOS:
    """Vécu au premier essai réel : Blender figé derrière « Voulez-vous vraiment
    l'ouvrir ? ». Le seul cas où l'utilisateur est réellement nécessaire — nommé."""

    def test_fenetre_de_premiere_ouverture_apres_lancement(self):
        etat, appels, _ = _lancer(lambda: False, confirmation=True)
        assert appels == [["open", "-a", "Blender"]]
        assert etat["pret"] is False and etat["detail"] == lancement.DETAIL_CONFIRMATION

    def test_processus_deja_fige_derriere_la_fenetre(self):
        etat, appels, _ = _lancer(lambda: False, tourne=True, confirmation=True)
        assert appels == []
        assert etat["detail"] == lancement.DETAIL_CONFIRMATION

    @pytest.mark.parametrize("sortie,code,attendu", [
        (b"0181;6a4ef000;Homebrew\\x20Cask;01C2", 0, True),   # relevé sur la machine
        (b"01c1;6a4ef000;Homebrew\\x20Cask;01C2", 0, False),  # déjà accepté (bit 0x40)
        (b"", 1, False),                                        # pas de quarantaine
        (b"pas-de-l-hexa;x", 0, False),
    ])
    def test_lecture_du_drapeau_de_quarantaine(self, tmp_path, monkeypatch, sortie, code, attendu):
        app = tmp_path / "Blender.app"
        app.mkdir()
        monkeypatch.setattr(lancement, "_APPLIS", (str(app),))
        def run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, code, sortie, b"")
        assert lancement.confirmation_macos_en_attente(run) is attendu

    def test_application_absente(self, tmp_path, monkeypatch):
        monkeypatch.setattr(lancement, "_APPLIS", (str(tmp_path / "absente.app"),))
        assert lancement.confirmation_macos_en_attente(lambda *a, **k: pytest.fail("inutile")) is False


class TestEnvelopper:
    def _amont(self, sequence):
        appels = []

        def envoyer(code, strict_json):
            appels.append((code, strict_json))
            effet = sequence.pop(0)
            if isinstance(effet, Exception):
                raise effet
            return effet
        return envoyer, appels

    def test_refus_puis_lancement_rejoue_une_fois(self):
        envoyer, appels = self._amont([_refus(), {"status": "ok", "result": 1}])
        lances = []
        send = lancement.envelopper(
            envoyer, lambda: lances.append(1) or {"deja_ouvert": False, "lance": True, "pret": True})
        rep = send("x = 1", False)
        assert appels == [("x = 1", False), ("x = 1", False)]
        assert lances == [1]
        assert rep["status"] == "ok" and rep["klody_note"] == lancement.NOTE_LANCE

    def test_blender_ouvert_ne_touche_a_rien(self):
        envoyer, appels = self._amont([{"status": "ok"}])
        send = lancement.envelopper(envoyer, lambda: pytest.fail("lancement inutile"))
        assert send("x", True) == {"status": "ok"}
        assert len(appels) == 1

    def test_delai_depasse_n_est_jamais_rejoue(self):
        """Le code tourne peut-être encore dans Blender : rejouer = exécuter deux fois."""
        try:
            raise TimeoutError("timed out")
        except TimeoutError as ex:
            try:
                raise ConnectionError("Blender connection timed out") from ex
            except ConnectionError as e:
                delai = e
        envoyer, appels = self._amont([delai])
        send = lancement.envelopper(envoyer, lambda: pytest.fail("ne doit pas lancer"))
        with pytest.raises(ConnectionError, match="timed out"):
            send("x", False)
        assert len(appels) == 1

    def test_reponse_vide_n_est_jamais_rejouee(self):
        envoyer, appels = self._amont([ConnectionError("Empty response from Blender")])
        send = lancement.envelopper(envoyer, lambda: pytest.fail("ne doit pas lancer"))
        with pytest.raises(ConnectionError, match="Empty"):
            send("x", False)
        assert len(appels) == 1

    def test_extension_muette_rend_le_detail_sans_rejouer(self):
        envoyer, appels = self._amont([_refus()])
        send = lancement.envelopper(envoyer, lambda: {
            "deja_ouvert": False, "lance": True, "pret": False, "detail": "ouvert, pas encore prêt"})
        with pytest.raises(ConnectionError, match="pas encore prêt"):
            send("x", False)
        assert len(appels) == 1

    def test_lancement_impossible_nomme_la_cause(self):
        envoyer, _ = self._amont([_refus()])
        send = lancement.envelopper(envoyer, lambda: {"erreur": "Blender introuvable"})
        with pytest.raises(ConnectionError, match="n'a pas pu être ouvert : Blender introuvable"):
            send("x", False)

    def test_second_refus_remonte(self):
        envoyer, appels = self._amont([_refus(), _refus()])
        send = lancement.envelopper(envoyer, lambda: {"deja_ouvert": False, "lance": True, "pret": True})
        with pytest.raises(ConnectionError):
            send("x", False)
        assert len(appels) == 2

    def test_pas_de_note_si_rien_n_a_ete_lance(self):
        envoyer, _ = self._amont([_refus(), {"status": "ok"}])
        send = lancement.envelopper(envoyer, lambda: {"deja_ouvert": True, "lance": False, "pret": True})
        assert "klody_note" not in send("x", False)


class TestInstaller:
    def test_remplace_send_code_une_seule_fois(self):
        connection = types.SimpleNamespace(send_code=lambda code, strict_json: {"status": "ok"})
        premier = lancement.installer(connection)
        assert connection.send_code is premier
        assert lancement.installer(connection) is premier


class TestBranchementServeur:
    """Le serveur réel ne tourne que dans son venv : on vérifie son SOURCE."""

    def test_l_outil_est_dans_la_surface_exposee(self):
        outils = json.loads((DOSSIER / "tools.json").read_text())
        assert lancement.NOM_OUTIL in outils

    def test_l_enveloppe_est_posee_avant_tout_import_d_outil(self):
        """Chaque outil fait `from …connection import send_code` : liaison figée
        à l'import. Installer après = enveloppe jamais appelée, sans erreur."""
        source = (DOSSIER / "server.py").read_text()
        pose = source.index("lancement.installer(connection)")
        assert pose < source.index("from asset_library_tools import")
        assert pose < source.index("importlib.import_module(")
        assert "lancement.register(mcp)" in source
