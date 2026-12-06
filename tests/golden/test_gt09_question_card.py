"""GT-09 (SPEC §11.1): a generated question card follows SPEC §7.1.

This automates the structural half. The judgment half is the reviewer's rubric
(docs/rubrics/question-card.md).
"""

import copy
import json

import pytest

from question_card import check_card, main

GOOD = {
    "questions": [
        {
            "question": "What should the MVP be?",
            "header": "MVP shape",
            "multiSelect": False,
            "options": [
                {"label": "One room end-to-end (Recommended)", "description": "Proves every layer works together"},
                {"label": "Whole-house model + viewer", "description": "Every room mapped; no planning tools yet"},
                {"label": "Taste + ideas first"},
            ],
        },
        {
            "question": "Which must be true before the MVP is done?",
            "header": "MVP done",
            "multiSelect": True,
            "options": [{"label": "Model matches tape ±1 in"}, {"label": "Viewer works on phone"}],
        },
    ]
}


def broken(change):
    card = copy.deepcopy(GOOD)
    change(card)
    return check_card(card)


def test_gt09_good_card_passes():
    assert check_card(GOOD) == []


def test_gt09_cli(tmp_path):
    path = tmp_path / "card.json"
    path.write_text(json.dumps(GOOD))
    assert main([str(path)]) == 0


@pytest.mark.parametrize(
    "change, expected",
    [
        (lambda c: c["questions"].extend(copy.deepcopy(c["questions"][:1]) * 3), "at most 4"),
        (lambda c: c["questions"][0]["options"].reverse(), "must come first"),
        (lambda c: c["questions"][0]["options"][1].update(label="Whole house (Recommended)"), "more than one"),
        (lambda c: c["questions"][0]["options"].append({"label": "Other"}), "always available"),
        (lambda c: c["questions"][0].update(header="Shape of the MVP"), "max 12"),
        (lambda c: c["questions"][0].update(question="Pick the MVP"), "end with '?'"),
        (lambda c: c["questions"][1].update(options=[{"label": "Only one"}]), "use 2-4"),
        (lambda c: c["questions"][1]["options"][0].update(label="This label has far too many words"), "over 5 words"),
        (lambda c: c["questions"][1].pop("multiSelect"), "multiSelect"),
        (lambda c: c.update(questions=[]), "no questions"),
    ],
)
def test_gt09_structural_problems_are_caught(change, expected):
    problems = broken(change)
    assert any(expected in p for p in problems), problems
