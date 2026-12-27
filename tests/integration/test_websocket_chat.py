"""Round-trip chat WebSocket complet — couvre api/server.py (chemin chat).

Comble la lacune notée dans .coveragerc : le endpoint /api/ws + son
`_build_streaming_orchestrator` n'étaient pas testés car ils exigent un client
OpenAI bas niveau. On injecte ici un faux client qui émet exactement la forme
de chunks consommée par `stream_api` (delta.content / delta.tool_calls / usage),
et on pilote un vrai échange via le TestClient FastAPI.

Deux scénarios :
- réponse texte simple → events thinking / token / stream_end / message_stats / done ;
- round-trip avec tool_call (list_skills, lecture seule) → tool_call / tool_result.
"""
from __future__ import annotations

import json
from typing import ClassVar

import pytest

# URL ABSOLUE : le client WS de Starlette force sinon `Host: testserver`, que le
# garde d'hôte (api/garde_origine.py, anti-DNS-rebinding) refuse à juste titre.
WS_URL = "ws://127.0.0.1:8000/api/ws"


# --------------------------------------------------------------------------- #
# Faux client OpenAI : reproduit la forme des chunks de streaming attendue.     #
# --------------------------------------------------------------------------- #

class _Fn:
    def __init__(self, name: str = "", arguments: str = "") -> None:
        self.name = name
        self.arguments = arguments


class _ToolCallChunk:
    def __init__(self, index: int, id: str, name: str, arguments: str) -> None:
        self.index = index
        self.id = id
        self.function = _Fn(name, arguments)


class _Delta:
    def __init__(self, content=None, tool_calls=None, reasoning=None) -> None:
        self.content = content
        self.tool_calls = tool_calls
        self.reasoning = reasoning  # CoT (mode thinking) — capté par _delta_reasoning


class _Choice:
    def __init__(self, delta: _Delta) -> None:
        self.delta = delta


class _Usage:
    completion_tokens = 7
    prompt_tokens = 11
    total_tokens = 18


class _Message:
    def __init__(self, content: str) -> None:
        self.content = content


class _CompletionChoice:
    def __init__(self, content: str) -> None:
        self.message = _Message(content)


class _Completion:
    """Réponse non-streaming minimale (extracteur mémoire en tâche de fond)."""

    def __init__(self, content: str = "") -> None:
        self.choices = [_CompletionChoice(content)]


class _Chunk:
    def __init__(self, content=None, tool_calls=None, usage=None, reasoning=None) -> None:
        if content is None and tool_calls is None and reasoning is None:
            self.choices = []
        else:
            self.choices = [_Choice(_Delta(content, tool_calls, reasoning))]
        self.usage = usage


def _text_turn(text: str) -> list[_Chunk]:
    # Tokenise grossièrement + chunk final porteur de l'usage (include_usage).
    chunks = [_Chunk(content=tok) for tok in text.split(" ")]
    chunks.append(_Chunk(usage=_Usage()))
    return chunks


def _thinking_turn(cot: str, text: str) -> list[_Chunk]:
    """Tour façon brain Qwen3 : CoT (delta.reasoning) AVANT la réponse (content)."""
    chunks = [_Chunk(reasoning=part + " ") for part in cot.split(" ")]
    chunks += [_Chunk(content=tok + " ") for tok in text.split(" ")]
    chunks.append(_Chunk(usage=_Usage()))
    return chunks


def _tool_turn(call_id: str, name: str, arguments: str = "{}") -> list[_Chunk]:
    tc = _ToolCallChunk(index=0, id=call_id, name=name, arguments=arguments)
    return [_Chunk(tool_calls=[tc]), _Chunk(usage=_Usage())]


class _Completions:
    def __init__(self, turns: list[list[_Chunk]]) -> None:
        self._turns = turns
        self._i = 0

    def create(self, **params):
        if not params.get("stream"):
            # Appel non-streaming (routeur désactivé ici, mais l'extracteur
            # mémoire de fond peut appeler) → complétion benigne, non bloquante.
            return _Completion("")
        # Capture les messages envoyés au modèle → permet de vérifier qu'une
        # réponse ask_user a bien été réinjectée dans le contexte (tool result).
        FakeOpenAI.captured.append(params.get("messages") or [])
        FakeOpenAI.modeles.append(params.get("model"))
        turn = self._turns[min(self._i, len(self._turns) - 1)]
        self._i += 1
        # Un tour peut être une EXCEPTION du SDK (503 du gateway…) : on la lève
        # comme le vrai client, pour tester le chemin d'erreur jusqu'à l'UI.
        if isinstance(turn, BaseException):
            raise turn
        return iter(turn)


class _Chat:
    def __init__(self, turns: list[list[_Chunk]]) -> None:
        self.completions = _Completions(turns)


class FakeOpenAI:
    """Remplace agent.llm.OpenAI : ignore base_url/api_key, joue un script."""

    _turns: ClassVar[list] = []
    captured: ClassVar[list] = []  # messages passés au modèle à chaque tour streamé
    modeles: ClassVar[list] = []   # alias demandé à chaque tour streamé (repli 503)

    def __init__(self, *args, **kwargs) -> None:
        FakeOpenAI.captured = []
        FakeOpenAI.modeles = []
        self.chat = _Chat(list(FakeOpenAI._turns))


def _tool_messages(captured: list) -> list[str]:
    """Contenus des messages role=tool vus dans le dernier tour capturé."""
    if not captured:
        return []
    return [m.get("content", "") for m in captured[-1] if m.get("role") == "tool"]


# --------------------------------------------------------------------------- #
# Fixture : TestClient avec LLM faux + routeur/best-of-N désactivés.            #
# --------------------------------------------------------------------------- #

@pytest.fixture
def chat_client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("services.ensure_librarybrain", lambda *_a, **_kw: True)
    monkeypatch.setattr(
        "services.get_librarybrain_status",
        lambda: {"running": False, "books": 0, "url": ""},
    )
    # Déterminisme : pas de routeur LLM, pas de best-of-N (un seul appel chat).
    monkeypatch.setattr("agent.orchestrator.ROUTER_ENABLED", False)
    monkeypatch.setattr("agent.orchestrator.BEST_OF_N_ENABLED", False)
    # Repli brain → coder coupé par défaut : sinon le verdict des tests 503
    # dépendrait du `.env` de la machine. TestRepliCoder le réactive.
    monkeypatch.setattr("config.LLM_503_REPLI", False)
    # Ces scénarios testent le routage Auto, indépendamment du profil local.
    monkeypatch.setattr("config.CHAT_VENUS35_DEFAULT", False)
    # Le client OpenAI bas niveau devient notre faux scripté.
    monkeypatch.setattr("agent.llm.OpenAI", FakeOpenAI)

    from api.server import app
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        yield c


def _drain_until(ws, wanted: str, max_msgs: int = 80) -> list[dict]:
    """Collecte les events jusqu'à `wanted` (inclus). Lève si absent."""
    events = []
    for _ in range(max_msgs):
        msg = ws.receive_json()
        events.append(msg)
        if msg["type"] == wanted:
            return events
        if msg["type"] == "error":
            # Le relais serveur s'arrête au premier `error` : plus rien ne
            # viendra. Sans ce garde, attendre `done` après une erreur BLOQUE
            # le test pour toujours au lieu de le faire rougir (vécu le
            # 2026-09-20 en écrivant TestErreurBackendLisible).
            raise AssertionError(
                f"event 'error' reçu en attendant '{wanted}' : {msg.get('content', '')[:200]!r}"
            )
    raise AssertionError(f"event '{wanted}' jamais reçu (vu: {[e['type'] for e in events]})")


def _connect_ready(ws) -> None:
    for _ in range(10):
        if ws.receive_json()["type"] == "session_init":
            return
    raise AssertionError("pas de session_init")


class TestChatRoundTrip:
    def test_reponse_texte_emet_token_et_done(self, chat_client):
        FakeOpenAI._turns = [_text_turn("Bonjour je suis Klody")]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "dis bonjour"})
            events = _drain_until(ws, "done")
            types = [e["type"] for e in events]
            assert "thinking" in types
            assert "token" in types
            assert "message_stats" in types
            assert types[-1] == "done"
            # Tokens RÉELS propagés depuis le chunk usage (include_usage).
            stats = next(e for e in events if e["type"] == "message_stats")
            assert stats["tokens"] == 7
            assert stats["total_tokens"] == 18
            # Le texte streamé reconstitue la réponse.
            streamed = "".join(e["content"] for e in events if e["type"] == "token")
            assert "Klody" in streamed

    def test_tool_call_round_trip(self, chat_client):
        # Tour 1 : le LLM appelle list_skills (lecture seule, sans effet de bord) ;
        # tour 2 : il conclut en texte → la boucle s'arrête.
        FakeOpenAI._turns = [
            _tool_turn("call_1", "list_skills", "{}"),
            _text_turn("Voici tes skills disponibles"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "liste mes skills"})
            events = _drain_until(ws, "done")
            types = [e["type"] for e in events]
            # Le tool a bien été exécuté et son résultat renvoyé à l'UI.
            assert "tool_call" in types
            assert "tool_result" in types
            tc = next(e for e in events if e["type"] == "tool_call")
            assert tc.get("name") == "list_skills"
            assert types[-1] == "done"


class TestSessionHorsDeLHistoriqueReel:
    """Ce fichier a laissé des centaines de sessions dans ~/.klody/data (constaté
    le 2026-09-27 : « dis bonjour », « conçois mon algo pas à pas »…) parce que
    rien n'y détournait `config.MEMORY_DIR`. La fixture autouse de
    tests/conftest.py le fait désormais pour toute la suite ; ce test vérifie
    l'EFFET sur le chemin même qui fuyait : la session du chat existe, et elle
    est dans le dossier du test."""

    def test_la_session_du_chat_atterrit_dans_le_dossier_du_test(self, chat_client):
        import json

        import config

        from tests import garde_etat

        FakeOpenAI._turns = [_text_turn("Bonjour je suis Klody")]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "dis bonjour"})
            _drain_until(ws, "done")

        assert not garde_etat.est_protege(config.MEMORY_DIR)
        premiers = [
            next(m["content"] for m in json.loads(f.read_text(encoding="utf-8"))["messages"]
                 if m["role"] == "user")
            for f in config.MEMORY_DIR.glob("memory_*.json")
        ]
        assert "dis bonjour" in premiers


class TestThinkingStream:
    """Mode raisonnement (Levier 2) sur le chemin WebSocket : quand
    `_should_think()` est vrai, `stream_api` doit DIFFUSER le CoT (delta.reasoning)
    à l'UI via des events `reasoning`, AVANT les tokens — sinon l'utilisateur fixe
    un placeholder figé ~33 s (A/B 08/06). Le CoT ne doit jamais polluer le content."""

    def test_reasoning_diffuse_avant_les_tokens(self, chat_client, monkeypatch):
        # Force le thinking pour CE tour (indépendant du routeur, désactivé ici).
        monkeypatch.setattr(
            "agent.orchestrator.Orchestrator._should_think", lambda self: True
        )
        FakeOpenAI._turns = [
            _thinking_turn("je pose le raisonnement", "Voici la reponse finale")
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "explique en raisonnant"})
            events = _drain_until(ws, "done")
            types = [e["type"] for e in events]
            assert "reasoning" in types, f"CoT non diffusé (vu: {types})"
            # Le CoT est reconstitué côté UI…
            cot = "".join(e["content"] for e in events if e["type"] == "reasoning")
            assert "raisonnement" in cot
            # …mais NE fuite PAS dans le content (token) — canaux séparés.
            streamed = "".join(e["content"] for e in events if e["type"] == "token")
            assert "raisonnement" not in streamed
            assert "reponse" in streamed
            # Ordre : le 1er `reasoning` précède le 1er `token` (attente rendue visible).
            first_reasoning = next(i for i, e in enumerate(events) if e["type"] == "reasoning")
            first_token = next(i for i, e in enumerate(events) if e["type"] == "token")
            assert first_reasoning < first_token


class TestInteractiveQuestionRoundTrip:
    """ask_user : le tour se met en pause (question_request), l'UI renvoie le
    choix (question_response), l'agent reprend avec la réponse en tool_result.
    C'est la mécanique « questions une-à-une » des skills QCM."""

    def test_question_reponse_round_trip(self, chat_client):
        import json

        # Tour 1 : le LLM pose UNE question via ask_user ; tour 2 : il conclut.
        FakeOpenAI._turns = [
            _tool_turn(
                "call_q",
                "ask_user",
                json.dumps({
                    "question": "Quel type de jeu ?",
                    "options": ["Plateforme", "Tir"],
                }),
            ),
            _text_turn("Parfait, on part sur un platformer"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "aide-moi à concevoir mon jeu"})

            # L'agent bloque sur la question : on draine jusqu'à question_request.
            events = _drain_until(ws, "question_request")
            q = events[-1]
            assert q["question"] == "Quel type de jeu ?"
            assert q["options"] == ["Plateforme", "Tir"]
            assert q.get("allow_free_text") is True

            # ask_user n'émet PAS de tool_call/tool_result UI (canal dédié).
            types = [e["type"] for e in events]
            assert "tool_call" not in types and "tool_result" not in types

            # L'UI répond → débloque le thread orchestrator.
            ws.send_json({"type": "question_response", "id": q["id"], "answer": "Plateforme"})

            tail = _drain_until(ws, "done")
            assert tail[-1]["type"] == "done"
            # La réponse revient au modèle via un tool result réinjecté en contexte.
            assert any("Plateforme" in c for c in _tool_messages(FakeOpenAI.captured))

    def test_questions_posees_une_a_une(self, chat_client):
        """Cœur du feature : 3 ask_user successifs sont posés UN À UN (la 2e
        question n'est émise qu'après la réponse à la 1re), puis synthèse. Vérifie
        que la boucle ReAct enchaîne Q1→réponse→Q2→réponse→Q3→réponse→conclusion."""
        import json

        FakeOpenAI._turns = [
            _tool_turn("q1", "ask_user", json.dumps({"question": "Nature ?", "options": ["Trier", "Chercher"]})),
            _tool_turn("q2", "ask_user", json.dumps({"question": "Entrées ?", "options": ["Liste", "Graphe"]})),
            _tool_turn("q3", "ask_user", json.dumps({"question": "Volume ?", "options": ["Petit", "Grand"]})),
            _text_turn("Fiche de besoin synthétisée"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "conçois mon algo pas à pas"})

            seen = []
            for expected, answer in [("Nature ?", "Trier"), ("Entrées ?", "Liste"), ("Volume ?", "Petit")]:
                ev = _drain_until(ws, "question_request")[-1]
                assert ev["question"] == expected, f"questions hors séquence : {ev['question']}"
                seen.append(ev["question"])
                ws.send_json({"type": "question_response", "id": ev["id"], "answer": answer})

            tail = _drain_until(ws, "done")
            assert len(seen) == 3  # les trois questions ont bien été posées séparément
            assert tail[-1]["type"] == "done"
            # Les 3 réponses ont été réinjectées au modèle (contexte du tour final).
            tools = _tool_messages(FakeOpenAI.captured)
            assert any("Trier" in c for c in tools)
            assert any("Liste" in c for c in tools)
            assert any("Petit" in c for c in tools)

    def test_texte_libre_pendant_question_debloque(self, chat_client):
        """Régression « Klody ne répond plus » : l'utilisateur tape du texte libre
        dans la boîte principale (message `chat`) au lieu de cliquer la carte QCM.
        Sans relai, ce message tombait dans « autres : ignorés » et le tour restait
        bloqué 30 min sur ev.wait(). Le texte doit débloquer la question en attente
        (allow_free_text par défaut) et revenir au modèle comme réponse."""
        import json

        FakeOpenAI._turns = [
            _tool_turn("q1", "ask_user", json.dumps({"question": "Nature ?", "options": ["Trier", "Chercher"]})),
            _text_turn("Compris, on trie"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "conçois mon algo"})
            ev = _drain_until(ws, "question_request")[-1]
            assert ev["question"] == "Nature ?"

            # L'utilisateur NE clique PAS : il tape du texte libre dans la boîte
            # principale. Sans le fix, le drain ci-dessous ne verrait jamais `done`.
            ws.send_json({"type": "chat", "content": "Trier les données"})

            tail = _drain_until(ws, "done")
            assert tail[-1]["type"] == "done"
            # Le texte libre est revenu au modèle comme réponse à la question.
            tools = _tool_messages(FakeOpenAI.captured)
            assert any("Trier les données" in c for c in tools)

    def test_double_reponse_ignoree(self, chat_client):
        """Idempotence : une 2e question_response pour le même id (double-clic /
        message tardif) ne corrompt pas la réponse déjà livrée."""
        import json

        FakeOpenAI._turns = [
            _tool_turn("q1", "ask_user", json.dumps({"question": "Choix ?", "options": ["A", "B"]})),
            _text_turn("ok"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "demande"})
            ev = _drain_until(ws, "question_request")[-1]
            # Première réponse (retenue) puis doublon (ignoré).
            ws.send_json({"type": "question_response", "id": ev["id"], "answer": "A"})
            ws.send_json({"type": "question_response", "id": ev["id"], "answer": "B"})
            tail = _drain_until(ws, "done")
            assert tail[-1]["type"] == "done"
            # Seule la 1re réponse ("A") est retenue ; le doublon "B" est ignoré.
            tools = _tool_messages(FakeOpenAI.captured)
            assert any("Réponse de l'utilisateur : A" in c for c in tools)
            assert not any("Réponse de l'utilisateur : B" in c for c in tools)


class TestApprovalInterrupt:
    """Approbation human-in-the-loop : un outil à effet de bord met le tour en
    pause (approval_request). Si l'utilisateur tape du texte libre dans la boîte
    principale au lieu de cliquer Valider/Refuser, ce `chat` doit refuser par
    défaut (garde-fou sécurité : un texte libre n'est JAMAIS un consentement) et
    débloquer le tour — sans le geler 30 min (jumeau du bug ask_user)."""

    def test_texte_libre_pendant_approbation_refuse_et_debloque(self, chat_client):
        import json

        # Tour 1 : le LLM demande write_file (effet de bord → approbation requise) ;
        # tour 2 : il conclut. write_file ne s'exécute PAS (refusé) → aucune
        # écriture disque réelle dans le test.
        FakeOpenAI._turns = [
            _tool_turn("call_w", "write_file", json.dumps({"path": "x.txt", "content": "y"})),
            _text_turn("Je n'ai pas pu écrire le fichier, dis-moi quoi faire"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "écris un fichier"})

            # Le tour bloque sur la demande d'approbation.
            ev = _drain_until(ws, "approval_request")[-1]
            assert ev["name"] == "write_file"

            # L'utilisateur NE clique PAS : il tape du texte libre. Sans le fix, le
            # drain ci-dessous ne verrait jamais `done` (gel 30 min).
            ws.send_json({"type": "chat", "content": "attends pourquoi ça marche pas"})

            tail = _drain_until(ws, "done")
            types = [e["type"] for e in tail]
            assert tail[-1]["type"] == "done"
            # Le front est prévenu de retirer la carte d'approbation.
            assert "approval_interrupted" in types
            # Refus par défaut propagé en tool_result ET réinjecté au modèle :
            # le texte libre n'a JAMAIS validé l'action (sécurité).
            assert any(
                e["type"] == "tool_result" and "refusée" in e.get("content", "")
                for e in tail
            )
            tools = _tool_messages(FakeOpenAI.captured)
            assert any("refusée" in c for c in tools)
            # Le texte libre n'a pas été détourné en « réponse » (pas de fuite ask_user).
            assert not any("attends pourquoi" in c for c in tools)


class TestCycleDeVieOrchestrateur:
    """Non-régression de la fuite mémoire (audit 2026-08-09) : l'API crée UN
    orchestrateur PAR message WebSocket ; ses clients OpenAI (pools httpx)
    doivent mourir avec le message. C'est le try/finally de run_agent qui
    appelle Orchestrator.close() — ce test verrouille le câblage serveur, les
    contrats de fermeture eux-mêmes vivent dans tests/test_cycle_de_vie_clients_llm.py."""

    def test_l_orchestrateur_du_message_est_ferme(self, chat_client, monkeypatch):
        from agent.orchestrator import Orchestrator

        fermes: list = []
        fermeture_reelle = Orchestrator.close

        def espion(self):
            fermes.append(self)
            fermeture_reelle(self)

        monkeypatch.setattr(Orchestrator, "close", espion)
        FakeOpenAI._turns = [_text_turn("Bonjour")]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "dis bonjour"})
            _drain_until(ws, "done")
        # L'event `done` n'est mis en queue qu'APRÈS le finally de run_agent :
        # l'avoir reçu prouve que la fermeture a eu lieu, sans course.
        assert len(fermes) == 1, "l'orchestrateur du message n'a pas été fermé"


# --------------------------------------------------------------------------- #
# Chemin d'erreur : le backend refuse (503) → l'UI reçoit une cause + un remède #
# --------------------------------------------------------------------------- #

def _erreur_503_ram(detail: str = ""):
    import httpx
    from openai import InternalServerError

    detail = detail or (
        "RAM insuffisante pour brain (~44 Go) : libre 80/80 Go virtuel, "
        "RAM réelle 46 Go (plancher 12), rien d'évinçable de plus"
    )
    return InternalServerError(
        f"Error code: 503 - {{'error': {detail!r}}}",
        response=httpx.Response(
            503, request=httpx.Request("POST", "http://localhost:8090/v1/chat/completions")
        ),
        body={"error": detail},
    )


class TestErreurBackendLisible:
    """Vécu le 2026-09-20 : la bulle rouge de KlodyAI montrait
    `Error code: 503 - {'error': "RAM insuffisante pour brain…"}` — le dict brut
    du SDK émis par `stream_api`, sans remède, sans une ligne dans agent.log ;
    et le relais WS s'arrêtant au premier `error`, les events posés ensuite
    restaient en file et avalaient le message SUIVANT."""

    def test_503_ram_sort_avec_cause_et_remede(self, chat_client, monkeypatch, caplog):
        # Pas de réessai : on juge le MESSAGE (le réessai est couvert plus bas).
        monkeypatch.setattr("config.LLM_503_ESSAIS", 0)
        FakeOpenAI._turns = [_erreur_503_ram()]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            with caplog.at_level("ERROR"):
                ws.send_json({"type": "chat", "content": "faut-il une autorisation ?"})
                events = _drain_until(ws, "error")
        contenu = events[-1]["content"]
        assert "Error code" not in contenu
        assert "{'error'" not in contenu
        assert "Pas assez de mémoire" in contenu
        assert "RAM réelle 46 Go" in contenu           # le détail du gateway est conservé
        assert "ferme des applications" in contenu     # …et un remède est donné
        assert "/admin/status" in contenu
        # Et l'erreur est JOURNALISÉE côté serveur (avant, seule l'UI la voyait).
        assert any("run_agent" in r.getMessage() for r in caplog.records)

    def test_le_message_suivant_n_est_pas_avale(self, chat_client, monkeypatch):
        # Après l'erreur, la file par connexion ne doit rien garder : le tour
        # suivant reçoit SA réponse, pas un `done`/`error` périmé.
        monkeypatch.setattr("config.LLM_503_ESSAIS", 0)
        FakeOpenAI._turns = [_erreur_503_ram()]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "premier"})
            _drain_until(ws, "error")
            # Un orchestrateur (donc un faux client) est construit PAR message :
            # le script du second tour se pose entre les deux envois.
            FakeOpenAI._turns = [_text_turn("Bonjour après la panne")]
            ws.send_json({"type": "chat", "content": "second"})
            events = _drain_until(ws, "done")
        types = [e["type"] for e in events]
        assert "error" not in types, types
        streamed = "".join(e["content"] for e in events if e["type"] == "token")
        assert "panne" in streamed

    def test_503_puis_succes_est_rejoue_sans_erreur(self, chat_client, monkeypatch):
        # Le réessai vit AUSSI sur le chemin WebSocket (stream_api), pas
        # seulement dans LLMClient.stream_chat que l'API remplace.
        monkeypatch.setattr("config.LLM_503_ESSAIS", 1)
        monkeypatch.setattr("config.LLM_503_ATTENTE_S", 0.0)
        FakeOpenAI._turns = [_erreur_503_ram(), _text_turn("Réponse après réessai")]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "salut"})
            events = _drain_until(ws, "done")
        types = [e["type"] for e in events]
        assert "error" not in types, types
        # L'attente est annoncée dans le filigrane (reasoning), puis la réponse arrive.
        statuts = [e["content"] for e in events if e["type"] == "reasoning"]
        assert any("nouvel essai 1/1" in s for s in statuts), statuts
        streamed = "".join(e["content"] for e in events if e["type"] == "token")
        assert "réessai" in streamed


# --------------------------------------------------------------------------- #
# 503 mémoire PERSISTANT sur brain → le tour est servi par coder, en dégradé   #
# --------------------------------------------------------------------------- #

@pytest.fixture
def repli_actif(monkeypatch):
    """Mode gateway : généraliste et modèle de code derrière le même point
    d'entrée. Rend l'alias du généraliste (celui que porte `orch.llm.model`)."""
    import agent.llm as llm_mod

    generaliste = llm_mod.LLMClient.__init__.__defaults__[0]
    monkeypatch.setattr("agent.llm.BACKEND", "mlx")
    monkeypatch.setattr("config.BACKEND", "mlx")
    monkeypatch.setattr("config.LLM_MODEL", generaliste)
    monkeypatch.setattr("config.CODE_MODEL", "coder-de-test")
    monkeypatch.setattr("config.CODE_BASE_URL", llm_mod.LLM_BASE_URL)
    monkeypatch.setattr("config.LLM_503_REPLI", True)
    monkeypatch.setattr("config.LLM_503_ESSAIS", 1)
    monkeypatch.setattr("config.LLM_503_ATTENTE_S", 0.0)
    return generaliste


class TestRepliCoder:
    """Mesuré le 2026-11-15 : 46 refus 503 pour 2 852 requêtes réussies en 45
    jours, seul mode d'échec du chat. « RAM réelle 54 Go (plancher 12) » refusait
    brain (~52 Go) pendant des minutes — le réessai (5 s, 10 s) n'y changeait
    rien — alors que coder (~40 Go) tenait."""

    def test_503_persistant_puis_coder_repond(self, chat_client, repli_actif):
        FakeOpenAI._turns = [
            _erreur_503_ram(), _erreur_503_ram(), _text_turn("Réponse du modèle de repli"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "salut"})
            events = _drain_until(ws, "done")
        types = [e["type"] for e in events]
        assert "error" not in types, types
        # 1 appel + 1 réessai sur le généraliste, PUIS le repli — dans cet ordre.
        assert FakeOpenAI.modeles == [repli_actif, repli_actif, "coder-de-test"]
        streamed = "".join(e["content"] for e in events if e["type"] == "token")
        assert "repli" in streamed
        # Le mode dégradé est ANNONCÉ dans le filigrane, avec les deux alias.
        statuts = [e["content"] for e in events if e["type"] == "reasoning"]
        annonce = [s for s in statuts if "mode dégradé" in s]
        assert len(annonce) == 1, statuts
        assert "coder-de-test" in annonce[0] and repli_actif in annonce[0]
        # …et les stats du message nomment le modèle qui a RÉELLEMENT répondu.
        stats = [e for e in events if e["type"] == "message_stats"]
        assert stats and stats[-1]["model"] == "coder-de-test"

    def test_le_message_suivant_repart_sur_le_generaliste(self, chat_client, repli_actif):
        # Le repli vaut pour le tour : rien ne reste épinglé sur coder.
        FakeOpenAI._turns = [_erreur_503_ram(), _erreur_503_ram(), _text_turn("dégradé")]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "premier"})
            _drain_until(ws, "done")
            FakeOpenAI._turns = [_text_turn("nominal")]
            ws.send_json({"type": "chat", "content": "second"})
            _drain_until(ws, "done")
        assert FakeOpenAI.modeles == [repli_actif]

    def test_503_des_deux_cotes_rend_le_message_du_generaliste(self, chat_client, repli_actif):
        FakeOpenAI._turns = [
            _erreur_503_ram(), _erreur_503_ram(),
            _erreur_503_ram("RAM insuffisante pour coder (~40 Go) : RAM réelle 30 Go (plancher 12)"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "salut"})
            events = _drain_until(ws, "error")
        # Un seul essai sur coder : ni réessai, ni second repli.
        assert FakeOpenAI.modeles == [repli_actif, repli_actif, "coder-de-test"]
        contenu = events[-1]["content"]
        assert "Pas assez de mémoire" in contenu
        assert f"« {repli_actif} »" in contenu       # le message d'avant, pas celui de coder
        assert "coder-de-test" not in contenu
        # C'est le refus du modèle DEMANDÉ qui est rendu, détail compris.
        assert "RAM réelle 46 Go" in contenu
        assert "RAM réelle 30 Go" not in contenu

    def test_pas_de_repli_en_mode_ollama(self, chat_client, repli_actif, monkeypatch):
        monkeypatch.setattr("agent.llm.BACKEND", "ollama")
        monkeypatch.setattr("config.BACKEND", "ollama")
        FakeOpenAI._turns = [_erreur_503_ram()]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "salut"})
            _drain_until(ws, "error")
        assert FakeOpenAI.modeles == [repli_actif, repli_actif]


class TestApercuBlenderDansLeChat:
    """Vécu le 2026-12-13 : le personnage est créé, et le chat n'affiche qu'un
    chemin `/var/folders/…png`. Le résultat d'outil rendu au modèle par le
    WebSocket doit porter l'image markdown servie par l'API."""

    def test_le_modele_recoit_l_image_a_recopier(self, chat_client, monkeypatch, tmp_path):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
        dossier = tmp_path / "klody_blender"
        dossier.mkdir()
        image = dossier / "apercu_Homme.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        # Chemin APRÈS la troncature (3000) : la note se calcule sur le résultat entier.
        resultat = json.dumps({"status": "ok", "bourre": "x" * 4000, "apercu": {"chemin": str(image)}})
        from agent.orchestrator import Orchestrator
        monkeypatch.setattr(Orchestrator, "_execute_tool", lambda self, nom, args: resultat)
        FakeOpenAI._turns = [
            _tool_turn("call_1", "mcp__blender__render_preview", "{}"),
            _text_turn("Voilà"),
        ]
        with chat_client.websocket_connect(WS_URL) as ws:
            _connect_ready(ws)
            ws.send_json({"type": "chat", "content": "montre la scène"})
            _drain_until(ws, "done")
        vus = _tool_messages(FakeOpenAI.captured)
        assert any(
            "![Aperçu apercu_Homme](http://127.0.0.1:8000/api/blender/apercu/apercu_Homme.png?v=" in c
            for c in vus
        ), vus
        # Et la route sert bien cette image à l'app.
        reponse = chat_client.get("/api/blender/apercu/apercu_Homme.png")
        assert reponse.status_code == 200
        assert reponse.headers["content-type"] == "image/png"
        assert reponse.content == image.read_bytes()


def test_collaboration_auto_puis_question_simple_et_pin(chat_client, monkeypatch):
    from unittest.mock import Mock

    import httpx
    from agent import experts, orchestrator
    from agent.router import RoutingDecision

    monkeypatch.setattr("config.LOCAL_EXPERTS", True)
    monkeypatch.setattr("config.BACKEND", "mlx")
    monkeypatch.setattr("config.LLM_BASE_URL", "http://127.0.0.1:8090/v1")
    monkeypatch.setattr(orchestrator, "ROUTER_ENABLED", True)
    monkeypatch.setattr(orchestrator.Orchestrator, "_detect_interactive_skill", lambda *_: False)
    router = Mock()
    router.classify.side_effect = [
        RoutingDecision(level, "explain", 6, False, False, "analyse")
        for level in ("hard", "easy", "hard", "easy")
    ]
    monkeypatch.setattr(orchestrator.Orchestrator, "router", property(lambda _: router))
    gateway = Mock()
    gateway.json.return_value = {"data": [
        {"owned_by": "klody-core", "id": key} for key in ("qwen4", "nano", "muse")
    ]}
    monkeypatch.setattr(httpx, "get", Mock(return_value=gateway))
    models = []

    def stream(self, **params):
        if not params.get("stream"):
            return _Completion("")
        model = params["model"]
        models.append(model)
        return iter(_text_turn("Avis" if model == "nano" else "Résultat"))

    monkeypatch.setattr(_Completions, "create", stream)
    with chat_client.websocket_connect(WS_URL) as ws:
        _connect_ready(ws)
        for pin, expected, auto_review in [
            (None, ["qwen4", "nano"], True),
            (None, ["qwen4"], False),
            (experts.LABELS["qwen4"], ["qwen4"], False),
            (experts.COLLAB, ["qwen4", "nano"], False),
        ]:
            models.clear()
            if pin:
                ws.send_json({"type": "model_change", "model": pin})
                _drain_until(ws, "model_changed")
            ws.send_json({"type": "chat", "content": "Explique le résultat de ce calcul."})
            events = _drain_until(ws, "done")
            assert models == expected
            decision = next(e["decision"] for e in events if e["type"] == "router_decision")
            assert (experts.COLLAB in decision["reasoning"]) == auto_review
            notes = [e for e in events if e["type"] == "assistant"
                     and "Vérification par Mistral" in e["content"]]
            assert len(notes) == int("nano" in expected)


@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("logistique", [None, "simple", "phases"])
def test_etude_autonome_sans_outils(chat_client, monkeypatch, manual, logistique):
    monkeypatch.setattr("config.THINKING_BUDGET_FORWARD", True)
    from unittest.mock import Mock

    import httpx
    from agent import experts, orchestrator
    from agent.router import RoutingDecision

    monkeypatch.setattr("config.LOCAL_EXPERTS", True)
    monkeypatch.setattr("config.BACKEND", "mlx")
    monkeypatch.setattr("config.LLM_BASE_URL", "http://127.0.0.1:8090/v1")
    monkeypatch.setattr(orchestrator, "ROUTER_ENABLED", True)
    monkeypatch.setattr(orchestrator.Orchestrator, "_detect_interactive_skill", lambda *_: False)
    router = Mock()
    router.classify.return_value = RoutingDecision("hard", "explain", 25, True, True, "analyse")
    monkeypatch.setattr(orchestrator.Orchestrator, "router", property(lambda _: router))
    gateway = Mock()
    gateway.json.return_value = {"data": [
        {"owned_by": "klody-core", "id": key} for key in ("qwen4", "nano")
    ]}
    monkeypatch.setattr(httpx, "get", Mock(return_value=gateway))
    calls = []

    def stream(self, **params):
        if not params.get("stream"):
            return _Completion("")
        calls.append(params)
        return iter(_text_turn("Avis" if params["model"] == "nano" else "Résultat"))

    monkeypatch.setattr(_Completions, "create", stream)
    with chat_client.websocket_connect(WS_URL) as ws:
        _connect_ready(ws)
        if manual:
            ws.send_json({"type": "model_change", "model": experts.COLLAB})
            _drain_until(ws, "model_changed")
        q = ("Sans outil, compare les risques, le coût et le plan de validation. "
             "Cas fictif de deux entrepôts, en 4 phrases maximum.")
        if logistique == "phases":
            q = ("Sans outil, analyse ce cas fictif. Trois quais traitent chacun 80 colis/h. "
                 "Le flux est de 210 colis/h. Un quai tombe en panne pendant 4 h. "
                 "File initiale de 40 colis. Chaque renfort traite 50 colis/h et coûte 35 €/h. "
                 "Les renforts sont disponibles après 1 h. Maximum 2 renforts par heure. "
                 "Objectif : file nulle à la fin des 4 h. Évalue la capacité, les risques "
                 "et le coût minimal, propose un plan de validation chiffré.")
        elif logistique:
            q = ("Sans outil, analyse ce cas fictif. Trois lignes traitent chacune 80 palettes/h. "
                 "La demande est de 210 palettes/h. Une ligne est en panne pendant 3 h. "
                 "Un renfort de 50 palettes/h coûte 32 €/h. En 5 phrases maximum, évalue "
                 "les risques, la capacité et le coût et propose un plan de validation.")
        ws.send_json({"type": "chat", "content": q})
        events = _drain_until(ws, "done")
        router.classify.assert_not_called()
        assert [c["model"] for c in calls] == ["qwen4", "nano"]
        assert all(not c.get("tools") for c in calls)
        assert calls[0]["extra_headers"] == {"X-Klody-Review": "nano"}
        assert "extra_headers" not in calls[1]
        prompt = calls[0]["messages"][-1]["content"]
        options = calls[0]["extra_body"]["chat_template_kwargs"]
        if logistique:
            if logistique == "phases":
                assert "RENFORT" in prompt and "175 €" in prompt
                assert calls[0]["max_tokens"] == 32
                assert "| H1 | 210 | 160 | 0 | 160 | 160 | 90 | 90 |" in prompt
            else:
                assert prompt.startswith(q + "\n\n[Bilan horaire calculé]") and "96 €" in prompt
            assert options == {"enable_thinking": False, "reasoning_effort": "off"}
            assert calls[0]["temperature"] == 0.0
            cost = "175 €" if logistique == "phases" else "96 €"
            assert cost in calls[1]["messages"][0]["content"]
            tables = [e["content"] for e in events if e["type"] == "assistant"
                      and "| H1 |" in e.get("content", "")]
            assert len(tables) == int(logistique == "phases")
            if tables:
                assert "| H4 | 210 | 160 | 1 | 210 | 210 | 0 | 240 |" in tables[0]
        else:
            assert prompt.startswith(q + "\n\n[Format de la collaboration]")
            assert options["reasoning_effort"] == "low"
        review_data = json.loads(calls[1]["messages"][-1]["content"])
        assert review_data["question"] == q
        if logistique == "phases":
            assert "90 colis à H1" in review_data["réponse"]
            assert "Résultat" not in review_data["réponse"]
            assert "".join(e["content"] for e in events if e["type"] == "token") == review_data["réponse"]
        else:
            assert review_data["réponse"] == "Résultat"
        assert "thinking_budget" not in calls[0].get("extra_body", {})
        assert calls[1]["extra_body"]["chat_template_kwargs"] == {"reasoning_effort": "low"}
        assert calls[1]["extra_body"]["thinking_budget"] == 896
        assert calls[1]["temperature"] == 0.0
        assert calls[1]["max_tokens"] == 8192
        assert any("Vérification par Mistral" in e.get("content", "") for e in events)
        calls.clear()
        q2 = "Analyse les dépendances de mon projet et justifie chaque point."
        ws.send_json({"type": "chat", "content": q2})
        _drain_until(ws, "done")
        router.classify.assert_called_once_with(q2)
        assert calls[0]["extra_body"]["chat_template_kwargs"]["reasoning_effort"] == "low"
        assert "96 €" not in calls[1]["messages"][0]["content"]
        assert "175 €" not in calls[1]["messages"][0]["content"]
        assert not any("| H1 |" in m["content"] for m in calls[1]["messages"][:1])
        assert calls[0]["tools"]
        assert any("Vérification par Mistral" in m["content"] for m in calls[0]["messages"])
        assert calls[1]["extra_body"]["chat_template_kwargs"]["reasoning_effort"] == "high"
        assert "thinking_budget" not in calls[1]["extra_body"]


def test_indice_auto_unique_sans_brouillon(chat_client, monkeypatch):
    from threading import Event
    from unittest.mock import Mock

    from agent import experts

    started = Event()
    warm = Mock(side_effect=started.set)
    monkeypatch.setattr(experts, "warm_collaboration", warm)
    monkeypatch.setattr(experts, "enabled", lambda: True)
    hint = {"type": "prepare_collaboration"}
    with chat_client.websocket_connect(WS_URL) as ws:
        _connect_ready(ws)
        ws.send_json({**hint, "content": "ignoré"})
        ws.send_json({"type": "model_change", "model": "qwen4"})
        _drain_until(ws, "model_changed")
        ws.send_json(hint)
        ws.send_json({"type": "model_change", "model": "auto"})
        _drain_until(ws, "model_changed")
        warm.assert_not_called()
        ws.send_json(hint)
        assert started.wait(2)
        ws.send_json(hint)
        ws.send_json({"type": "session_new"})
        assert _drain_until(ws, "session_init")[-1]["model"] == "auto"
        ws.send_json(hint)
        ws.send_json({"type": "ping"})
        _drain_until(ws, "pong")
    warm.assert_called_once_with()


def test_routage_reutilise_mais_generation_neuve(chat_client, monkeypatch):
    from unittest.mock import Mock

    from agent import experts, orchestrator, router

    monkeypatch.setattr(experts, "enabled", lambda: True)
    monkeypatch.setattr(experts, "automatic", lambda *a, **k: "qwen4")
    monkeypatch.setattr(orchestrator, "ROUTER_ENABLED", True)
    monkeypatch.setattr(orchestrator.Orchestrator, "_detect_interactive_skill", lambda *_: False)
    classify = Mock(return_value='{"difficulty":"easy","task_type":"explain","reasoning":"ok"}')
    monkeypatch.setattr(router.Router, "_call_llm", classify)
    turns = []

    def stream(self, **params):
        if not params.get("stream"):
            return _Completion("")
        turns.append(1)
        return iter(_text_turn("Réponse " + str(len(turns))))

    monkeypatch.setattr(_Completions, "create", stream)
    with chat_client.websocket_connect(WS_URL) as ws:
        _connect_ready(ws)
        for i in range(3):
            if i == 2:
                ws.send_json({"type": "session_new"})
                _drain_until(ws, "session_init")
            ws.send_json({"type": "chat", "content": "Explique le résultat de ce calcul."})
            _drain_until(ws, "done")
            assert classify.call_count == (2 if i == 2 else 1)
            assert len(turns) == i + 1


def test_selection_venus125_preparation_unique(chat_client, monkeypatch):
    from threading import Event
    from unittest.mock import Mock

    from agent import experts

    started = Event()
    warm = Mock(side_effect=started.set)
    monkeypatch.setattr(experts, "warm_venus125", warm)
    monkeypatch.setattr(experts, "enabled", lambda: True)
    monkeypatch.setitem(experts.LABELS, "venus125", "Missions complexes · Venus 125B")
    with chat_client.websocket_connect(WS_URL) as ws:
        _connect_ready(ws)
        for choice in ("venus35", "auto"):
            ws.send_json({"type": "model_change", "model": choice})
            _drain_until(ws, "model_changed")
        warm.assert_not_called()
        for _ in range(2):
            ws.send_json({"type": "model_change", "model": experts.LABELS["venus125"]})
            _drain_until(ws, "model_changed")
        assert started.wait(2)
    warm.assert_called_once_with()
