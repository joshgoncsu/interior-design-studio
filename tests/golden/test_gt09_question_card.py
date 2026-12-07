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
            "question": "Which add-ons should be priced?",
            "header": "Add-ons",
            "multiSelect": True,
            "options": [
                {"label": "New sink & faucet (Recommended)"},
                {"label": "Tile backsplash (Recommended)"},
                {"label": "Under-cabinet lighting"},
            ],
        },
        {
            "question": "How many above-ground floors does the house have?",
            "header": "Floors",
            "multiSelect": False,
            "fact": True,
            "options": [{"label": "1 story"}, {"label": "2 stories"}, {"label": "3+ stories"}],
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
    path.write_text("{not json")
    assert main([str(path)]) == 2


def q(card, i):
    return card["questions"][i]


@pytest.mark.parametrize(
    "change, expected",
    [
        (lambda c: c["questions"].extend(copy.deepcopy(c["questions"][:2])), "at most 4"),
        (lambda c: q(c, 0)["options"].reverse(), "must come first"),
        (lambda c: q(c, 0)["options"][1].update(label="Whole house (recommended)"), "more than one"),
        (lambda c: q(c, 0)["options"][0].update(label="One room end-to-end"), "need an option marked"),
        (lambda c: q(c, 1)["options"].reverse(), "must come first"),
        (lambda c: q(c, 2)["options"][0].update(label="1 story (Recommended)"), "fact questions carry no"),
        (lambda c: q(c, 0)["options"].append({"label": "Other"}), "always available"),
        (lambda c: q(c, 0)["options"].__setitem__(0, {"label": "Other (Recommended)"}), "always available"),
        (lambda c: q(c, 0).update(header="Shape of the MVP"), "max 12"),
        (lambda c: q(c, 0).update(header="   "), "header is missing"),
        (lambda c: q(c, 0).update(question="Pick the MVP"), "end with '?'"),
        (lambda c: q(c, 2).update(options=[{"label": "Only one"}]), "use 2-4"),
        (lambda c: q(c, 2)["options"][0].update(label="This label has far too many words"), "over 5 words"),
        (lambda c: q(c, 2)["options"][1].update(label="1 story"), "labels repeat"),
        (lambda c: q(c, 2)["options"][0].update(description="x" * 200), "over 160 chars"),
        (lambda c: q(c, 1).pop("multiSelect"), "multiSelect"),
        (lambda c: c.update(questions=[]), "no questions"),
        (lambda c: c["questions"].append("not a question"), "must be an object"),
        (lambda c: q(c, 0).update(options="A or B"), "list of objects"),
        (lambda c: q(c, 0)["options"].append("C"), "list of objects"),
    ],
)
def test_gt09_structural_problems_are_caught(change, expected):
    problems = broken(change)
    assert any(expected in p for p in problems), problems


def test_gt09_non_object_card():
    assert check_card(["not", "a", "card"]) == ["card must be a JSON object with a 'questions' list"]
