"""Router adaptatif — Roadmap v2 #4.

Classifie un prompt utilisateur en (difficulty, task_type) AVANT le ReAct loop,
pour permettre à l'orchestrator d'adapter sa stratégie :
- max_iterations selon la complexité
- use_planner: True uniquement si hard ou multi-fichier
- (futur #5) hot-swap du system prompt selon task_type
- (futur #7) best-of-N conditionnel si hard

Contrainte JSON conforme à docs/json-constraint-policy.md : validation Pydantic +
retry borné (réinjection d'un message de correction) AVANT le fallback safe — jamais
« strip + espoir ».
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from typing import Literal

from config import LLM_API_KEY, LLM_BASE_URL, LLM_HTTP_TIMEOUT, LLM_MAX_RETRIES, LLM_MODEL
from openai import OpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel, ValidationError
from tools.context_selection import SERVER_ALIASES, matches, normalize

from agent.erreurs_llm import resume_exception
from agent.logistique import capacity_case
from agent.plan_horaire import HourlyPlan

logger = logging.getLogger(__name__)


Difficulty = Literal["easy", "medium", "hard"]
TaskType = Literal[
    "edit", "refactor", "bug_fix", "feature", "explain", "self_dev",
    # Capacités étendues (Roadmap v2 #10) — workflows dédiés, prompts focalisés.
    "review", "test_gen", "security", "docs", "perf", "migrate",
    # Écriture NON-CODE (paroles, histoire, email, poème…). HORS _CODE_TASK_TYPES
    # → routée sur le généraliste (brain), jamais le coder (mauvais en créatif FR).
    "creative",
    # Production MUSICALE : l'artefact est du SON (MIDI, pistes, rendu audio), pas
    # du texte ni du code. Distinct de `creative`, qui écrit des PAROLES. Avant, la
    # demande tombait faute de mieux dans `explain` → prompt « analyse de code, ne
    # modifie rien » + 6 itérations (vécu session 4034ccc7). HORS _CODE_TASK_TYPES
    # → généraliste + prompts/music.md.
    "music",
]

# Types dont le livrable est une ÉCRITURE dans le projet : y montrer du code sans
# l'avoir écrit est un échec, pas une réponse. L'orchestrateur le rattrape par le
# text-to-action sur `_TYPES_ACTIONNABLES`, par le garde « code affiché sans
# écriture » sur le reste. Tout TaskType figure dans EXACTEMENT un des deux ensembles —
# verrouillé par tests/test_types_qui_ecrivent.py. Vécu le 2026-09-28 : les types
# ajoutés par #96 (2026-07-05) n'avaient été reportés dans AUCUNE liste de gardes
# de l'orchestrateur ; `easy/add_simple_test`, routée `test_gen`, affichait le test
# au lieu de l'écrire et rien ne la relançait (2 exécutions de banc sur 36).
TYPES_QUI_ECRIVENT: frozenset[str] = frozenset({
    "edit", "refactor", "bug_fix", "feature", "self_dev",
    "test_gen", "docs", "migrate",
})
# Types où une réponse TEXTE peut être le livrable : explication, revue, audit,
# diagnostic de performance (« pourquoi c'est lent ? »), paroles, morceau produit
# par ses propres outils. Un extrait de code y est légitime.
TYPES_REPONSE_TEXTE: frozenset[str] = frozenset({
    "explain", "review", "security", "perf", "creative", "music",
})

# Nb d'essais LLM supplémentaires après l'appel initial sur échec de validation.
# 1 appel initial + _ROUTER_MAX_RETRIES retries = (_ROUTER_MAX_RETRIES + 1) appels max.
_ROUTER_MAX_RETRIES = 2


class _RouterClassification(BaseModel):
    """Schéma strict des 3 champs émis par le LLM, validés par Pydantic.

    Les `Literal` rejettent nativement toute valeur hors-domaine → ValidationError.
    Ne couvre PAS les champs dérivés (max_iterations/use_planner/use_best_of_n) qui
    restent calculés par `_decide_strategy` dans le dataclass public RoutingDecision.
    Les champs en trop émis par le modèle sont ignorés (comportement Pydantic v2).
    """

    difficulty: Difficulty
    task_type: TaskType
    reasoning: str = ""


@dataclass
class RoutingDecision:
    """Décision de routage retournée par le Router."""

    difficulty: Difficulty
    task_type: TaskType
    max_iterations: int
    use_planner: bool
    use_best_of_n: bool
    reasoning: str
    raw_response: str = ""  # pour debug/eval

    def to_dict(self) -> dict:
        return asdict(self)


# --- Defaults selon difficulty/task_type ----------------------------------- #

_MAX_ITER = {"easy": 6, "medium": 14, "hard": 25}

# Task_types multi-étapes : sur une tâche `medium`, ils déclenchent quand même le
# planner (audit sécu, migration, perf, génération de tests d'intégration… se
# décomposent en étapes même quand la difficulté est jugée moyenne).
_PLANNER_MEDIUM_TYPES = (
    "feature", "refactor", "self_dev",
    "security", "migrate", "perf", "test_gen",
    # Un morceau se décompose toujours (générer → juger → instrumenter → poser
    # les notes → rendre) : le planner y gagne autant que sur une feature.
    "music",
)

# Plancher de difficulté par task_type : certains travaux ne PEUVENT pas être
# « easy » quel que soit l'énoncé. Une demande musicale tient en une phrase
# (« une progression IV-I-V ») et se fait classer easy → 6 itérations, alors
# qu'elle demande N appels d'outils (piste, instrument, notes, rendu). Vécu
# 22/07 : mort sur « Limite d'itérations: 6 », mélodie jamais posée.
_MIN_DIFFICULTY = {"music": "medium"}
_DIFFICULTY_ORDER = {"easy": 0, "medium": 1, "hard": 2}


# `music` posé sur une demande qui nomme une application 3D et ne contient AUCUN
# mot du son. Vécu le 2026-12-13 : « avec l'aide de Blender crée moi un homme en
# 3D » classé music/hard ⇒ prompts/music.md (« tu produis dans REAPER… appelle
# launch_reaper ») ⇒ le modèle appelle `mcp__reaper__launch_reaper`, outil qui
# n'était même pas chargé (« Outil inconnu »). Rattrapage déterministe et étroit :
# il faut l'application 3D nommée ET zéro vocabulaire sonore. `creative` =
# généraliste + default.md, le type des sessions Blender déjà réussies.
_APPLIS_3D = SERVER_ALIASES["blender"] + SERVER_ALIASES["unity"]
_MOTS_DU_SON = (
    "musique", "musical", "musicale", "chanson", "morceau", "melodie", "accord", "accords",
    "basse", "beat", "bpm", "tempo", "midi", "piste", "pistes", "audio", "son", "sons",
    "sonore", "instrument", "instrumental", "rythme", "mesures", "mineur", "majeur",
    "wav", "mp3", "voix", "chant", "compose", "composer", "bande son", "bande-son",
    "reaper", "ableton", "gadget", "sample", "samples", "mix", "mixage",
)


def _music_hors_son(task_type: str, user_prompt: str) -> bool:
    """Vrai si `music` a été posé sur une demande 3D sans aucun mot du son."""
    if task_type != "music":
        return False
    texte = normalize(user_prompt)
    return matches(texte, _APPLIS_3D) and not matches(texte, _MOTS_DU_SON)


def _decide_strategy(difficulty: Difficulty, task_type: TaskType) -> dict:
    """Dérive use_planner / use_best_of_n / max_iter depuis la classif.

    Règles :
    - Plancher de difficulté par type (cf. _MIN_DIFFICULTY) appliqué EN PREMIER
    - Planner si hard, ou (medium + type multi-étapes) → cf. _PLANNER_MEDIUM_TYPES
    - Best-of-N si hard OU self_dev (changements de code critique)
    - max_iter dérivé de la difficulty (après plancher)
    """
    floor = _MIN_DIFFICULTY.get(task_type)
    if floor and _DIFFICULTY_ORDER[difficulty] < _DIFFICULTY_ORDER[floor]:
        difficulty = floor  # type: ignore[assignment]
    use_planner = (difficulty == "hard") or (
        difficulty == "medium" and task_type in _PLANNER_MEDIUM_TYPES
    )
    use_best_of_n = difficulty == "hard" or task_type == "self_dev"
    return {
        "max_iterations": _MAX_ITER[difficulty],
        "use_planner": use_planner,
        "use_best_of_n": use_best_of_n,
    }


def short_answer_limit(prompt: str) -> int | None:
    text = normalize(prompt)
    number = re.search(r"\b([4-8]) (?:phrases|sentences)\b", text)
    if number:
        return int(number[1])
    if re.search(r"\b(?:en bref|briefly|brievement|reponse courte|en quelques phrases)\b", text):
        return 5
    return None


def standalone_analysis(prompt: str) -> RoutingDecision | None:
    """Cas d'étude autonome et multi-critères. En cas de doute, garder le routeur."""
    if len(prompt) > 1600:
        return None
    text = " ".join(normalize(prompt.replace("’", "'")).split())
    # Ne pas confondre « sans outil externe » avec un refus de tous les outils.
    if not re.search(
        r"(?:^|[.,;!?] )(?:sans (?:(?:appeler|utiliser) (?:d'|les )?|aucun )?"
        r"outils?|without (?:using )?(?:any )?tools?)(?=[.,;:!?]|$)", text,
    ) and not re.match(
        r"^sans [^.!?;]{1,80} ni (?:appeler|utiliser) d'outils?(?=[.,;:!?]|$)", text,
    ):
        return None
    # Le plan validé fournit déjà toutes les contraintes de calcul. Maintenir
    # la demande explicite sans outil, même pour les données d'un site réel.
    if ("renfort" in text and re.search(r"\b(?:analyse|evalue|calcule|donne|compare)\b", text)
            and isinstance(capacity_case(prompt), HourlyPlan)):
        return RoutingDecision(
            difficulty="hard", task_type="explain",
            reasoning="Plan de charge horaire sans outil, vérification chiffrée",
            **_decide_strategy("hard", "explain"),
        )
    if not re.search(
        r"\b(?:cas (?:fictif|hypothetique|theorique)|scenario (?:fictif|hypothetique)"
        r"|exercice theorique|hypothetical (?:scenario|case)|fictional scenario"
        r"|(?:uniquement|seulement) (?:sur |a partir de )?(?:ces|les) donnees)\b", text,
    ):
        return None
    if not re.search(r"\b(?:analyse[rz]?|compare[rz]?|evalue[rz]?|analyze|evaluate)\b", text):
        return None
    if matches(text, (
        "code", "script", "python", "sql", "fichier joint", "piece jointe", "depot",
        "mon projet", "notre projet", "medical", "juridique", "securite", "investissement",
        "questionnaire", "qcm", "demontre", "preuve", "proof", "security",
    )) or "```" in prompt:
        return None
    criteria = (
        ("risque", "risques", "risk", "risks", "panne", "failure"),
        ("cout", "couts", "budget", "cost", "capacite", "capacity", "dimensionnement"),
        ("contraintes", "dependances", "constraints", "dependencies"),
        ("strategie", "plan", "architecture", "strategy", "solution"),
        ("validation", "tests", "verification", "monitoring"),
    )
    if sum(matches(text, group) for group in criteria) < 3:
        return None
    return RoutingDecision(
        difficulty="hard", task_type="explain",
        reasoning=("Étude de cas sans outil, vérification concise" if short_answer_limit(prompt)
                   else "Étude de cas sans outil, vérification approfondie"),
        **_decide_strategy("hard", "explain"),
    )


# --- Prompts du Router ------------------------------------------------------ #

_ROUTER_SYSTEM = """\
Tu es un router de tâches. Classifie chaque demande : soit du CODE, soit de
l'ÉCRITURE NON-CODE (créative). La plupart sont du code, mais PAS toutes.

Réponds UNIQUEMENT par un objet JSON valide, sans markdown, sans texte avant ou après :
{"difficulty": "easy|medium|hard", "task_type": "edit|refactor|bug_fix|feature|explain|self_dev|review|test_gen|security|docs|perf|migrate|creative|music", "reasoning": "phrase courte"}

DIFFICULTY :
- easy   : 1 fichier, modification localisée (<30s). Rename, fix typo, add import, add docstring, add 1 test simple.
- medium : 1-3 fichiers, refactor léger ou bug à corriger via test (<2min). Extract function, add type hints, fix failing test, add CLI arg, add logging.
- hard   : multi-fichier, debug subtil, perf, async, architecture (>2min). Race condition, optimize O(n²), migrate sync→async, full endpoint, debug suite, self_dev en général.

TASK_TYPE :
- edit     : rename, fix typo, format. Pas de logique nouvelle.
- refactor : extract function, restructure, style change. Code équivalent réorganisé.
- bug_fix  : un test échoue, un bug rapporté → corriger le code (pas le test).
- feature  : ajouter du code nouveau (fonction, classe, endpoint, test).
- explain  : question, lecture, analyse. Pas de modification de fichier.
- self_dev : l'utilisateur demande à Klody de modifier SON PROPRE code source
             (ajouter un outil à Klody, optimiser l'orchestrator, créer un nouveau
             prompt focalisé, intégrer une lib dans le repo klody-code-ai, etc.).
             Mots-clés : "améliore-toi", "ajoute-toi un outil", "modifie ton code",
             "optimise tes algorithmes", "intègre une nouvelle bibliothèque dans
             ton repo", "ajoute une fonctionnalité à Klody".
- review   : relire/critiquer du code existant SANS le modifier → rapport de revue
             (bugs, sécurité, perf, lisibilité). Mots-clés : "relis", "revue de code",
             "que penses-tu de ce code", "code review", "cherche des bugs dans".
- test_gen : écrire des tests (unitaires ou d'intégration) pour du code existant.
             Mots-clés : "écris des tests", "génère les tests", "couvre X de tests",
             "tests unitaires", "tests d'intégration".
- security : audit de sécurité / OWASP, recherche de vulnérabilités → rapport.
             Mots-clés : "audit sécurité", "vulnérabilités", "OWASP", "injection SQL",
             "faille", "est-ce sécurisé".
- docs     : générer/mettre à jour de la documentation (docstrings, README, doc d'API).
             Mots-clés : "documente", "ajoute des docstrings", "écris le README",
             "génère la doc".
- perf     : analyse de performance / optimisation mémoire (mesure puis optimise).
             Mots-clés : "optimise les perfs", "c'est lent", "réduis la mémoire",
             "profile", "goulot d'étranglement".
- migrate  : migration de version (langage, framework, lib) ou de dépendances.
             Mots-clés : "migre vers", "mets à jour la version", "passe de X à Y",
             "migration", "upgrade les dépendances".
- creative : écriture NON-CODE, en langage naturel destiné à un HUMAIN — paroles
             de chanson, poème, histoire, scénario, email, lettre, texte marketing.
             Génération OU retouche créative (rendre plus simple, ajouter des rimes
             ou des métaphores, changer le style, allonger, reformuler). Ce N'EST
             JAMAIS du code. Mots-clés : "écris une chanson/un texte/un poème/une
             histoire/des paroles", "style trap/rap/rnb", "des rimes", "reformule",
             "rends ce texte plus…".
- music    : produire de la MUSIQUE — l'artefact attendu est SONORE (notes MIDI,
             pistes, instruments, rendu audio), pas du texte. Composer une mélodie,
             une progression d'accords, une ligne de basse, une grille ; monter un
             morceau ; piloter le DAW. Mots-clés : "génère une mélodie/progression/
             suite d'accords/ligne de basse", "compose", "fais-moi un morceau/un
             beat", "en fa mineur", "IV-I-V", "120 bpm", "16 mesures", "dans REAPER",
             "sur une piste", "avec tel instrument", "rends/exporte le morceau".

⚠ creative vs music — c'est la NATURE DU LIVRABLE qui tranche, pas le mot
  "chanson" :
  - des MOTS à lire (paroles, refrain, texte) → creative
  - du SON à écouter (notes, accords, pistes, audio) → music
  - les deux demandés ensemble → music (le texte sera écrit en cours de route)

Exemples :
- "renomme `usr` en `user` dans app.py" → {"difficulty":"easy","task_type":"edit","reasoning":"rename localisé 1 fichier"}
- "ajoute une docstring à compute_area" → {"difficulty":"easy","task_type":"edit","reasoning":"docstring 1 fonction"}
- "le test test_calc.py échoue, corrige le code" → {"difficulty":"medium","task_type":"bug_fix","reasoning":"bug fix avec test existant"}
- "extrais ce code dupliqué en fonction" → {"difficulty":"medium","task_type":"refactor","reasoning":"refactor avec extraction"}
- "il y a une race condition dans worker.py" → {"difficulty":"hard","task_type":"bug_fix","reasoning":"debug async complexe"}
- "ajoute un endpoint FastAPI complet avec test" → {"difficulty":"hard","task_type":"feature","reasoning":"multi-fichier route+model+test"}
- "explique-moi comment fonctionne ce module" → {"difficulty":"easy","task_type":"explain","reasoning":"lecture sans modif"}
- "ajoute-toi un outil pour compter les lignes d'un fichier" → {"difficulty":"medium","task_type":"self_dev","reasoning":"nouveau tool dans le repo Klody"}
- "améliore tes performances de retrieval" → {"difficulty":"hard","task_type":"self_dev","reasoning":"optimisation interne Klody"}
- "relis parser.py et dis-moi ce qui cloche" → {"difficulty":"medium","task_type":"review","reasoning":"revue de code sans modif"}
- "écris des tests unitaires pour utils.py" → {"difficulty":"medium","task_type":"test_gen","reasoning":"génération de tests"}
- "audite la sécurité de ce endpoint" → {"difficulty":"hard","task_type":"security","reasoning":"audit OWASP flux non fiable"}
- "ajoute des docstrings à ce module" → {"difficulty":"easy","task_type":"docs","reasoning":"documentation localisée"}
- "cette fonction est trop lente, optimise-la" → {"difficulty":"hard","task_type":"perf","reasoning":"analyse perf + optim"}
- "migre ce code de Python 3.9 vers 3.12" → {"difficulty":"hard","task_type":"migrate","reasoning":"migration de version"}
- "écris-moi une chanson d'amour, style trap R&B, langage familier" → {"difficulty":"medium","task_type":"creative","reasoning":"écriture de paroles, non-code"}
- "rends ce texte plus simple et ajoute des rimes et des métaphores" → {"difficulty":"easy","task_type":"creative","reasoning":"retouche de texte créatif, non-code"}
- "écris une histoire courte sur un robot qui rêve" → {"difficulty":"medium","task_type":"creative","reasoning":"fiction, non-code"}
- "génère-moi une progression IV-I-V (Fa, Do, Sol)" → {"difficulty":"medium","task_type":"music","reasoning":"accords à produire, livrable sonore"}
- "compose une mélodie en fa mineur sur 16 mesures" → {"difficulty":"medium","task_type":"music","reasoning":"composition MIDI"}
- "fais-moi un morceau zouk complet et rends-le en wav" → {"difficulty":"hard","task_type":"music","reasoning":"morceau entier + rendu audio"}
- "ajoute une ligne de basse sur la piste Basse dans REAPER" → {"difficulty":"medium","task_type":"music","reasoning":"écriture MIDI dans le DAW"}
- "écris les paroles d'une chanson d'amour en zouk" → {"difficulty":"medium","task_type":"creative","reasoning":"des mots à lire, pas du son"}
"""

# Message de correction réinjecté entre deux essais quand la validation échoue.
_CORRECTION_PROMPT = (
    "Ta réponse précédente n'était pas un JSON valide conforme au schéma attendu. "
    "Réponds UNIQUEMENT par cet objet JSON, sans markdown ni texte autour : "
    '{"difficulty":"easy|medium|hard",'
    '"task_type":"edit|refactor|bug_fix|feature|explain|self_dev|'
    'review|test_gen|security|docs|perf|migrate|creative",'
    '"reasoning":"phrase courte"}'
)


class RouteCache:
    """Huit classifications validées par session, sans texte ni réponse du modèle."""

    def __init__(self) -> None:
        self.entries: dict[bytes, tuple[float, Difficulty, TaskType]] = {}

    @staticmethod
    def key(model: str, prompt: str) -> bytes:
        return hashlib.sha256(json.dumps([model, prompt]).encode()).digest()

    def get(self, model: str, prompt: str) -> RoutingDecision | None:
        key = self.key(model, prompt)
        entry = self.entries.get(key)
        if entry is None:
            return None
        expiry, difficulty, task = entry
        if time.monotonic() >= expiry:
            del self.entries[key]
            return None
        return RoutingDecision(
            difficulty=difficulty, task_type=task, reasoning="Classification réutilisée dans cette session",
            **_decide_strategy(difficulty, task),
        )

    def put(self, model: str, prompt: str, decision: RoutingDecision) -> None:
        key = self.key(model, prompt)
        if len(self.entries) >= 8 and key not in self.entries:
            del self.entries[next(iter(self.entries))]
        self.entries[key] = (time.monotonic() + 300, decision.difficulty, decision.task_type)


class Router:
    """Router LLM léger qui classifie une demande coding."""

    def __init__(self, model: str | None = None):
        self.cache: RouteCache | None = None
        self.model = model or LLM_MODEL
        # Résumé de la dernière erreur de transport (« HTTP 503 »…), pour que le
        # fallback en nomme la cause. Vide après un appel réussi.
        self._derniere_erreur: str = ""
        self.client = OpenAI(
            base_url=LLM_BASE_URL,
            api_key=LLM_API_KEY,
            timeout=LLM_HTTP_TIMEOUT,
            max_retries=LLM_MAX_RETRIES,
        )

    def close(self) -> None:
        """Ferme le client (pool httpx) — le Router en possède un EN PROPRE.

        L'API crée un Orchestrator par message WebSocket, donc potentiellement
        un Router par message (init lazy) : sans fermeture, chaque pool restait
        à la merci du GC — un des sites de la fuite ~5-6 Gio/jour de
        com.klody.api (audit 2026-08-09). Idempotent, jamais d'exception ;
        défensif car les tests posent parfois un faux client sans close().
        """
        fermeture = getattr(self.client, "close", None)
        if callable(fermeture):
            with contextlib.suppress(Exception):
                fermeture()

    def classify(self, user_prompt: str) -> RoutingDecision:
        """Classifie un prompt en RoutingDecision.

        Conforme à docs/json-constraint-policy.md : validation Pydantic + RETRY borné
        (réinjection d'un message de correction) AVANT le fallback safe medium/explain.
        Une erreur de TRANSPORT (réseau/timeout) court-circuite le retry → fallback
        direct (réessayer le parse serait inutile).
        """
        cache = getattr(self, "cache", None)
        if cache is not None:
            cached = cache.get(self.model, user_prompt)
            if cached is not None:
                return cached
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": _ROUTER_SYSTEM},
            {"role": "user", "content": user_prompt},
        ]
        last_raw = ""
        for attempt in range(_ROUTER_MAX_RETRIES + 1):
            raw = self._call_llm(messages)
            if raw is None:
                # Le résumé (« HTTP 503 », « connexion refusée ») remonte dans
                # l'en-tête de l'UI (`[fallback: LLM error: HTTP 503]`) : un
                # « LLM error » nu ne disait pas si c'était le réseau, la RAM ou
                # un modèle inconnu — vécu le 2026-09-20.
                return self._fallback(
                    reason=f"LLM error: {self._derniere_erreur or 'inconnue'}", raw=last_raw
                )
            last_raw = raw
            decision = self._parse_response(raw, user_prompt)
            if decision is not None:
                if cache is not None:
                    cache.put(self.model, user_prompt, decision)
                return decision
            if attempt < _ROUTER_MAX_RETRIES:
                logger.warning(
                    "Router: parse invalide (essai %d/%d) → relance avec correction",
                    attempt + 1, _ROUTER_MAX_RETRIES + 1,
                )
                messages.append({"role": "assistant", "content": raw})
                messages.append({"role": "user", "content": _CORRECTION_PROMPT})

        logger.warning(
            "Router: parse invalide après %d essais → fallback", _ROUTER_MAX_RETRIES + 1
        )
        return self._fallback(
            reason=f"parse failed after {_ROUTER_MAX_RETRIES + 1} attempts", raw=last_raw
        )

    def _call_llm(self, messages: list[ChatCompletionMessageParam]) -> str | None:
        """Un appel de classification (sans retry). Retourne le content stripé, ou
        None sur erreur de transport (réseau, timeout…) — distinct d'un parse invalide."""
        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0.0,
                max_tokens=200,
                stream=False,
            )
            self._derniere_erreur = ""
            return (resp.choices[0].message.content or "").strip()
        except Exception as exc:
            self._derniere_erreur = resume_exception(exc)
            logger.error("Router LLM call failed (%s): %s", self._derniere_erreur, exc)
            return None

    def _parse_response(self, raw: str, user_prompt: str) -> RoutingDecision | None:
        """Valide la réponse brute du LLM → RoutingDecision, ou None si invalide.

        Conforme à la politique JSON : NETTOYAGE (fences markdown, bloc <think> inline)
        PUIS validation Pydantic. Le nettoyage n'est jamais une garantie ; la garantie
        est la validation + le retry/fallback porté par classify(). Cette méthode ne
        relance PAS le LLM et n'applique PAS de fallback : elle retourne None pour
        signaler un échec de parse, à charge de l'appelant de décider retry vs fallback.
        """
        text = raw.strip()
        # Nettoyage (jamais une garantie) : <think>…</think> inline + fences markdown.
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"\s*```\s*$", "", text, flags=re.MULTILINE)
        match = re.search(r"\{[^{}]*\"difficulty\"[^{}]*\}", text, re.DOTALL)
        json_str = match.group(0) if match else text.strip()

        try:
            parsed = _RouterClassification.model_validate_json(json_str)
        except ValidationError:
            # Repli : certains modèles double-échappent le JSON (string contenant du JSON).
            try:
                parsed = _RouterClassification.model_validate(json.loads(json_str))
            except (ValidationError, json.JSONDecodeError, TypeError):
                logger.warning("Router: JSON invalide sur: %s", raw[:120])
                return None

        task_type: TaskType = parsed.task_type
        reasoning = parsed.reasoning
        if _music_hors_son(task_type, user_prompt):
            logger.info("Router: music → creative (application 3D nommée, aucun mot du son)")
            task_type = "creative"
            reasoning = "[music→creative : application 3D, aucun mot du son] " + reasoning
        strategy = _decide_strategy(parsed.difficulty, task_type)
        return RoutingDecision(
            difficulty=parsed.difficulty,
            task_type=task_type,
            reasoning=reasoning[:200],
            raw_response=raw,
            **strategy,
        )

    @staticmethod
    def _fallback(reason: str, raw: str) -> RoutingDecision:
        """Fallback safe : medium/explain, planner ON, pas de best-of-N."""
        strategy = _decide_strategy("medium", "explain")
        return RoutingDecision(
            difficulty="medium",
            task_type="explain",
            reasoning=f"[fallback: {reason}]",
            raw_response=raw,
            **strategy,
        )
