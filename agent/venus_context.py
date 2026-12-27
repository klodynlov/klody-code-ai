"""Contexte local des tours Venus. Aucune classification réseau."""
import re

from tools.skills import _ALWAYS_PREFIXES, _matching_terms, _skill_terms

MODELS = ("venus35", "venus125")
# Une interdiction limitée à un type d'outil ne désactive pas tous les outils.
_NO_TOOLS = re.compile(
    r"\b(?:sans\s+(?:(?:utiliser|appeler)\s+(?:d['’]|les?\s+)|aucun\s+)?"
    r"|sans\s+[\w-]+(?:\s+[\w-]+){0,3}\s+ni\s+|sans\s+recours\s+aux?\s+)"
    r"outils?(?=\s*(?:$|[.,;:!?]|ni\s+))", re.I
)
_BRIEF = re.compile(r"\b(?:bref|brève|concis|concise|courte?|\d+\s+mots|"
                    r"(?:une|deux|trois|quatre|cinq|\d+)\s+(?:phrases?|lignes?))\b", re.I)
_ANALYSIS = re.compile(r"\b(?:audit|analyse|compare|calcule|évalue|justifie|démontre|optimise)\b", re.I)
TEXT_PROMPT = (
    "Tu es Klody. Réponds en français, directement dans le format demandé. "
    "Pour ce tour, utilise uniquement les informations de la conversation. "
    "Aucun outil, aucune action extérieure. N'invente ni données ni vérifications. "
    "Distingue faits et hypothèses. Vérifie les calculs, unités et contraintes avant de conclure. "
    "Pour les approximations, donne la formule et arrondis à une décimale sauf indication contraire. "
    "Relis le texte, conserve les dates et évite les répétitions."
)


def text_only(query):
    return bool(_NO_TOOLS.search(query)) and not re.search(
        r"\b(?:skill|compétence|questionnaire|qcm)\b", query, re.I
    )


def direct_route(query):
    from agent.router import RoutingDecision
    return RoutingDecision(
        difficulty="medium" if _ANALYSIS.search(query) else "easy",
        task_type="explain", max_iterations=2, use_planner=False, use_best_of_n=False,
        reasoning="Réponse autonome demandée sans outil.",
    )


def brief(query):
    return bool(_BRIEF.search(query))


def relevant(skills, query):
    """Conserver les règles stables et les meilleurs noms pertinents du classement."""
    terms = {t for t in _skill_terms(query) if not t.isdecimal()}
    keep, ranked = [], []
    for skill in skills:
        if str(skill.get("slug", "")).startswith(_ALWAYS_PREFIXES):
            keep.append(skill)
            continue
        identity = dict(skill, description="")
        hits = _matching_terms(terms, identity)
        if hits and (len(_matching_terms(terms, skill)) >= 2 or
                     any(len(t) >= 5 and t in _skill_terms(skill.get("name", "")) for t in hits)):
            ranked.append(skill)
    return keep + ranked[:2]


def read_scope(query):
    """Liste fermée uniquement pour une demande explicite de lecture locale."""
    if not (re.search(r"\blecture seule\b", query, re.I)
            and re.search(r"\b(?:aucun autre outil|uniquement ces outils|seulement ces outils)\b", query, re.I)):
        return frozenset()
    allowed = {"read_file", "list_files", "search_in_files", "list_skills", "read_skill"}
    return frozenset(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", query.lower())) & allowed


def read_route():
    from agent.router import RoutingDecision
    return RoutingDecision(
        difficulty="hard", task_type="explain", max_iterations=20,
        use_planner=False, use_best_of_n=False,
        reasoning="Analyse de sources locales en lecture seule avec outils imposés.",
    )


def short_report(query):
    limit = re.search(r"\b(\d+)\s+mots?\s+max(?:imum)?\b", query, re.I)
    return bool(limit and 0 < int(limit.group(1)) <= 500)
