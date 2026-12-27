from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from agent.venus_prose import Plan, plan, revise
from agent.venus_verify import word_count
from api.streaming import make_stream_api


@pytest.mark.parametrize("text,expected", [
    ("Sans outil. Rédige une note de 450 à 550 mots. Quatre sections.", Plan(450, 550, 4)),
    ("Écris un conte entre 120 et 150 mots.", Plan(120, 150, 0)),
    ("Compose un récit de 350–420 mots en 3 parties.", Plan(350, 420, 3)),
    ("Raconte en exactement 150 mots.", Plan(150, 150, 0)),
    ("Rédige un texte en 200 mots maximum.", None),
    ("Écris une liste de 100 mots.", None),
    ("Écris un article de 400 à 300 mots.", None),
    ("Rédige deux récits de 200 mots chacun.", None),
    ("Écris un article de 200 mots et un titre de 8 mots.", None),
    ("Rédige une note en 1 200 mots.", None),
    ("Écris un document JSON de 400 mots.", None),
    ("Relis cet article de 400 mots.", None),
    ("Rédige un résumé de ce texte de 300 mots.", None),
    ("Écris en 150 mots par section.", None),
    ("Raconte en 150 mots et 5 paragraphes.", None),
    ([], None),
])
def test_plan(text, expected):
    assert plan(text) == expected


def sentence(n, start="Ici"):
    return start + " la" * (n - 2) + " fin."


request = "Sans outil. Rédige une note entre 100 et 120 mots."
draft = "Début.\n\n" + sentence(36, "780") + "\n\nEt ensuite ?"
replacement = sentence(105, "780")


@pytest.mark.parametrize("edit", ["ALERTE.", "OK.", "Trop court.", replacement[:-1],
                                  replacement.replace("780", "781"), replacement + "\n###",
                                  replacement + " https://site.test.", sentence(140, "780")])
def test_reject(edit):
    assert revise(plan(request), request, draft, lambda _: (edit, None)) is None


def test_revise():
    result = revise(plan(request), request, draft, lambda _: (replacement, None))
    assert result == f"Début.\n\n{replacement}\n\nEt ensuite ?"
    assert word_count(result) == 108
    assert revise(plan(request), request, result, None) is None
    assert revise(plan(request), request, draft, lambda _: (replacement, [{}])) is None


def test_shorter():
    text = "Début.\n\n" + sentence(110) + "\n\n" + sentence(45) + " Et ensuite ?"
    new = revise(plan(request), request, text, lambda _: (sentence(62, "Voilà"), None))
    assert new and word_count(new) == 110 and new.endswith("Et ensuite ?")


def stream_draft(model, replies):
    client = Mock()
    def chunks(text):
        delta = SimpleNamespace(content=text, tool_calls=None)
        return [SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)]
    create = client.chat.completions.create
    create.side_effect = [chunks(x) for x in replies]
    events = []
    orch = SimpleNamespace(llm=SimpleNamespace(client=client, model=model, total_tokens=0))
    stream = make_stream_api(orch, events.append, None)
    messages = [{"role": "user", "content": request}]
    answer, tools = stream(messages)
    assert not tools and messages[0]["content"] == request
    return answer, create.call_args_list, events


def test_stream():
    answer, calls, events = stream_draft("venus125", [draft, replacement])
    assert len(calls) == 2
    assert calls[0].kwargs["messages"][0]["content"].startswith(request + "\n\nVise 110")
    assert calls[0].kwargs["extra_headers"] == {"X-Klody-Review": "venus125"}
    from agent import experts
    assert calls[1].kwargs.get("extra_headers") == ({"X-Klody-Review": "complete"} if experts.enabled() else None)
    assert answer.endswith("Et ensuite ?") and replacement in answer
    assert [e["content"] for e in events if e["type"] == "stream_trim"] == [answer]


def test_warning():
    answer, _calls, events = stream_draft("venus125", [draft, "ALERTE.", "OK"])
    assert answer == draft
    assert any("39 mots" in e.get("content", "") for e in events if e["type"] == "reasoning")


def test_small_model_unchanged():
    answer, calls, _events = stream_draft("venus35", [draft, "OK"])
    assert calls[0].kwargs["messages"][0]["content"] == request
    assert answer == draft and len(calls) == 2


def test_word_count_authoritative():
    text = sentence(100, "Bonjour")
    answer, calls, events = stream_draft("venus125", [text, '{"avant":"Bonjour la","après":"Ici"}'])
    check = calls[-1].kwargs["messages"][1]["content"]
    assert "Rédige une note." in check and "100 et 120" not in check
    assert answer == text
    assert any("Révision écartée" in e.get("content", "") for e in events)


def test_section_plan_and_feasible_revision():
    note = plan("Rédige une note de 450 à 550 mots en quatre sections.")
    assert "3 paragraphes par section" in note.hint()
    assert "4 phrases" in note.hint()
    text = sentence(195) + "\n\n" + sentence(50) + "\n\n" + sentence(150)
    edit = sentence(115, "Autrement")
    assert edit in revise(note, request, text, lambda _: (edit, None))


def test_review_keeps_section_count_and_facts():
    from agent.venus_prose import review_request

    prompt = "Rédige une note de 450 à 550 mots en 4 sections. 780 colis arrivent à 11 h 30."
    checked = review_request(prompt)
    assert "450" not in checked and "550" not in checked
    assert "4 sections. 780 colis arrivent à 11 h 30." in checked


def test_prose_tools_passthrough():
    client = Mock()
    text = sentence(105)
    delta = SimpleNamespace(content=text, tool_calls=None)
    create = client.chat.completions.create
    create.return_value = [SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)]
    orch = SimpleNamespace(llm=SimpleNamespace(client=client, model="venus125", total_tokens=0))
    orch.llm.extract_mixed_tool_call = Mock(return_value=(text, None))
    stream = make_stream_api(orch, lambda _: None, None)
    messages = [{"role": "user", "content": request}]
    stream(messages, tools=[{"type": "function", "function": {"name": "read_file"}}])
    assert create.call_args_list[0].kwargs["messages"] == messages
    assert "extra_headers" not in create.call_args_list[0].kwargs


def test_hints_preserve_explicit_constraints():
    note = "Rédige une note de 310 à 380 mots. Distingue les faits des actions proposées."
    story = "Écris un conte de 180 à 220 mots qui se termine sur un choix irréversible."
    assert "Vise 345 mots" in plan(note).hint(note)
    assert "acte irrévocable" in plan(story).hint(story)
    assert "irrévocable" not in plan(note).hint(note)
