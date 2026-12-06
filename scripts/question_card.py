#!/usr/bin/env python3
"""Structural check for question cards (SPEC §7.1, GT-09).

A question card is what the orchestrator shows the owner: up to 4 multiple-choice
questions. This script checks the parts a machine can check. The judgment parts
(needed, not already known, self-contained) are covered by
docs/rubrics/question-card.md and the reviewer agent.

Card format (JSON). `fact` is ours: mark questions about facts (e.g. "How many
floors?"), which carry no recommendation. Strip it before sending the card.

  {"questions": [{"question": "...?", "header": "Short", "multiSelect": false, "fact": false,
                  "options": [{"label": "Pick me (Recommended)", "description": "..."}, ...]}]}

Recommendation rules:
  * decision, single-select: exactly one option marked "(Recommended)", and it comes first
  * decision, multi-select: one or more marked, all at the top
  * fact question: none marked

Usage:
  python scripts/question_card.py card.json
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MAX_QUESTIONS = 4
MIN_OPTIONS, MAX_OPTIONS = 2, 4
MAX_HEADER = 12
MAX_LABEL_WORDS = 5
MAX_DESCRIPTION = 160
RECOMMENDED = re.compile(r"\(\s*recommended\s*\)", re.IGNORECASE)


def _strip_rec(label: str) -> str:
    return RECOMMENDED.sub("", label).strip()


def check_card(card: object) -> list[str]:
    """Return a list of problems; empty means the card's structure is fine."""
    if not isinstance(card, dict):
        return ["card must be a JSON object with a 'questions' list"]
    questions = card.get("questions")
    if not isinstance(questions, list) or not questions:
        return ["card has no questions"]
    problems: list[str] = []
    if len(questions) > MAX_QUESTIONS:
        problems.append(f"{len(questions)} questions; at most {MAX_QUESTIONS} per card")

    seen_questions: set[str] = set()
    for qi, q in enumerate(questions, 1):
        where = f"Q{qi}"
        if not isinstance(q, dict):
            problems.append(f"{where}: must be an object")
            continue
        text = str(q.get("question", "")).strip()
        if not text:
            problems.append(f"{where}: question text is empty")
        elif not text.endswith("?"):
            problems.append(f"{where}: question should end with '?'")
        if text and text in seen_questions:
            problems.append(f"{where}: duplicate question")
        seen_questions.add(text)

        header = str(q.get("header", "")).strip()
        if not header:
            problems.append(f"{where}: header is missing")
        elif len(header) > MAX_HEADER:
            problems.append(f"{where}: header '{header}' is {len(header)} chars; max {MAX_HEADER}")

        multi = q.get("multiSelect")
        if not isinstance(multi, bool):
            problems.append(f"{where}: multiSelect must be true or false")
        fact = q.get("fact", False) is True

        options = q.get("options")
        if not isinstance(options, list) or not all(isinstance(o, dict) for o in options):
            problems.append(f"{where}: options must be a list of objects")
            continue
        if not (MIN_OPTIONS <= len(options) <= MAX_OPTIONS):
            problems.append(f"{where}: {len(options)} options; use {MIN_OPTIONS}-{MAX_OPTIONS}")
        labels = [str(o.get("label", "")).strip() for o in options]
        bare = [_strip_rec(label).lower() for label in labels]
        if len(set(bare)) != len(bare):
            problems.append(f"{where}: option labels repeat")

        rec_at = [i for i, label in enumerate(labels) if RECOMMENDED.search(label)]
        if fact and rec_at:
            problems.append(f"{where}: fact questions carry no (Recommended) option")
        elif not fact:
            if not rec_at:
                problems.append(f"{where}: decision questions need an option marked (Recommended); "
                                "mark the question as a fact question if it has no right answer to recommend")
            elif multi is True:
                if rec_at != list(range(len(rec_at))):
                    problems.append(f"{where}: (Recommended) options must come first")
            else:
                if len(rec_at) > 1:
                    problems.append(f"{where}: more than one option is marked (Recommended)")
                elif rec_at[0] != 0:
                    problems.append(f"{where}: the (Recommended) option must come first")

        for oi, (label, opt) in enumerate(zip(labels, options), 1):
            if not label:
                problems.append(f"{where}.{oi}: label is empty")
                continue
            if _strip_rec(label).lower().rstrip(".") in {"other", "other (please specify)", "something else"}:
                problems.append(f"{where}.{oi}: don't add 'Other'; it is always available")
            if len(_strip_rec(label).split()) > MAX_LABEL_WORDS:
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
    try:
        card = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR QCARD: cannot read card ({exc.__class__.__name__})", file=sys.stderr)
        return 2
    problems = check_card(card)
    for p in problems:
        print(f"WARN QCARD: {p}")
    print(f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
