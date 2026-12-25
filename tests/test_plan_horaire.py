"""Plan de charge, contraintes de service et conservation des volumes."""

from itertools import product
from random import Random
from unittest.mock import Mock

import pytest
from agent.logistique import capacity_case
from agent.plan_horaire import HourlyPlan, plan_hours
from agent.router import standalone_analysis
from api.server import review_answer

RETARD = (
    "Trois quais traitent chacun 80 colis/h. Le flux est de 210 colis/h. "
    "Un quai tombe en panne pendant 4 h. File initiale de 40 colis. "
    "Chaque renfort traite 50 colis/h et coûte 35 €/h. "
    "Les renforts sont disponibles après 1 h. Maximum 2 renforts par heure. "
    "Objectif : file nulle à la fin des 4 h."
)
POINTE = (
    "5 agents à 60 dossiers/h. Deux agents sont absents pendant 3 h. "
    "Flux : 250 dossiers/h pendant 2 h, puis 210 dossiers/h pendant 2 h puis 280 dossiers/h pendant 1 h. "
    "Chaque renfort traite 40 dossiers/h et coûte 25 €/h. Objectif : aucune attente à chaque heure."
)


def parse(text):
    case = capacity_case(text)
    assert isinstance(case, HourlyPlan)
    return case


def test_retard_et_cout():
    plan = parse(RETARD)
    assert plan.feasible
    assert [r.staff for r in plan.rows] == [0, 2, 2, 1]
    assert [r.queue for r in plan.rows] == [90, 40, 0, 0]
    assert [r.unassisted for r in plan.rows] == [90, 140, 190, 240]
    assert sum(r.done for r in plan.rows) == 880
    assert "175 €" in plan.table()
    hourly = parse(RETARD.replace("à la fin des 4 h", "à chaque heure"))
    assert not hourly.feasible and hourly.rows[-1].queue == 0


def test_pointe_et_reprise():
    plan = parse(POINTE)
    assert [r.base for r in plan.rows] == [180, 180, 180, 300, 300]
    assert [r.staff for r in plan.rows] == [2, 2, 1, 0, 0]
    assert all(r.queue == 0 for r in plan.rows)
    assert "125 €" in plan.summary()
    assert "capacité inutilisée [10, 10, 10, 90, 20]" in plan.summary()
    relaxed = parse(POINTE.replace("aucune attente à chaque heure", "file nulle après 5 heures"))
    assert relaxed.feasible
    assert sum(r.staff for r in relaxed.rows) == 2
    assert relaxed.rows[2].queue > 0


def test_irrealisable_et_secours():
    plan = parse(RETARD.replace("Maximum 2", "Maximum 1"))
    assert not plan.feasible
    assert plan.rows[-1].queue == 90
    assert "Objectif impossible" in plan.table()
    assert "Coût minimal" not in plan.table()
    assert "105 €" in plan.summary()


def test_ne_pas_transferer_une_capacite_inutilisee():
    plan = plan_hours(
        unit="colis",
        initial=0,
        flows=[10, 10, 200],
        bases=[100] * 3,
        boost=50,
        price=10,
        delay=0,
        limit=1,
        hourly=False,
    )
    assert [r.staff for r in plan.rows] == [0, 0, 1]
    assert plan.rows[-1].queue == 50
    assert not plan.feasible


@pytest.mark.parametrize(
    "text",
    [
        RETARD.replace("40 colis", "40 palettes"),
        RETARD.replace("après 1 h", "après 30 minutes"),
        RETARD.replace("fin des 4", "fin des 25"),
        RETARD.replace("Chaque renfort", "Un renfort"),
        RETARD + " File initiale de 10 colis.",
        RETARD + " Pause obligatoire.",
        RETARD + " Aucune attente à chaque heure.",
        RETARD + " Évalue le coût pour éviter tout retard.",
        RETARD.split("Objectif")[0],
        POINTE.replace("210 dossiers", "210 colis"),
        POINTE.replace("2 h,", "999999 h,"),
        POINTE.replace("2 h,", "zéro h,"),
        POINTE.replace("aucune attente à chaque heure", "file nulle à la fin des 3 h"),
        POINTE + " Le flux est de 100 dossiers/h.",
        POINTE + " Les renforts travaillent par blocs de deux heures.",
    ],
)
def test_repli_si_doute(text):
    assert capacity_case(text) is None


def test_plan_visible_si_nano_indisponible():
    orch = Mock()
    orch.hourly_plan = parse(RETARD)
    orch.memory.messages = [{"role": "assistant", "content": "Brouillon"}]
    orch.llm.stream_chat.side_effect = ValueError()
    review_answer(orch, RETARD)
    assert "175 €" in orch.memory.messages[-1]["content"]
    assert "Vérification par Mistral" not in orch.memory.messages[-1]["content"]
    orch.memory.save.assert_called_once()


def test_optimum_par_enumeration():
    rng = Random(42)
    for _ in range(500):
        n = rng.randint(1, 5)
        flows = [rng.randrange(20) for _ in range(n)]
        bases = [rng.randrange(20) for _ in range(n)]
        initial, boost = rng.randrange(20), rng.randint(1, 10)
        delay, limit = rng.randrange(n + 1), rng.randint(1, 3)
        plan = plan_hours(
            unit="colis",
            initial=initial,
            flows=flows,
            bases=bases,
            boost=boost,
            price=1,
            delay=delay,
            limit=limit,
            hourly=False,
        )
        best = (float("inf"), float("inf"))
        for counts in product(range(limit + 1), repeat=n - delay):
            waiting = initial
            for i, count in enumerate((0,) * delay + counts):
                waiting = max(0, waiting + flows[i] - bases[i] - count * boost)
            best = min(best, (waiting, sum(counts)))
        assert (plan.rows[-1].queue, sum(r.staff for r in plan.rows)) == best
        assert all(r.staff <= (0 if i < delay else limit) for i, r in enumerate(plan.rows))
        assert initial + sum(flows) == sum(r.done for r in plan.rows) + plan.rows[-1].queue


def test_analyse_autonome_avec_objectif():
    question = RETARD + " Calcule le coût minimal."
    assert standalone_analysis("Sans outil, " + question)
    assert not standalone_analysis(question)
    assert not standalone_analysis("Sans outil, " + question + " Lis le fichier de suivi.")
    assert not standalone_analysis("Sans outil, " + RETARD)


def test_conseils_issus_du_plan_sans_chiffres_inventes():
    plan = parse(RETARD)
    assert "début de H2" in plan.advice("renfort")
    assert "volume traité" in plan.advice("DEBIT")
    assert "90 colis à H1" in plan.advice("FILE")
    assert plan.advice("270 colis en retard") == plan.advice("FILE")
    assert "impossible" in parse(RETARD.replace("Maximum 2", "Maximum 1")).advice("DEBIT")
