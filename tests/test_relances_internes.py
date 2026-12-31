"""Les relances de l'orchestrateur ne s'affichent pas sous « Vous ».

Vécu le 2026-12-31 : en rouvrant une session, « ⚠ Tu as appelé
`run_applescript` 8 fois de suite… » et « Ton budget d'itérations vient d'être
prolongé… » apparaissaient comme des messages de l'utilisateur.
"""
import ast
from pathlib import Path

import config
import pytest
from agent.memory import ConversationMemory, est_relance_interne

RACINE = Path(__file__).resolve().parent.parent
RELANCE = "⚠ Tu as appelé `run_applescript` 8 fois de suite."


@pytest.fixture()
def memoire(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_DIR", tmp_path)
    m = ConversationMemory(session_id="relances")
    m.add_message("user", "Créer un raccourci")
    m.messages.append({"role": "user", "content": RELANCE, "timestamp": None})
    m.add_message("assistant", "Fait.")
    # Même texte, mais écrit par l'utilisateur : il doit rester.
    m.add_message("user", RELANCE)
    return m


def test_relance_masquee_vrai_message_garde(memoire):
    from api.server import _export_messages

    assert [m["content"] for m in _export_messages(memoire)] == [
        "Créer un raccourci", "Fait.", RELANCE]


def test_rechargement_ne_modifie_pas_la_session(memoire):
    from api.server import _export_messages

    avant = memoire.memory_file.read_bytes()
    rechargee = ConversationMemory.load_from_file(memoire.memory_file)
    assert len(_export_messages(rechargee)) == 3
    assert memoire.memory_file.read_bytes() == avant
    # Le modèle, lui, voit toujours la relance.
    assert sum(m["content"] == RELANCE for m in rechargee.messages) == 2


def test_sans_cle_timestamp_le_message_reste():
    assert not est_relance_interne({"role": "user", "content": "ping"})
    assert not est_relance_interne({"role": "assistant", "content": "x", "timestamp": None})


def _ajouts_directs_user():
    """Tout dict `role: user` posé à la main dans `….memory.messages`."""
    for f in sorted((RACINE / "agent").rglob("*.py")):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr in ("append", "insert")
                    and ast.unparse(n.func.value).endswith("memory.messages")
                    and n.args and isinstance(n.args[-1], ast.Dict)):
                continue
            champs = {ast.unparse(k): ast.unparse(v)
                      for k, v in zip(n.args[-1].keys, n.args[-1].values, strict=True) if k is not None}
            if champs.get("'role'") == "'user'":
                yield f"{f.relative_to(RACINE)}:{n.lineno}", champs.get("'timestamp'")


def test_toute_relance_porte_la_marque():
    """Une garde ajoutée sans `"timestamp": None` réapparaîtrait sous « Vous »."""
    sites = list(_ajouts_directs_user())
    assert len(sites) >= 15, "le balayage ne trouve plus les relances : il ne juge plus rien"
    assert [lieu for lieu, date in sites if date != "None"] == []
