"""Experts locaux du chat. Les autres clients du modèle partagé restent inchangés."""
from __future__ import annotations

from threading import Lock
from urllib.parse import urlsplit

import config
import httpx

LABELS = {
    "qwen4": "Rapide · Qwen 4",
    "nano": "Expert · Mistral 5 Nano",
    "muse": "Code · Muse Glimmer 1.5",
}
COLLAB = "Collaboration · Qwen + Nano"


def enabled() -> bool:
    return (
        config.LOCAL_EXPERTS and config.BACKEND == "mlx"
        and urlsplit(config.LLM_BASE_URL).hostname in {"localhost", "127.0.0.1", "::1"}
    )


def menu(data: list[dict]) -> list[str]:
    ids = [row["id"] for row in data]
    if not enabled():
        return ids
    available = set(ids) & LABELS.keys()
    hidden = {row.get("alias_of") for row in data if row["id"] in available}
    choices = [label for key, label in LABELS.items() if key in available]
    if {"nano", "qwen4"} <= available:
        choices.append(COLLAB)
    return choices + [m for m in ids if m not in available and m not in hidden]


def selection(choice: str) -> str:
    if enabled():
        if choice == COLLAB:
            return "qwen4"
        for key, label in LABELS.items():
            if choice == label:
                return key
    return choice


def automatic(code: bool, difficulty: str, *, allow_review: bool = False) -> str | None:
    """Choisir un alias ou la collaboration, uniquement si le chat peut relire."""
    if not enabled():
        return None
    target = "muse" if code else "nano" if difficulty == "hard" else "qwen4"
    try:
        r = httpx.get(config.LLM_BASE_URL.rstrip("/") + "/models", timeout=1.5, trust_env=False)
        r.raise_for_status()
        available = {
            row.get("id") for row in r.json()["data"] if row.get("owned_by") == "klody-core"
        }
        if allow_review and difficulty == "hard" and {"qwen4", "nano"} <= available:
            return COLLAB
        if target in available:
            return target
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return None


def adapt(model: str, thinking: bool, extra: dict) -> None:
    """Les trois templates ne partagent ni les niveaux ni le budget de pensée."""
    if not enabled() or model not in LABELS:
        return
    effort = "low"
    if thinking and model != "qwen4":
        effort = "high" if model == "nano" else "medium"
    extra["chat_template_kwargs"] = {"reasoning_effort": effort}


def review_blocked() -> bool | None:
    """Une requête en cours empêche-t-elle Nano de tenir dans le budget local ?"""
    base = config.LLM_BASE_URL.rstrip("/")
    if not enabled() or not base.endswith("/v1"):
        return None
    try:
        # Lecture seule. Klody Core garde la décision finale (RAM réelle, réserve, LRU).
        response = httpx.get(base[:-3] + "/healthz", timeout=0.25, trust_env=False)
        response.raise_for_status()
        state = response.json()
        workers = state["workers"]
        if workers["nano"]["running"]:
            return False
        active = sum(
            worker["est_ram_gb"] for worker in workers.values()
            if worker["running"] and worker["inflight"] > 0 and not worker["canary"]
        )
        return active + workers["nano"]["est_ram_gb"] > state["budget_gb"]
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        return None


_preload_lock = Lock()


def warm_collaboration() -> None:
    """Préparer le premier modèle pendant la saisie, uniquement sur Core au repos."""
    from agent.journal_client import en_tetes

    base = config.LLM_BASE_URL.rstrip("/")
    if not enabled() or not base.endswith("/v1") or not _preload_lock.acquire(blocking=False):
        return
    try:
        status = httpx.get(base[:-3] + "/healthz", timeout=0.5, trust_env=False)
        status.raise_for_status()
        state = status.json()
        workers = state["workers"]
        if (not {"qwen4", "nano"} <= workers.keys() or state["resident_gb"] != 0
                or any(w["running"] or w["inflight"] for w in workers.values())):
            return
        # Requête ordinaire soumise aux garde-fous du gateway, sans données du chat.
        httpx.post(
            base + "/chat/completions",
            headers={**en_tetes(), "X-Klody-Source": "system"},
            json={"model": "qwen4", "messages": [{"role": "user", "content": "OK"}],
                  "max_tokens": 1, "stream": False},
            timeout=15, trust_env=False,
        ).raise_for_status()
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        return
    finally:
        _preload_lock.release()
