"""Plan de renforts entiers, à tarif constant, révisable à chaque heure."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Hour:
    arrivals: int
    base: int
    staff: int
    done: int
    queue: int
    unassisted: int


@dataclass(frozen=True)
class HourlyPlan:
    unit: str
    initial: int
    boost: int
    price: int
    hourly: bool
    rows: tuple[Hour, ...]

    @property
    def feasible(self) -> bool:
        checks = self.rows if self.hourly else self.rows[-1:]
        return all(row.queue == 0 for row in checks)

    def briefing(self) -> str:
        """Confier la recommandation à Qwen sans lui faire recalculer le planning."""
        risk = (
            "Si le débit réel est inférieur au débit prévu, la file risque de dépasser la prévision."
            if self.feasible
            else "Le planning ne suffit pas pour respecter l’objectif, il faut signaler le retard prévu au responsable."
        )
        return (
            f"{self.table()}\n\n"
            "Ce tableau prévisionnel sera affiché automatiquement. Rédige uniquement une consigne "
            "de suivi pour le responsable de site en deux phrases courtes, sans titre. "
            f"{risk} À chaque fin d’heure, comparer le volume de {self.unit} traité et la file réelle "
            "aux valeurs du tableau, puis signaler tout écart. Garde le planning inchangé. "
            "Aucun relevé réel n’est attendu pour cet exercice."
        )

    def summary(self) -> str:
        goal = "file nulle à chaque relevé" if self.hourly else "file nulle au dernier relevé"
        status = (
            "Objectif possible, coût minimal"
            if self.feasible
            else (
                "Objectif impossible, aucun coût réalisable. Coût du plan de réduction de la file"
            )
        )
        staff = sum(row.staff for row in self.rows)
        return (
            f"Objectif {goal}. File initiale {self.initial} {self.unit}. "
            f"{status} {staff} h de renfort × {self.price} €/h = {staff * self.price} €. "
            f"Par heure depuis H1, arrivées {[r.arrivals for r in self.rows]}, "
            f"capacité de base {[r.base for r in self.rows]}, "
            f"capacité renforcée {[r.base + r.staff * self.boost for r in self.rows]}, "
            f"renforts de {self.boost}/h {[r.staff for r in self.rows]}, "
            f"volume traité {[r.done for r in self.rows]}, "
            f"capacité inutilisée {[r.base + r.staff * self.boost - r.done for r in self.rows]}, "
            f"file après service {[r.queue for r in self.rows]}, "
            f"file sans renfort {[r.unassisted for r in self.rows]}. "
            f"Contrôle sur {len(self.rows)} h, volume initial et entrant "
            f"{self.initial + sum(r.arrivals for r in self.rows)} = "
            f"{sum(r.done for r in self.rows)} traités + {self.rows[-1].queue} en attente."
        )

    def table(self) -> str:
        lines = [
            f"**Plan horaire · {self.unit} · file initiale de {self.initial}**",
            "",
            "| Heure | Arrivées | Capacité de base | Renforts | Capacité totale | Traités | File | File sans renfort |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for i, row in enumerate(self.rows, 1):
            lines.append(
                f"| H{i} | {row.arrivals} | {row.base} | {row.staff} | "
                f"{row.base + row.staff * self.boost} | {row.done} | {row.queue} | {row.unassisted} |"
            )
        hours = sum(row.staff for row in self.rows)
        label = "Coût minimal" if self.feasible else "Objectif impossible · coût du plan de secours"
        arrivals = sum(row.arrivals for row in self.rows)
        done = sum(row.done for row in self.rows)
        lines.extend(
            [
                "",
                f"**{label}** · {hours} h × {self.price} €/h = **{hours * self.price} €**",
                "",
                f"**Bilan** · {self.initial} en attente au départ + {arrivals} arrivées "
                f"= {done} traités + {self.rows[-1].queue} en attente à la fin",
            ]
        )
        return "\n".join(lines)


def _deadline_staff(gaps: list[int], limits: list[int], boost: int) -> list[int]:
    """Minimiser la file finale puis le coût, en intervenant au plus tôt à coût égal."""
    # Une capacité inutilisée ne se stocke pas. La file finale est le maximum
    # de zéro et des déficits cumulés sur chaque suffixe, file initiale incluse en H1.
    target = 0
    for gap, limit in zip(gaps, limits, strict=True):
        target = max(0, target + gap - limit * boost)

    # Chaque suffixe doit donc recevoir au moins ceil((déficit - cible)/débit)
    # heures de renfort. Garder la contrainte la plus forte de la fin de période.
    required = [0] * (len(gaps) + 1)
    net = -target
    for i in reversed(range(len(gaps))):
        net += gaps[i]
        required[i] = max(required[i + 1], (net + boost - 1) // boost)

    remaining = required[0]
    staff = []
    for i, limit in enumerate(limits):
        use = min(limit, remaining - required[i + 1])
        staff.append(use)
        remaining -= use
    return staff


def plan_hours(
    *,
    unit: str,
    initial: int,
    flows: list[int],
    bases: list[int],
    boost: int,
    price: int,
    delay: int,
    limit: int | None,
    hourly: bool,
) -> HourlyPlan:
    """Entrées validées en heures entières. Pas de report de capacité inutilisée."""
    gaps = [flow - base for flow, base in zip(flows, bases, strict=True)]
    gaps[0] += initial
    maximum = limit if limit is not None else (initial + sum(flows) + boost - 1) // boost
    limits = [0 if i < delay else maximum for i in range(len(flows))]
    staff = [] if hourly else _deadline_staff(gaps, limits, boost)
    queue = unassisted = initial
    rows = []
    for i, (flow, base) in enumerate(zip(flows, bases, strict=True)):
        pending = queue + flow
        if hourly:
            # La file doit être vide à chaque relevé, même si le débit remonte ensuite.
            needed = (max(0, pending - base) + boost - 1) // boost
            staff.append(min(limits[i], needed))
        done = min(pending, base + staff[i] * boost)
        queue = pending - done
        unassisted = max(0, unassisted + flow - base)
        rows.append(Hour(flow, base, staff[i], done, queue, unassisted))
    return HourlyPlan(unit, initial, boost, price, hourly, tuple(rows))
