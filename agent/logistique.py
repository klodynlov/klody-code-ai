"""Bilan horaire exact pour les études de capacité à flux constant ou par phases."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from agent.plan_horaire import HourlyPlan, plan_hours

_NUMBERS = {
    word: n
    for n, word in enumerate(
        [
            "zero",
            "un",
            "deux",
            "trois",
            "quatre",
            "cinq",
            "six",
            "sept",
            "huit",
            "neuf",
            "dix",
            "onze",
            "douze",
        ]
    )
}
_NUMBERS["une"] = 1
_NUMBER = r"(?:[1-9][0-9]{0,5}|" + "|".join(_NUMBERS) + ")"
_RESOURCE = r"(?:quais?|agents?|postes?|lignes?|machines?|operateurs?|trieuses?|guichets?)"
_UNIT = r"(?:colis|palettes?|dossiers?|commandes?|pieces?|unites?|cartons?|envois?)"
_HOUR = r"(?:\s*/\s*h(?:eures?)?| par heure)"
_RATE = rf"(?P<rate>[1-9][0-9]{{0,5}}) (?P<unit>{_UNIT}){_HOUR}"
_CAPACITY = re.compile(
    rf"(?P<count>{_NUMBER}) (?P<resource>{_RESOURCE}) "
    rf"(?:(?:traite|traitent|trient|chargent|produisent|expedient|traitant) (?:chacune? )?|a )"
    rf"{_RATE}(?: chacune?)?"
)
_FLOW = re.compile(
    rf"(?:(?:le |la )?(?:flux(?: entrant)?|demande|debit entrant|arrivees) "
    rf"(?:(?:est|sont) (?:de |a )?|de )?|(?:un site|un entrepot|le site) doit traiter ){_RATE}"
)
_OUTAGE = re.compile(
    rf"(?P<loss>{_NUMBER}) (?P<resource>{_RESOURCE}) "
    rf"(?:(?:tombe|tombent) en panne|(?:(?:est|sont) )?(?:en panne|absent[e]?s?|indisponibles?)) "
    rf"(?:(?:pendant|durant|pour) )?(?P<hours>{_NUMBER}) *(?:heures?|h)"
)
_SUPPORT = re.compile(
    rf"(?P<offer>un|chaque) renfort (?:de|traite|apporte|a) {_RATE} "
    rf"(?:et )?coute (?P<price>[1-9][0-9]{{0,5}}) ?(?:euros?|eur){_HOUR}(?: entiere)?"
)


_DURATION = rf"(?P<hours>{_NUMBER}) *(?:heures?|h)"
_INITIAL = re.compile(
    rf"(?:file initiale|stock initial|retard initial) (?:de )?(?P<size>[0-9]{{1,6}}) (?P<unit>{_UNIT})"
)
_DELAY = re.compile(
    rf"(?:(?:les )?renforts (?:sont )?(?:disponibles|arrivent) apres |"
    rf"(?:le )?renfort (?:est )?(?:disponible|arrive) apres |delai de renfort de ){_DURATION}"
)
_LIMIT = re.compile(
    rf"(?:maximum|au plus) (?P<size>{_NUMBER}) renforts? (?:par heure|simultanement)"
)
_DEADLINE = re.compile(
    rf"(?:file nulle|file vide|aucun retard|resorber (?:la file|le retard)) "
    rf"(?:a la fin des |au bout de |en |apres ){_DURATION}"
)
_EACH = re.compile(
    r"(?:aucune attente|file nulle|file vide|aucun retard) (?:a chaque heure|chaque heure|en fin de chaque heure|a chaque releve horaire)"
)
_PERIOD = rf" (?:pendant|durant|sur) {_DURATION}"
_FIRST_PHASE = re.compile(_FLOW.pattern + _PERIOD)
_PHASE = re.compile(_RATE + _PERIOD)
_MAX_HOURS = 24


# Une contrainte supplémentaire, même sans chiffres, invalide le raccourci.
_TOPIC = (
    r"(?:les risques|la capacite|le cout(?: minimal)?|les contraintes|les dependances|"
    r"la marge|le deficit|le nombre de renforts|la file|le planning horaire)(?: pour eviter tout retard)?"
    r"|(?:propose )?(?:une strategie|un plan|le plan) de validation(?: chiffree?)?"
)
_INSTRUCTION = re.compile(
    r"sans (?:aucun )?outils?|(?:(?:analyse|evalue|compare) (?:ce |le )?)?"
    r"(?:cas|scenario) (?:fictif|hypothetique|theorique)|"
    r"(?:en )?[4-8] phrases(?: maximum)?|en bref|brievement|reponse courte|"
    r"(?:(?:analyse|evalue|compare|calcule|donne) )?"
    rf"(?:{_TOPIC})(?: et (?:{_TOPIC}))*"
)


@dataclass(frozen=True)
class Capacity:
    unit: str
    count: int
    rate: int
    flow: int
    loss: int
    hours: int
    boost: int
    price: int

    def summary(self) -> str:
        normal = self.count * self.rate
        reduced = (self.count - self.loss) * self.rate
        gap = self.flow - reduced
        needed = (gap + self.boost - 1) // self.boost
        total = reduced + needed * self.boost
        cost = needed * self.price * self.hours
        return (
            f"Hypothèses de flux constant à {self.flow} {self.unit}/h et de file initiale nulle. "
            f"Capacité normale {normal}/h, réduite {reduced}/h. "
            f"Sans renfort, déficit {gap}/h et file de {gap * self.hours} après {self.hours} h. "
            f"Pour éviter tout retard, minimum {needed} renfort(s) dès le début, "
            f"capacité {total}/h, marge {total - self.flow}/h, file nulle. "
            f"Coût {needed} × {self.hours} h × {self.price} €/h = {cost} €. "
            "Risque de retard si le renfort démarre trop tard. "
            f"Test sur {self.hours} h au flux annoncé, {self.flow * self.hours} {self.unit} "
            "reçus et autant traités, aucune attente à chaque relevé horaire."
        )


def _int(value: str) -> int:
    return int(value) if value.isdigit() else _NUMBERS[value]


def _hourly_case(
    case: Capacity, found: dict[str, re.Match[str]], flows: list[int], single: bool
) -> HourlyPlan | None:
    if ("deadline" in found) == ("each" in found):
        return None  # Délai final et contrainte à chaque heure ne sont pas interchangeables.
    horizon = _int(found["deadline"]["hours"]) if "deadline" in found else len(flows) or case.hours
    if not 0 < horizon <= _MAX_HOURS or (flows and horizon != len(flows)):
        return None
    if "initial" in found and found["initial"]["unit"] != case.unit:
        return None
    limit = _int(found["limit"]["size"]) if "limit" in found else None
    if limit == 0 or (single and limit not in (None, 1)):
        return None
    return plan_hours(
        unit=case.unit,
        initial=int(found["initial"]["size"]) if "initial" in found else 0,
        flows=flows or [case.flow] * horizon,
        bases=[
            (case.count - (case.loss if i < case.hours else 0)) * case.rate for i in range(horizon)
        ],
        boost=case.boost,
        price=case.price,
        delay=_int(found["delay"]["hours"]) if "delay" in found else 0,
        limit=1 if single else limit,
        hourly="each" in found,
    )


def capacity_case(query: str) -> Capacity | HourlyPlan | None:
    """Ne calculer que si toutes les données et contraintes sont reconnues."""
    if len(query) > 1600:
        return None
    decomposed = unicodedata.normalize("NFD", query.lower().replace("€", " eur"))
    text = "".join(c for c in decomposed if not unicodedata.combining(c))
    text = " ".join(text.split())
    text = re.sub(r"\b(flux|demande|file initiale|stock initial) *: *", r"\1 ", text)
    text = re.sub(r"\bobjectif *: *", "", text)
    text = re.sub(r", *puis ", " puis ", text)
    found: dict[str, re.Match[str]] = {}
    flows: list[int] = []
    for part in re.split(r"[.,;:!?]| et (?:dispose de |possede )", text):
        part = part.strip()
        if not part or _INSTRUCTION.fullmatch(part):
            continue
        segments = part.split(" puis ")
        first = _FIRST_PHASE.fullmatch(segments[0])
        if first:
            if "flow" in found:
                return None
            found["flow"] = first
            for i, segment in enumerate(segments):
                phase = first if i == 0 else _PHASE.fullmatch(segment)
                if not phase or phase["unit"] != first["unit"]:
                    return None
                duration = _int(phase["hours"])
                if not 0 < duration <= _MAX_HOURS - len(flows):
                    return None
                flows.extend([int(phase["rate"])] * duration)
            continue
        for key, pattern in (
            ("cap", _CAPACITY),
            ("flow", _FLOW),
            ("out", _OUTAGE),
            ("add", _SUPPORT),
            ("initial", _INITIAL),
            ("delay", _DELAY),
            ("limit", _LIMIT),
            ("deadline", _DEADLINE),
            ("each", _EACH),
        ):
            match = pattern.fullmatch(part)
            if match:
                if key in found:
                    return None
                found[key] = match
                break
        else:
            return None
    if not {"cap", "flow", "out", "add"} <= found.keys():
        return None
    cap, flow, out, add = (found[k] for k in ("cap", "flow", "out", "add"))
    if len({m["unit"] for m in (cap, flow, add)}) != 1:
        return None
    if cap["resource"].removesuffix("s") != out["resource"].removesuffix("s"):
        return None
    case = Capacity(
        cap["unit"],
        _int(cap["count"]),
        int(cap["rate"]),
        int(flow["rate"]),
        _int(out["loss"]),
        _int(out["hours"]),
        int(add["rate"]),
        int(add["price"]),
    )
    if case.count > 1 and " chacun" not in cap[0] and " a " not in cap[0]:
        return None  # Débit de groupe ou par ressource ?
    if not 0 < case.loss <= case.count or not case.hours:
        return None
    if flows or len(found) > 4:
        if "deadline" in found and "eviter tout retard" in text:
            return None
        return _hourly_case(case, found, flows, add["offer"] == "un")
    gap = case.flow - (case.count - case.loss) * case.rate
    if (
        gap <= 0
        or case.flow > case.count * case.rate
        or (gap > case.boost and add["offer"] == "un")
    ):
        return None
    return case
