from types import SimpleNamespace

import pytest
from agent import venus_context as v
from agent.orchestrator import Orchestrator


@pytest.mark.parametrize("query", [
    "Rédige en trois phrases, sans envoi et sans outil.",
    "Audit de mémoire, sans outil ni modification. 150 mots maximum.",
    "Sans utiliser d’outils, réponds en deux lignes.",
    "Sans envoi ni outil, réponse concise.",
])
def test_direct(query):
    assert v.text_only(query) and v.brief(query)
    assert v.direct_route(query).task_type == "explain"


@pytest.mark.parametrize("query", [
    "Sans outil externe, lis le dossier local.",
    "Sans outil de recherche, utilise la calculatrice.",
    "Utilise la compétence QCM sans outil.",
    "Vérifie le dépôt et corrige les tests.",
])
def test_normal(query):
    assert not v.text_only(query)


def test_skills():
    rules = {"slug": "conventions_style"}
    music = {"name": "Synthèse DSP", "description": "retard, fichiers, mémoire et rapport"}
    excel = {"name": "Rapport Excel", "slug": "excel"}
    assert v.relevant([rules, music, excel], "rapport Excel avec retard") == [rules, excel]


def test_history_and_tools():
    messages = [dict(role="system", content="ancien"), dict(role="user", content="avant"),
                dict(role="assistant", content="ok"), dict(role="user", content="sans outil")]
    o = Orchestrator.__new__(Orchestrator)
    o._venus_text = True
    o.memory = SimpleNamespace(messages=messages, ancrer_contexte_tour=lambda c: None)
    o._inject_system_prompt(query="sans outil")
    assert [m["content"] for m in messages] == [v.TEXT_PROMPT, "avant", "ok", "sans outil"]
    assert not o._tools_for_run() and o._injected_skill_slugs == []


def test_budget_venus(monkeypatch):
    from agent import experts, orchestrator
    monkeypatch.setattr(experts, "enabled", lambda: True)
    monkeypatch.setattr(orchestrator, "THINKING_ENABLED", True)
    o = Orchestrator.__new__(Orchestrator)
    o._venus_text = True
    o._current_user_prompt = "Analyse le rapport en 150 mots, sans outil."
    o.last_routing = v.direct_route(o._current_user_prompt)
    assert o._should_think() and o._thinking_budget() == 512
    extra = {"chat_template_kwargs": {"thinking_budget": o._thinking_budget()}}
    experts.adapt("venus125", True, extra)
    assert extra == {"enable_thinking": True, "thinking_budget": 512}
    o._current_user_prompt = "Rédige en trois phrases, sans outil."
    o.last_routing = v.direct_route(o._current_user_prompt)
    assert not o._should_think()


def test_explicit_read_scope():
    q = "Lecture seule, aucun autre outil. Utilise read_skill, list_files puis read_file."
    assert v.read_scope(q) == {"read_skill", "list_files", "read_file"}
    assert not v.read_scope("Lis le dossier avec read_file puis écris le bilan.")
    assert not v.read_scope("Lecture seule, aucun autre outil.")
    o = Orchestrator.__new__(Orchestrator)
    o._read_scope = v.read_scope(q)
    assert o._dispatch_tool("find_tools", {"query": "code"}).startswith("ERREUR")
    assert o._dispatch_tool("write_file", {}).startswith("ERREUR")
    assert v.read_route().max_iterations > 8


def test_budget_read_report(monkeypatch):
    o = Orchestrator.__new__(Orchestrator)
    monkeypatch.setattr(o, "_should_think", lambda: True)
    o._read_scope = frozenset({"read_file"})
    o.last_routing = v.read_route()
    o._current_user_prompt = "Analyse en 350 mots max."
    assert o._thinking_budget() == 1536
    assert not v.short_report("1000 mots maximum")
    assert not v.short_report("350 mots minimum")
