#!/usr/bin/env python3
"""Structural check for question cards (SPEC §7.1, GT-09).

A question card is what the orchestrator shows the owner: up to 4 multiple-choice
questions. This script checks the parts a machine can check. The judgment parts
(self-contained, doesn't re-ask known facts, sensible recommendation) are covered by
docs/rubrics/question-card.md and the reviewer agent.

Card format (JSON):
  {"questions": [{"question": "...?", "header": "Short", "multiSelect": false,
                  "options": [{"label": "Pick me (Recommended)", "description": "..."}, ...]}]}

Usage:
  python scripts/question_card.py card.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MAX_QUESTIONS = 4
MIN_OPTIONS, MAX_OPTIONS = 2, 4
MAX_HEADER = 12
MAX_LABEL_WORDS = 5
MAX_DESCRIPTION = 160
RECOMMENDED = "(Recommended)"


def _label_words(label: str) -> int:
    return len(label.replace(RECOMMENDED, "").split())


def check_card(card: dict) -> list[str]:
    """Return a list of problems; empty means the card's structure is fine."""
    problems: list[str] = []
    questions = card.get("questions")
    if not isinstance(questions, list) or not questions:
        return ["card has no questions"]
    if len(questions) > MAX_QUESTIONS:
        problems.append(f"{len(questions)} questions; at most {MAX_QUESTIONS} per card")

    seen_questions: set[str] = set()
    for qi, q in enumerate(questions, 1):
        where = f"Q{qi}"
        text = str(q.get("question", "")).strip()
        if not text:
            problems.append(f"{where}: question text is empty")
        elif not text.endswith("?"):
            problems.append(f"{where}: question should end with '?'")
        if text in seen_questions:
            problems.append(f"{where}: duplicate question")
        seen_questions.add(text)

        header = str(q.get("header", ""))
        if not header:
            problems.append(f"{where}: header is missing")
        elif len(header) > MAX_HEADER:
            problems.append(f"{where}: header '{header}' is {len(header)} chars; max {MAX_HEADER}")

        if not isinstance(q.get("multiSelect"), bool):
            problems.append(f"{where}: multiSelect must be true or false")

        options = q.get("options") or []
        if not (MIN_OPTIONS <= len(options) <= MAX_OPTIONS):
            problems.append(f"{where}: {len(options)} options; use {MIN_OPTIONS}-{MAX_OPTIONS}")
        labels = [str(o.get("label", "")).strip() for o in options]
        if len(set(labels)) != len(labels):
            problems.append(f"{where}: option labels repeat")
        recommended_at = [i for i, label in enumerate(labels) if RECOMMENDED in label]
        if len(recommended_at) > 1:
            problems.append(f"{where}: more than one option is marked {RECOMMENDED}")
        elif recommended_at and recommended_at[0] != 0:
            problems.append(f"{where}: the {RECOMMENDED} option must come first")
        for oi, (label, opt) in enumerate(zip(labels, options), 1):
            if not label:
                problems.append(f"{where}.{oi}: label is empty")
                continue
            if label.lower().rstrip(".") in {"other", "other (please specify)"}:
                problems.append(f"{where}.{oi}: don't add 'Other'; it is always available")
            if _label_words(label) > MAX_LABEL_WORDS:
                problems.append(f"{where}.{oi}: label '{label}' is over {MAX_LABEL_WORDS} words")
            desc = opt.get("description")
            if desc is not None and len(str(desc)) > MAX_DESCRIPTION:
                problems.append(f"{where}.{oi}: description is over {MAX_DESCRIPTION} chars")
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: question_card.py CARD.json", file=sys.stderr)
        return 2
    problems = check_card(json.loads(Path(args[0]).read_text(encoding="utf-8")))
    for p in problems:
        print(f"WARN QCARD: {p}")
    print(f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
