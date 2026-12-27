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


@pytest.mark.parametrize("task", ["explain", "feature"])
def test_collaboration_auto_par_tour(monkeypatch, task):
    response = Mock()
    response.json.return_value = {"data": [
        {"owned_by": "klody-core", "id": key} for key in ("qwen4", "nano", "muse")
    ]}
    monkeypatch.setattr(httpx, "get", Mock(return_value=response))
    o = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
    o.llm = Mock(model="brain")
    o.last_routing = SimpleNamespace(difficulty="hard")
    o._pinned_model = None
    o.allow_review = True
    o._route_model(task)
    assert o.auto_collaboration and not o._code_model_active
    assert o.llm.switch_to.call_args.args[0] == "qwen4"
    o._route_model(task, force_generalist=True)
    assert not o.auto_collaboration
    o._route_model(task)
    assert o.auto_collaboration
    o.last_routing.difficulty = "medium"
    o._route_model(task)
    assert not o.auto_collaboration
    assert o.llm.switch_to.call_args.args[0] == ("muse" if task == "feature" else "qwen4")
    o.last_routing.difficulty = "hard"
    o._pinned_model = "qwen4"
    o._route_model(task)
    assert not o.auto_collaboration


def test_collaboration_exige_deux_alias_locaux(monkeypatch):
    response = Mock()
    response.json.return_value = {"data": [
        {"owned_by": "other", "id": "qwen4"}, {"owned_by": "klody-core", "id": "nano"},
    ]}
    monkeypatch.setattr(httpx, "get", Mock(return_value=response))
    assert experts.automatic(False, "hard", allow_review=True) == "nano"
    response.json.return_value["data"][0]["owned_by"] = "klody-core"
    assert experts.automatic(False, "hard") == "nano"
    assert experts.automatic(False, "hard", allow_review=True) == experts.COLLAB


def test_relecture_auto_sans_substitution():
    orch = Mock()
    orch.memory.messages = [{"role": "assistant", "content": "première réponse"}]
    orch.llm.auto_expert = True
    orch.llm.stream_chat.side_effect = ValueError()
    flags = []
    orch.llm.switch_to.side_effect = lambda *_: flags.append(orch.llm.auto_expert)
    review_answer(orch, "question")
    assert flags == [False, True]
    assert orch.memory.messages[-1]["content"] == "première réponse"
    assert "indisponible" in orch._emit.call_args.args[0]["content"]


def test_sonde_lecture_seule_du_budget(monkeypatch):
    gateway = Mock()
    workers = {
        "brain": {"running": True, "inflight": 1, "canary": False, "est_ram_gb": 52},
        "nano": {"running": False, "est_ram_gb": 72},
        "qwen4": {"running": True, "inflight": 0, "canary": False, "est_ram_gb": 41},
    }
    gateway.json.return_value = {"workers": workers, "budget_gb": 95}
    get = Mock(return_value=gateway)
    monkeypatch.setattr(httpx, "get", get)
    assert experts.review_blocked() is True
    get.assert_called_once_with("http://127.0.0.1:8090/healthz", timeout=0.25, trust_env=False)
    workers["brain"]["inflight"] = 0
    assert experts.review_blocked() is False
    workers["nano"]["running"] = True
    assert experts.review_blocked() is False
    gateway.json.return_value = {}
    assert experts.review_blocked() is None
    get.side_effect = httpx.ConnectError("offline")
    assert experts.review_blocked() is None
    get.reset_mock()
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://example.org/v1")
    assert experts.review_blocked() is None
    get.assert_not_called()


@pytest.mark.parametrize("states,duration", [
    ([True, True, False], 1.0), ([None], 5.0), ([False], 5.0),
    ([True, None], 5.0), ([True] * 10, 5.0),
])
def test_pause_relecture_bornee(monkeypatch, states, duration):
    from api import streaming
    now = [0.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda t: now.__setitem__(0, now[0] + t))
    monkeypatch.setattr(streaming, "time", clock)
    probe = Mock(side_effect=states)
    monkeypatch.setattr(experts, "review_blocked", probe)
    streaming._wait_review_retry(5, None)
    assert now[0] == duration
    assert probe.call_count == len(states)


def test_stop_pendant_pause_relecture(monkeypatch):
    from api import streaming
    flag = [False]
    monkeypatch.setattr(experts, "review_blocked", lambda: True)
    monkeypatch.setattr(streaming, "time", SimpleNamespace(
        monotonic=lambda: 0.0, sleep=lambda _: flag.__setitem__(0, True),
    ))
    with pytest.raises(StopGeneration):
        streaming._wait_review_retry(5, flag)


@pytest.mark.parametrize("silent,model,error,fast", [
    (True, "nano", "RAM insuffisante", True),
    (False, "nano", "RAM insuffisante", False),
    (True, "muse", "RAM insuffisante", False),
    (True, "nano", "maintenance", False),
])
def test_reprise_anticipee_uniquement_pour_la_relecture(monkeypatch, silent, model, error, fast):
    from api import streaming
    from openai import InternalServerError

    monkeypatch.setattr(config, "LLM_503_ESSAIS", 1)
    monkeypatch.setattr(config, "LLM_503_ATTENTE_S", 5)
    pause = Mock()
    monkeypatch.setattr(streaming, "_wait_review_retry", pause)
    clock = Mock()
    clock.perf_counter.return_value = 0.0
    monkeypatch.setattr(streaming, "time", clock)
    request = httpx.Request("POST", config.LLM_BASE_URL + "/chat/completions")
    refusal = InternalServerError(error, response=httpx.Response(503, request=request),
                                  body={"error": error})
    orch = Mock()
    orch.llm.model = model
    orch.llm.total_tokens = 0
    orch.llm._repli_503_a = None
    create = orch.llm.client.chat.completions.create
    create.side_effect = [refusal, iter([])]
    streaming.make_stream_api(orch, lambda _: None, None)([], silent=silent)
    assert [c.kwargs["model"] for c in create.call_args_list] == [model, model]
    if fast:
        pause.assert_called_once_with(5, None)
        clock.sleep.assert_not_called()
    else:
        pause.assert_not_called()
        clock.sleep.assert_called_once_with(5)


@pytest.mark.parametrize("intro", [
    "Sans outil,", "Sans utiliser d’outils,", "Sans appeler d'outil,",
    "Sans modifier les fichiers ni appeler d’outil,",
])
def test_etude_de_cas_multicritere(intro):
    from agent.router import standalone_analysis

    decision = standalone_analysis(
        intro + " évalue ce scénario hypothétique. Compare coûts, risques, contraintes et plan en 5 phrases."
    )
    assert decision is not None
    assert (decision.difficulty, decision.task_type) == ("hard", "explain")
    assert decision.use_planner and decision.use_best_of_n


@pytest.mark.parametrize("text", [
    "Évalue mon projet, ses dépendances, son architecture et ses risques.",
    "Sans outil, quelle est la capitale de la Suisse ?",
    "Sans outil, compare les risques, le budget et la validation de notre projet actuel.",
    "Sans outil externe, analyse ce cas fictif avec les outils locaux, le coût et les risques.",
    "Sans outil, compare les risques dans le scénario fictif.",
    "Sans outil, écris un script de test de charge, de validation et de capacité. Cas fictif.",
    "Exemple cité : sans outil, analyse ce cas fictif, risques, stratégie et budget.",
])
def test_routeur_conserve_en_cas_de_doute(text):
    from agent.router import standalone_analysis

    assert standalone_analysis(text) is None


def test_prechauffage_local_seulement_au_repos(monkeypatch):
    state = {"resident_gb": 0, "workers": {
        key: {"running": False, "inflight": 0} for key in ("qwen4", "nano", "brain")
    }}
    get = Mock()
    get.return_value.json.return_value = state
    post = Mock()
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    for field in ("running", "inflight"):
        state["workers"]["brain"][field] = 1
        experts.warm_collaboration()
        state["workers"]["brain"][field] = 0
    state["resident_gb"] = 52
    experts.warm_collaboration()
    state["resident_gb"] = 0
    get.side_effect = httpx.ReadTimeout("timeout")
    experts.warm_collaboration()
    get.side_effect = None
    post.assert_not_called()
    experts.warm_collaboration()
    post.assert_called_once()
    assert post.call_args.args == ("http://127.0.0.1:8090/admin/prepare-collaboration",)
    params = post.call_args.kwargs
    assert "json" not in params and "data" not in params
    assert params["headers"]["X-Klody-Source"] == "system"
    assert not params["trust_env"]
    get.reset_mock()
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://example.org/v1")
    experts.warm_collaboration()
    get.assert_not_called()


def test_cas_non_bref_ou_code_relecture_approfondie():
    from agent.router import short_answer_limit, standalone_analysis

    q = "Sans outil, analyse ce cas fictif avec un budget, des risques et un plan de validation."
    decision = standalone_analysis(q)
    assert decision and "approfondie" in decision.reasoning
    assert short_answer_limit(q) is None
    assert short_answer_limit(q + " En bref.") == 5
    assert standalone_analysis(q + " Avec code Python, en 4 phrases.") is None
    assert standalone_analysis(q + " Sans outil. " + "x" * 1700) is None
    assert standalone_analysis(q.replace("Sans outil", "Sans outil externe")) is None

    orch = Mock()
    orch.memory.messages = [{"role": "assistant", "content": "x" * 1201}]
    orch.brief_case = True
    orch.llm.stream_chat.return_value = ("avis", None)
    review_answer(orch, q)
    assert orch.llm.stream_chat.call_args.kwargs["enable_thinking"] is True


def test_cache_routage_limites_et_isolation(monkeypatch):
    from agent import router

    clock = Mock(return_value=100)
    monkeypatch.setattr(router, "time", SimpleNamespace(monotonic=clock))
    cache = router.RouteCache()
    obj = router.Router.__new__(router.Router)
    obj.model = "brain"
    obj.cache = cache
    obj._derniere_erreur = ""
    answer = '{"difficulty":"hard","task_type":"explain","reasoning":"privé"}'
    obj._call_llm = Mock(side_effect=[None, answer, answer, answer])
    assert obj.classify("privé").reasoning.startswith("[fallback")
    assert not cache.entries
    first = obj.classify("privé")
    assert first.difficulty == "hard"
    first.difficulty = "easy"
    again = obj.classify("privé")
    assert again.difficulty == "hard" and not again.raw_response
    assert "privé" not in repr(cache.entries) + again.reasoning
    assert obj._call_llm.call_count == 2
    assert not router.RouteCache().get("brain", "privé")
    assert not cache.get("brain", "privé ")
    obj.model = "coder"
    obj.classify("privé")
    clock.return_value = 400
    obj.classify("privé")
    assert obj._call_llm.call_count == 4
    for i in range(10):
        cache.put("brain", str(i), again)
    assert len(cache.entries) == 8 and cache.get("brain", "0") is None


def _brief_review(monkeypatch, length=600):
    monkeypatch.setattr(config, "THINKING_BUDGET_FORWARD", True)
    orch = Mock()
    orch.memory.messages = [{"role": "assistant", "content": "x" * length}]
    orch.brief_case = True
    orch.llm.stream_chat.return_value = ("avis complet", None)
    return orch


@pytest.mark.parametrize("reason", ["disabled", "long", "remote", "ordinary", "dense"])
def test_pas_de_budget_nano_hors_profil(monkeypatch, reason):
    orch = _brief_review(monkeypatch, length={"long": 1201, "dense": 601}.get(reason, 600))
    if reason == "disabled":
        monkeypatch.setattr(config, "THINKING_BUDGET_FORWARD", False)
    if reason == "remote":
        monkeypatch.setattr(config, "LLM_BASE_URL", "https://example.org/v1")
    if reason == "ordinary":
        orch.brief_case = False
    review_answer(orch, "question")
    args = orch.llm.stream_chat.call_args.kwargs
    assert "thinking_budget" not in args and "temperature" not in args
    assert args["enable_thinking"] == (reason in {"long", "ordinary"})


@pytest.mark.parametrize("issue", [400, 422, "empty", "tool"])
def test_relecture_repli_unique_sans_budget(monkeypatch, issue):
    orch = _brief_review(monkeypatch)
    rejected = RuntimeError("thinking_budget")
    rejected.status_code = issue
    first = {"empty": (" ", None), "tool": ("erroné", [{"id": "test"}])}.get(issue, rejected)
    orch.llm.stream_chat.side_effect = [first, ("avis complet", None)]
    review_answer(orch, "question")
    attempt, retry = orch.llm.stream_chat.call_args_list
    assert attempt.kwargs["thinking_budget"] == 896 and attempt.kwargs["temperature"] == 0
    assert attempt.args == retry.args
    assert retry.kwargs == {"tools": None, "silent": True, "enable_thinking": False}
    content = orch.memory.messages[-1]["content"]
    assert content.endswith("avis complet") and "erroné" not in content
    orch.memory.save.assert_called_once()


def test_arret_et_erreur_transport_sans_double_generation(monkeypatch):
    orch = _brief_review(monkeypatch)
    orch.llm.stream_chat.side_effect = StopGeneration
    with pytest.raises(StopGeneration):
        review_answer(orch, "question")
    orch.llm.stream_chat.assert_called_once()
    orch.llm.stream_chat.reset_mock()
    orch.llm.stream_chat.side_effect = httpx.ReadTimeout("timeout")
    review_answer(orch, "question")
    orch.llm.stream_chat.assert_called_once()
    assert orch.memory.messages[-1]["content"] == "x" * 600
    orch.memory.save.assert_not_called()


@pytest.mark.parametrize("mode,model,tools,silent,expected", [
    ("auto", "qwen4", None, False, True),
    ("manual", "qwen4", [], False, True),
    ("solo", "qwen4", None, False, False),
    ("auto", "qwen4", [{"type": "function"}], False, False),
    ("auto", "qwen4", None, True, False),
    ("auto", "nano", None, False, False),
    ("auto", "muse", None, False, False),
    ("remote", "qwen4", None, False, False),
])
def test_signal_transition_nano(monkeypatch, mode, model, tools, silent, expected):
    from api.streaming import make_stream_api

    if mode == "remote":
        monkeypatch.setattr(config, "LLM_BASE_URL", "https://example.org/v1")
    orch = Mock()
    orch.auto_collaboration = mode in ("remote", "auto")
    orch.manual_collaboration = mode == "manual"
    orch.llm.model = model
    orch.llm.total_tokens = 0
    create = orch.llm.client.chat.completions.create
    create.return_value = iter([])
    make_stream_api(orch, lambda _: None, None)([], tools=tools, silent=silent)
    params = create.call_args.kwargs
    assert params.get("extra_headers") == ({"X-Klody-Review": "nano"} if expected else None)
    assert params["max_tokens"] == 8192


def test_venus_quotidien_et_125_uniquement_sur_demande(monkeypatch):
    data = [{"id": k, "owned_by": "klody-core"} for k in ("venus35", "venus125", "qwen4", "nano", "muse")]
    response = Mock()
    response.json.return_value = {"data": data}
    monkeypatch.setattr(httpx, "get", Mock(return_value=response))
    assert experts.automatic(False, "easy") == "venus35"
    assert experts.automatic(False, "medium") == "venus35"
    assert experts.automatic(True, "easy") == "muse"
    assert experts.automatic(False, "hard") == "nano"
    assert experts.automatic(False, "hard", allow_review=True) == experts.COLLAB
    for key in ("venus35", "venus125"):
        label = experts.LABELS[key]
        assert label in experts.menu(data)
        assert experts.selection(label) == key
        extra = {"chat_template_kwargs": {"enable_thinking": True}}
        experts.adapt(key, True, extra)
        assert extra == {"enable_thinking": True}
    data[:] = [data[1]]
    assert experts.automatic(False, "easy") is None
    assert experts.automatic(False, "hard") is None
