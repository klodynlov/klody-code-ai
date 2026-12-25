import json

import httpx
from bench import collaboration as bench


def test_corpus_et_format():
    assert len(bench.CASES) == len({k for k, _, _ in bench.CASES}) == 50
    assert bench.numeric('```json\n[1, 2]\n```') == [1, 2]
    for value in ("[true]", "[1.0]", "test [1]", "[1] [2]", ""):
        assert bench.numeric(value) is None
    assert bench.parse('```json\n[1]\n```') is None


def test_banc_sans_corrige_et_reprise(tmp_path, monkeypatch):
    path = tmp_path / "test.jsonl"
    monkeypatch.setattr(bench, "CASES", [("a", "Une question", [987654]), ("b", "Encore", [8])])
    calls = []
    replies = iter(["[1]", "[8]", "[987654]", "[9]"])

    def handler(request):
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"workers": {}})
        body = json.loads(request.content)
        assert "987654" not in str(body)
        if body["model"] == "nano":
            assert "brouillon" in body["messages"][1]["content"]
        calls.append(body["model"])
        return httpx.Response(200, json={"choices": [
            {"message": {"content": next(replies)}, "finish_reason": "stop"}]})

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test") as client:
        bench.run(client, path)
        bench.run(client, path)
    assert calls == ["qwen4", "qwen4", "nano", "nano"]
    assert bench.summary(path)["corrected"] == ["a"]
    assert bench.summary(path)["regressions"] == ["b"]
