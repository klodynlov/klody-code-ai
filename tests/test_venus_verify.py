import pytest
from agent.venus_verify import verify


def check(rows, answer=""):
    messages = [{"role":"user","content":"Audit LIV"}] + [
        {"role":"tool","name":"read_file","content":s} for s in rows]
    return verify(messages, "", answer, None)

files = ["tour,revision,prepared,locker\nZ,2,22,3\nZ,1,80,0\nZ,2,22,3\nQ,1,30,1",
         "tour,traite,certifie\nQ,15,non\nZ,20,oui", "Confirmer Z auprès du quai."]

def test_revision_and_unverified():
    status, note, warning = check(files)
    assert status == "recalcul" and not warning
    assert "48 hors Locker" in note and "52 = 20" in note and "2 restants" in note
    assert "Confirmer Z" in note
    assert check(files, "Confirmer Z auprès du quai")[1].count("Confirmer Z") == 1

@pytest.mark.parametrize("line", ["Z,2,3,1", "W,1,2,1", "Z,3,1,5", "Z,3,10,1"])
def test_conflicts(line):
    assert check([files[0]+"\n"+line,files[1]])[0] == "incomplet"

@pytest.mark.parametrize("result,calls,status", [("OK",None,"relu"),("ALERTE incohérence",None,"réserve"),("OK",[{}],"indéterminé")])
def test_review(result,calls,status):
    assert verify([{"role":"user","content":"JSON"}], "", "{}", lambda _: (result,calls))[:2] == (status,"")


@pytest.mark.parametrize("model", ["venus35", "venus125"])
@pytest.mark.parametrize("review", ["ALERTE nombre incorrect", RuntimeError("offline"), "OK"])
def test_stream_isolated_review(model, review):
    from types import SimpleNamespace as NS
    from unittest.mock import Mock

    from api.streaming import make_stream_api

    def chunks(text):
        return [NS(choices=[NS(delta=NS(content=text, tool_calls=None))], usage=None)]

    client = Mock()
    create = client.chat.completions.create
    create.side_effect = [chunks("123"), review if isinstance(review, Exception) else chunks(review)]
    events = []
    orch = NS(llm=NS(client=client, model=model, total_tokens=0))
    stream = make_stream_api(orch, events.append, None)
    assert stream([{"role": "user", "content": "Calcul"}]) == ("123", None)
    assert create.call_count == 2
    assert create.call_args.kwargs["model"] == model
    assert "tools" not in create.call_args.kwargs
    assert [e["content"] for e in events if e["type"] == "token"] == ["123"]
    assert sum(e["type"] == "stream_end" for e in events) == 1
    assert any(e["type"] == "reasoning" for e in events) == (review != "OK")


@pytest.mark.parametrize("answer", ["Z confirmé auprès du quai", "Le quai a confirmé **Z**", "Z a été confirmée au quai"])
def test_claim_without_evidence(answer):
    fixed = check(files, answer)[1]
    assert "Confirmer Z auprès du quai" in fixed and answer not in fixed


def test_direct_edit():
    messages = [{"role":"user","content":"Calcule"}]
    def review(_):
        return ('{"avant":"neuf","après":"dix"}', None)
    assert verify(messages, "", "Cela donne neuf.", review)[1] == "Cela donne dix."
    assert not verify(messages, "", "neuf et neuf", review)[1]
    assert not verify(messages, "JSON", "neuf", review)[1]


@pytest.mark.parametrize("model", ["venus35", "venus125"])
def test_corrected_text_only(model):
    from types import SimpleNamespace as NS
    from unittest.mock import Mock

    from agent.venus_verify import word_count
    from api.streaming import make_stream_api

    events, tokens = [], []
    client = Mock()
    text = "Z confirmé auprès du quai.\n\n" + "long " * 390
    client.chat.completions.create.return_value = [
        NS(choices=[NS(delta=NS(content=text, tool_calls=None))], usage=None)]
    stream = make_stream_api(NS(llm=NS(client=client, model=model, total_tokens=0)), events.append, None)
    messages = [{"role":"user","content":"Audit LIV. 350 mots max."}] + [
        {"role":"tool","name":"read_file","content":s} for s in files]
    answer, calls = stream(messages, token_callback=tokens.append)
    assert calls is None and 0 < word_count(answer) <= 350
    assert "Confirmer Z" in answer and "48 hors Locker" in answer
    assert "Z confirmé" not in answer
    assert tokens == [answer] == [e["content"] for e in events if e["type"] == "token"]
    assert client.chat.completions.create.call_count == 1


def test_reference_and_action_in_heading():
    rows = [*files, "Référence à reporter : ORANGE-41. Fin."]
    out = check(rows, "4. **Z** — confirmer 22 auprès du quai.")[1]
    assert out.count("ORANGE-41") == 1 and out.lower().count("confirmer") == 1
    assert check([*rows, "Référence à reporter : BLEU-02."])[0] == "incomplet"


@pytest.mark.parametrize("model", ["venus35", "venus125"])
def test_local_review_headers(monkeypatch, model):
    from types import SimpleNamespace as NS
    from unittest.mock import Mock

    from agent import experts
    from api.streaming import make_stream_api
    monkeypatch.setattr(experts, "enabled", lambda: True)
    client = Mock()
    create = client.chat.completions.create
    create.side_effect = [[NS(choices=[NS(delta=NS(content=t, tool_calls=None))], usage=None)]
                          for t in ("Bonjour", "OK")]
    stream = make_stream_api(NS(llm=NS(client=client, model=model, total_tokens=0)), lambda _: None, None)
    stream([{"role": "user", "content": "Bonjour"}])
    assert [c.kwargs["extra_headers"]["X-Klody-Review"] for c in create.call_args_list] == [model, "complete"]
