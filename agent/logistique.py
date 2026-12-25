"""Bilan horaire exact pour les études de capacité à flux constant."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_NUMBERS = {
    word: n
    for n, word in enumerate(
        ["zero", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze"]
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
    rf"(?:(?:pendant|durant|pour) )?(?P<hours>{_NUMBER}) (?:heures?|h)"
)
_SUPPORT = re.compile(
    rf"(?P<offer>un|chaque) renfort (?:de|traite|apporte|a) {_RATE} "
    rf"(?:et )?coute (?P<price>[1-9][0-9]{{0,5}}) ?(?:euros?|eur){_HOUR}(?: entiere)?"
)


# Une contrainte supplémentaire, même sans chiffres, invalide le raccourci.
_TOPIC = (
    r"(?:les risques|la capacite|le cout(?: minimal)?|les contraintes|les dependances|"
    r"la marge|le deficit|le nombre de renforts)(?: pour eviter tout retard)?"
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


def capacity_case(query: str) -> Capacity | None:
    """Reconnaître quatre données complètes et cohérentes, sinon ne rien déduire."""
    if len(query) > 1600:
        return None
    # Garder les opérateurs et signes tels que ≥ ou − lors du retrait des accents.
    decomposed = unicodedata.normalize("NFD", query.lower().replace("€", " eur"))
    text = "".join(c for c in decomposed if not unicodedata.combining(c))
    text = " ".join(text.split())
    found: dict[str, re.Match[str]] = {}
    for part in re.split(r"[.,;:!?]| et (?:dispose de |possede )", text):
        part = part.strip()
        if not part:
            continue
        for key, pattern in (
            ("cap", _CAPACITY),
            ("flow", _FLOW),
            ("out", _OUTAGE),
            ("add", _SUPPORT),
        ):
            match = pattern.fullmatch(part)
            if match:
                if key in found:
                    return None
                found[key] = match
                break
        else:
            if not _INSTRUCTION.fullmatch(part):
                return None
    if len(found) != 4:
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
    gap = case.flow - (case.count - case.loss) * case.rate
    if (
        not 0 < case.loss <= case.count
        or not case.hours
        or gap <= 0
        or case.flow > case.count * case.rate
        or (gap > case.boost and add["offer"] == "un")
    ):
        return None
    return case
