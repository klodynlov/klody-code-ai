from types import SimpleNamespace
from unittest.mock import Mock

import config
import httpx
import pytest
from agent import erreurs_llm, experts, orchestrator
from api.server import review_answer
from api.streaming import StopGeneration


@pytest.fixture(autouse=True)
def active(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_EXPERTS", True)
    monkeypatch.setattr(config, "BACKEND", "mlx")
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:8090/v1")
    monkeypatch.setattr(config, "LLM_MODEL", "brain")
    monkeypatch.setattr(orchestrator, "LLM_MODEL", "brain")
    monkeypatch.setattr(orchestrator, "CODE_MODEL", "coder")


def test_catalogue():
    data = [{"id": "brain"}, {"id": "nano", "alias_of": "Nemo"}, {"id": "Nemo"}]
    assert experts.menu(data) == [experts.LABELS["nano"], "brain"]
    data.append({"id": "qwen4"})
    assert experts.COLLAB in experts.menu(data)
    assert experts.selection(experts.COLLAB) == "qwen4"
    assert experts.selection(experts.LABELS["nano"]) == "nano"
    assert experts.selection("brain") == "brain"


def test_inactif_ou_distant(monkeypatch):
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://example.org/v1")
    assert experts.automatic(True, "hard") is None
    assert experts.menu([{"id": "nano"}]) == ["nano"]
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://localhost:8090/v1")
    monkeypatch.setattr(config, "LOCAL_EXPERTS", False)
    assert experts.automatic(False, "easy") is None


@pytest.mark.parametrize("task,difficulty,key", [
    ("feature", "hard", "muse"), ("explain", "hard", "nano"), ("explain", "easy", "qwen4"),
])
def test_auto_et_epinglage(monkeypatch, task, difficulty, key):
    response = Mock()
    response.json.return_value = {"data": [{"owned_by": "klody-core", "id": key}]}
    get = Mock(return_value=response)
    monkeypatch.setattr(httpx, "get", get)
    o = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
    o.llm = Mock(model="brain")
    o.last_routing = SimpleNamespace(difficulty=difficulty)
    o._pinned_model = None
    o._route_model(task)
    assert o.llm.switch_to.call_args.args[0] == key
    assert o.llm.auto_expert
    o.llm.model = key
    o._pinned_model = key
    o.llm.switch_to.reset_mock()
    o._route_model("edit")
    assert not o.llm.auto_expert
    o.llm.switch_to.assert_not_called()
    o._pinned_model = None
    o._route_model("feature", force_generalist=True)
    assert o.llm.switch_to.call_args.args[0] == "brain"
    get.assert_called_once()


def test_indisponible(monkeypatch):
    monkeypatch.setattr(httpx, "get", Mock(side_effect=httpx.ConnectError("offline")))
    assert experts.automatic(False, "hard") is None


def test_repli_uniquement_auto(monkeypatch):
    monkeypatch.setattr(config, "LLM_503_REPLI", True)
    monkeypatch.setattr(erreurs_llm, "_est_503_ram", lambda e: True)
    llm = SimpleNamespace(model="nano", auto_expert=True)
    assert erreurs_llm.modele_repli_503(Exception(), llm) == "brain"
    llm.auto_expert = False
    assert erreurs_llm.modele_repli_503(Exception(), llm) is None


@pytest.mark.parametrize("model,effort", [("qwen4", "low"), ("nano", "high"), ("muse", "medium")])
def test_templates(model, effort):
    extra = {"chat_template_kwargs": {"thinking_budget": 8192}}
    experts.adapt(model, True, extra)
    assert extra == {"chat_template_kwargs": {"reasoning_effort": effort}}
    experts.adapt(model, False, extra)
    assert extra["chat_template_kwargs"]["reasoning_effort"] == "low"


def test_relecture_sans_outils():
    orch = Mock()
    orch.memory.messages = [{"role": "assistant", "content": "réponse"}]
    orch.llm.stream_chat.return_value = ("avis", None)
    review_answer(orch, "question")
    assert orch.llm.stream_chat.call_args.kwargs["tools"] is None
    assert [c.args[0] for c in orch.llm.switch_to.call_args_list] == ["nano", "qwen4"]
    assert orch.memory.messages[0]["content"].endswith("avis")
    orch.memory.save.assert_called_once()
    assert orch._emit.call_args.args[0]["type"] == "assistant"


def test_relecture_interruption_et_repli():
    orch = Mock()
    orch.memory.messages = [{"role": "assistant", "content": "réponse"}]
    orch.llm.stream_chat.side_effect = StopGeneration
    with pytest.raises(StopGeneration):
        review_answer(orch, "question")
    orch.llm.stream_chat.side_effect = ValueError()
    review_answer(orch, "question")
    assert orch.memory.messages[0]["content"] == "réponse"
    orch.memory.save.assert_not_called()
