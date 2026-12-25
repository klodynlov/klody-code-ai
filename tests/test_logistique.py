"""Études de capacité horaire, coût minimal et cas à laisser aux modèles."""

import pytest
from agent.logistique import capacity_case

QUAIS = (
    "Deux quais traitent 90 colis par heure chacun, le flux est de 140 colis par heure. "
    "Un quai tombe en panne quatre heures. Un renfort de 60 colis par heure coûte "
    "45 euros par heure entière."
)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (
            QUAIS,
            (
                "normale 180/h",
                "réduite 90/h",
                "déficit 50/h",
                "file de 200",
                "minimum 1 ",
                "capacité 150/h",
                "marge 10/h",
                "180 €",
            ),
        ),
        (
            "Un site doit traiter 290 dossiers par heure et dispose de cinq agents à 70 dossiers par heure. "
            "Deux agents sont absents pendant trois heures. Chaque renfort traite 50 dossiers par heure "
            "et coûte 25 euros par heure entière.",
            ("réduite 210/h", "file de 240", "minimum 2 ", "capacité 310/h", "150 €"),
        ),
        (
            "La demande est de 210 palettes/h. Trois lignes traitent chacune 80 palettes/h. "
            "Une ligne est en panne pendant 3 h. Un renfort de 50 palettes/h coûte 32 €/h.",
            ("réduite 160/h", "file de 150", "marge 0/h", "96 €"),
        ),
        (
            "Flux entrant de 150 commandes/h. 3 postes à 55 commandes/h. "
            "3 postes indisponibles pendant 2 h. Chaque renfort traite 60 commandes/h et coûte 18 €/h.",
            ("réduite 0/h", "file de 300", "minimum 3 ", "marge 30/h", "108 €"),
        ),
    ],
)
def test_bilan(question, expected):
    case = capacity_case(
        f"Sans outil, analyse ce cas fictif. {question} En 5 phrases maximum, évalue les risques, "
        "la capacité et le coût pour éviter tout retard, propose une stratégie de validation chiffrée."
    )
    assert case
    for fragment in expected:
        assert fragment in case.summary()


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        (" chacun", ""),
        ("90", "90,5"),
        ("140", "−140"),
        ("140", "≥140"),
        ("140", "190"),
        ("140", "80"),
        ("60", "40"),
        ("60", "0"),
        ("60 colis", "60 palettes"),
        ("Un quai", "Un agent"),
        ("Un quai", "Trois quais"),
        ("quatre", "zéro"),
        ("quatre heures", "30 minutes"),
        ("45 euros", "45 dollars"),
        ("entière.", "entière. Le flux est de 130 colis par heure."),
        ("entière.", "entière. Analyse le cas avec une pause."),
        ("entière.", "entière. Le renfort arrive après une heure."),
        ("entière.", "entière. Sans outil sauf pour le calcul."),
        ("entière.", "entière. Stock initial de 100 colis."),
        ("entière.", "entière. " + "x" * 1600),
    ],
)
def test_hors_domaine(original, replacement):
    assert capacity_case(QUAIS.replace(original, replacement)) is None
