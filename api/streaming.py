"""Streaming LLM pour l'API WebSocket — extrait de `api/server.py` (lot 4.2).

Contient `stream_api`, le chemin de prod de la génération (pas de TTY, pas de
Rich). Sa signature DOIT rester alignée avec `LLMClient.stream_chat` — un test
de parité (`tests/test_stream_signature.py`) rougit dès qu'un kwarg manque.
"""
from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable
from typing import Any

import config
from agent import experts, venus_prose, venus_verify
from agent.cache_prefixe import journaliser_cache, tokens_en_cache
from agent.erreurs_llm import (
    _est_503_ram,
    attente_reessai_503,
    est_503,
    message_reessai_503,
    message_repli_503,
    modele_repli_503,
    noter_repli_503,
    pour_journal,
)
from agent.orchestrator import Orchestrator
from agent.plan_horaire import HourlyPlan
from agent.stream_guard import LoopGuard

logger = logging.getLogger(__name__)


def tool_result_views(name: str, result: str) -> tuple[str, str]:
    """La procédure demandée est indivisible, même dans le volet dépliable."""
    if name == "read_skill":
        return result, result
    text = result
    if len(result) > 3000:
        text = result[:3000] + f"\n… [tronqué, {len(result) - 3000} chars supplémentaires]"
    return text, (text[:600] + "…" if len(text) > 600 else text)


def turn_stats(event: dict, started: float) -> dict:
    """Temps du tour utilisateur, avec la dernière génération en diagnostic."""
    return {**event, "generation_s": event["latency_s"],
            "latency_s": round(time.monotonic() - started, 2)}


class StopGeneration(Exception):
    pass


def _wait_review_retry(delay: float, stop_flag: list[bool] | None) -> None:
    """Raccourcir la pause si le moteur bloquant vient de terminer sa requête."""
    deadline = time.monotonic() + delay
    blocked: bool | None = None
    while True:
        if stop_flag and stop_flag[0]:
            raise StopGeneration()
        left = deadline - time.monotonic()
        if left <= 0:
            return
        if blocked is not False and left > 0.25:
            busy = experts.review_blocked()
            if blocked and busy is False:
                return
            # Sans blocage observé, conserver le délai si la RAM manque durablement.
            blocked = busy is True
        time.sleep(max(0, min(0.5, deadline - time.monotonic())))


def make_stream_api(
    orch: Orchestrator,
    _put: Callable[[dict], None],
    stop_flag: list[bool] | None,
) -> Callable[..., tuple[str, Any]]:
    """Fabrique la closure `stream_api` branchée sur un orchestrateur donné.

    Retourne une fonction dont la signature est identique à
    `LLMClient.stream_chat` (hors `self`).
    """

    generated_in_turn = 0

    def stream_api(
        messages: list[dict],
        tools=None,
        token_callback=None,
        temperature: float = 0.1,
        silent: bool = False,
        tool_choice: str = "auto",
        max_tokens: int = 8192,
        enable_thinking: bool = False,
        thinking_budget: int | None = None,
        _recovering: bool = False,
        _essai_503: int = 0,
        _modele_repli: str | None = None,
    ) -> tuple[str, Any]:
        """Streaming direct sans Rich — pour l'API server (pas de TTY).

        Signature alignée avec LLMClient.stream_chat.
        max_tokens=8192 par défaut : permet de générer des gros fichiers
        (Three.js avec scène complète peut faire 3-5KB, donc ~1500-2000 tokens
        rien que pour le content de write_file). Avant : MLX coupait à ~500 tokens.
        """
        nonlocal generated_in_turn
        t0 = time.perf_counter()
        # Alias réellement servi : le modèle de session, ou le repli posé par la
        # branche 503 plus bas pour CET appel — `orch.llm.model` n'est pas touché.
        modele = _modele_repli or orch.llm.model
        if not silent:
            _put({"type": "thinking"})

        if enable_thinking:
            max_tokens = max(max_tokens, config.THINKING_MAX_TOKENS)
        params: dict = {
            "model": modele,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        # Indice local sans contenu. Seul Core décide si la préparation tient en RAM.
        review_planned = (
            modele == "qwen4" and not silent and not tools and experts.enabled()
            and (getattr(orch, "auto_collaboration", False) is True
                 or getattr(orch, "manual_collaboration", False) is True)
        )
        if review_planned:
            params["extra_headers"] = {"X-Klody-Review": "nano"}
        extra_body: dict = {}
        if config.LLM_REPETITION_PENALTY > 1.0:
            extra_body["repetition_penalty"] = config.LLM_REPETITION_PENALTY
        if enable_thinking:
            ctk: dict = {"enable_thinking": True}
            if thinking_budget is not None and config.THINKING_BUDGET_FORWARD:
                ctk["thinking_budget"] = thinking_budget
            extra_body["chat_template_kwargs"] = ctk
        experts.adapt(modele, enable_thinking, extra_body)
        # Le choix brut du contrôle reste interne. Seul le conseil chiffré par
        # le plan doit parvenir au flux, au callback et à la mémoire.
        plan = getattr(orch, "hourly_plan", None)
        select_check = not silent and not tools and isinstance(plan, HourlyPlan)
        if select_check:
            # Un seul mot attendu, aucun texte destiné à l’utilisateur.
            params["max_tokens"] = min(max_tokens, 32)
        summary = getattr(orch, "capacity_summary", "")
        if review_planned and isinstance(summary, str) and summary:
            # Calcul déjà effectué. Le template Qwen exige des réglages cohérents.
            extra_body["chat_template_kwargs"] = {"enable_thinking": False, "reasoning_effort": "off"}
            params["temperature"] = 0.0
        if (modele == "nano" and silent and not tools and not enable_thinking
                and getattr(orch, "brief_case", False) is True and experts.enabled()
                and config.THINKING_BUDGET_FORWARD and thinking_budget is not None):
            # oMLX attend ce paramètre à la racine, en dehors du template Jinja.
            extra_body["thinking_budget"] = thinking_budget
        if extra_body:
            params["extra_body"] = extra_body
        if tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice

        venus = modele in ("venus35", "venus125") and not silent and not select_check
        prompt = getattr(orch, "_current_user_prompt", None) or next(
            (m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
        limit = venus_verify.word_limit(prompt) if venus and isinstance(prompt, str) else None
        prose = None
        if (venus and modele == "venus125" and not tools and not limit and messages
                and messages[-1].get("role") == "user" and messages[-1].get("content") == prompt):
            prose = venus_prose.plan(prompt)
            if prose:
                # Ne pas écrire le plan dans l'historique, ni le réutiliser pendant la relecture.
                params["messages"] = [*messages[:-1], {
                    **messages[-1], "content": prompt + "\n\n" + prose.hint(prompt)}]
                params["extra_headers"] = {"X-Klody-Review": "venus125"}
        # Le proxy local peut placer la relecture juste après sa génération.
        # Un appel silencieux de vérification ne réserve pas de seconde relecture.
        if experts.enabled() and not tools and modele in ("venus35", "venus125"):
            if venus:
                params["extra_headers"] = {"X-Klody-Review": modele}
            elif silent and _modele_repli == modele:
                params["extra_headers"] = {"X-Klody-Review": "complete"}
        buffered = venus and bool(limit or (isinstance(prompt, str) and "liv" in prompt.lower().split()))
        full_content = ""
        reasoning_buf = ""
        raw_tool_calls: dict = {}
        usage = None

        loop_guard = (
            LoopGuard(
                reps=config.LLM_LOOP_REPS,
                min_unit=config.LLM_LOOP_MIN_UNIT,
                window=config.LLM_LOOP_WINDOW,
            )
            if config.LLM_LOOP_GUARD and not silent
            else None
        )
        reasoning_guard = (
            LoopGuard(
                reps=config.LLM_REASONING_LOOP_REPS,
                min_unit=config.LLM_LOOP_MIN_UNIT,
                window=config.LLM_LOOP_WINDOW,
            )
            if config.LLM_LOOP_GUARD and enable_thinking and not silent and not _recovering
            else None
        )

        if stop_flag and stop_flag[0]:
            raise StopGeneration()

        try:
            stream = orch.llm.client.chat.completions.create(**params)
            for chunk in stream:
                if stop_flag and stop_flag[0]:
                    if not silent:
                        _put({"type": "stream_end"})
                    raise StopGeneration()
                if getattr(chunk, "usage", None):
                    usage = chunk.usage
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if enable_thinking and not silent and not select_check:
                    reasoning_delta = orch.llm._delta_reasoning(delta)
                    if reasoning_delta:
                        _put({"type": "reasoning", "content": reasoning_delta})
                        if reasoning_guard is not None:
                            reasoning_buf += reasoning_delta
                            if reasoning_guard.cut(reasoning_buf) is not None:
                                logger.warning(
                                    "[loop-guard] boucle dégénérée dans le RAISONNEMENT "
                                    "(CoT) coupée après %d chars → réponse directe sans "
                                    "thinking", len(reasoning_buf),
                                )
                                with contextlib.suppress(Exception):
                                    stream.close()
                                _put({"type": "reasoning", "content":
                                      "\n⚠ boucle de raisonnement coupée — réponse directe."})
                                return stream_api(
                                    messages, tools=tools,
                                    token_callback=token_callback,
                                    temperature=temperature, silent=silent,
                                    tool_choice=tool_choice, max_tokens=max_tokens,
                                    enable_thinking=False, thinking_budget=None,
                                    _recovering=True, _modele_repli=_modele_repli,
                                )
                if delta.content:
                    full_content += delta.content
                    if select_check:
                        continue
                    if not silent and not buffered:
                        _put({"type": "token", "content": delta.content})
                    if token_callback and not venus:
                        token_callback(delta.content)
                    if loop_guard is not None:
                        cut = loop_guard.cut(full_content)
                        if cut is not None and cut < len(full_content):
                            trimmed = full_content[:cut].rstrip()
                            logger.warning(
                                "[loop-guard] répétition dégénérée coupée : %d → %d chars",
                                len(full_content), len(trimmed),
                            )
                            with contextlib.suppress(Exception):
                                stream.close()
                            full_content = trimmed
                            if venus:
                                break
                            if not silent:
                                _put({"type": "stream_trim", "content": trimmed})
                            return full_content, (
                                list(raw_tool_calls.values()) if raw_tool_calls else None
                            )
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        orch.llm._accumulate_tool_call(raw_tool_calls, tc)
        except StopGeneration:
            raise
        except Exception as e:
            # Vécu le 2026-09-20 : ce bloc envoyait `str(e)` à l'UI — le dict
            # brut du SDK (`Error code: 503 - {'error': "RAM insuffisante…"}`),
            # sans remède — et comme le relais WS s'arrête au PREMIER `error`,
            # c'est ce texte-là que l'utilisateur voyait, jamais celui de
            # `run_agent`. Désormais : un 503 est rejoué (borné, même décision
            # que la CLI, cf. agent/erreurs_llm.py), et toute autre erreur
            # REMONTE sans être affichée ici — `run_agent` est le seul
            # émetteur de `error`, avec un message lisible.
            if _modele_repli is not None:
                # Appel de repli : aucun réessai, aucun second repli. Un refus
                # remonte à l'appel d'origine, qui rend le refus du modèle demandé.
                raise
            attente = attente_reessai_503(e, _essai_503, orch.llm)
            if attente is not None:
                statut_txt = message_reessai_503(e, _essai_503, attente)
                logger.warning("%s", statut_txt)
                if not silent:
                    # `reasoning` : la seule surface texte que l'UI rend PENDANT
                    # l'attente (filigrane du CoT) ; `thinking` est déjà posé.
                    _put({"type": "reasoning", "content": f"⚠ {statut_txt}\n"})
                if silent and modele == "nano" and experts.enabled() and _est_503_ram(e):
                    _wait_review_retry(attente, stop_flag)
                else:
                    time.sleep(attente)
                return stream_api(
                    messages, tools=tools, token_callback=token_callback,
                    temperature=temperature, silent=silent, tool_choice=tool_choice,
                    max_tokens=max_tokens, enable_thinking=enable_thinking,
                    thinking_budget=thinking_budget, _recovering=_recovering,
                    _essai_503=_essai_503 + 1,
                )
            repli = modele_repli_503(e, orch.llm)
            if repli is not None:
                # Le 503 mémoire a survécu aux essais (vécu le 2026-11-15 : 54 Go
                # réels, brain ~52 refusé plusieurs minutes, coder ~40 passait) :
                # CET appel est rejoué sur le modèle de code. Même décision que la
                # CLI (agent/erreurs_llm.py) ; le modèle de session ne bouge pas.
                statut_txt = message_repli_503(e, orch.llm, repli)
                logger.warning("%s", pour_journal(statut_txt, 400))
                if not silent:
                    _put({"type": "reasoning", "content": f"⚠ {statut_txt}\n"})
                noter_repli_503(orch.llm)
                try:
                    return stream_api(
                        messages, tools=tools, token_callback=token_callback,
                        temperature=temperature, silent=silent, tool_choice=tool_choice,
                        max_tokens=max_tokens, enable_thinking=enable_thinking,
                        thinking_budget=thinking_budget, _recovering=_recovering,
                        _essai_503=_essai_503, _modele_repli=repli,
                    )
                except StopGeneration:
                    raise
                except Exception as e_repli:
                    if not est_503(e_repli):
                        raise
                    logger.warning(
                        "Repli refusé aussi (%s) — on rend le refus d'origine",
                        pour_journal(str(e_repli), 300),
                    )
            # `raise e`, pas `raise` nu : après un repli refusé, c'est le refus
            # du modèle DEMANDÉ qui doit remonter à `run_agent`.
            raise e

        # Taux de cache du préfixe, pour CHAQUE appel (silencieux compris). Sans
        # ce chiffre, un prompt système qui change d'un octet à chaque message
        # recalcule tous les schémas d'outils depuis le token 0 sans que rien ne
        # le dise — mesuré le 2026-09-27 : 11,2 s contre 0,55 s en cache.
        journaliser_cache(usage, modele, time.perf_counter() - t0)
        generated_in_turn += (getattr(usage, "completion_tokens", 0) or 0
                              if usage is not None else max(1, len(full_content) // 4))

        tool_calls = list(raw_tool_calls.values()) if raw_tool_calls else None

        if not tool_calls and full_content and tools:
            valid_names = {t["function"]["name"] for t in tools}
            text_part, parsed = orch.llm.extract_mixed_tool_call(full_content, valid_names)
            if parsed:
                tool_calls = parsed
                if not silent:
                    if text_part:
                        _put({"type": "token" if buffered else "stream_trim", "content": text_part})
                        if venus and token_callback:
                            token_callback(text_part)
                    else:
                        _put({"type": "discard_stream"})
                full_content = text_part
                return full_content, tool_calls

        if select_check and not tool_calls:
            full_content = plan.advice(full_content)
            _put({"type": "token", "content": full_content})
            if token_callback:
                token_callback(full_content)
        if venus and not tool_calls and full_content.strip():
            started = time.monotonic()
            try:
                def review(items):
                    return stream_api(items, silent=True, temperature=0,
                                      max_tokens=256, _modele_repli=modele)

                replacement = (venus_prose.revise(prose, prompt, full_content, review)
                               if prose else None)
                if replacement:
                    status, warning = "longueur corrigée", ""
                else:
                    verification = (venus_prose.review_request(prompt) if prose
                                    else getattr(orch, "_current_user_prompt", None))
                    status, replacement, warning = venus_verify.verify(
                        messages, verification, full_content, review)
            except StopGeneration:
                raise
            except Exception:
                logger.warning("Échec du contrôle Venus", exc_info=True)
                status, replacement, warning = "erreur", "", "Vérification indisponible."
            draft = full_content
            full_content = replacement or draft
            if prose and replacement and prose.accepts(draft) and not prose.accepts(replacement):
                full_content = draft
                warning = "Révision écartée, elle aurait modifié la longueur demandée."
            if prose and not prose.accepts(full_content):
                count = venus_verify.word_count(full_content)
                expected = str(prose.low) if prose.low == prose.high else f"{prose.low} à {prose.high}"
                warning = f"{warning} Longueur obtenue de {count} mots pour {expected} demandés.".strip()
            if limit and not venus_verify.structured_output(prompt, full_content):
                full_content = venus_verify.shorten(full_content, limit)
            logger.info("Contrôle %s %s %.3fs mots=%d→%d plafond=%s", modele, status,
                        time.monotonic() - started, venus_verify.word_count(draft),
                        venus_verify.word_count(full_content), limit)
            if warning:
                _put({"type": "reasoning", "content": "\n⚠ " + warning})
            if buffered or full_content != draft:
                _put({"type": "token" if buffered else "stream_trim", "content": full_content})
            if token_callback:
                token_callback(full_content)
        elif venus and full_content:
            if buffered:
                _put({"type": "token", "content": full_content})
            if token_callback:
                token_callback(full_content)
        if full_content and not silent:
            _put({"type": "stream_end"})
            elapsed = round(time.perf_counter() - t0, 2)
            if usage is not None:
                completion_toks = getattr(usage, "completion_tokens", 0) or 0
                prompt_toks = getattr(usage, "prompt_tokens", 0) or 0
                total_toks = getattr(usage, "total_tokens", 0) or (prompt_toks + completion_toks)
            else:
                completion_toks = max(1, len(full_content) // 4)
                prompt_toks = 0
                total_toks = completion_toks
            _put({"type": "message_stats", "latency_s": elapsed,
                  "tokens": generated_in_turn, "prompt_tokens": prompt_toks,
                  "cached_tokens": tokens_en_cache(usage),
                  "total_tokens": total_toks, "context_window": config.CONTEXT_WINDOW,
                  "model": modele})

        orch.llm.total_tokens += (
            (getattr(usage, "completion_tokens", 0) or 0) if usage is not None
            else len(full_content) // 4
        )

        return full_content, tool_calls

    return stream_api
