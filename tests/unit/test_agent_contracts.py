"""Agent output contracts (SPEC §9): every agent's documented example validates against
its output schema, and the schemas reject the mistakes they exist to catch."""

import copy
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = sorted((ROOT / "schema").rglob("*.schema.json"))
AGENTS_WITH_SCHEMAS = ["photo-extractor", "doc-extractor", "reviewer", "layout-drafter"]


def validator(agent: str) -> Draft202012Validator:
    loaded = [json.loads(p.read_text()) for p in SCHEMAS]
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in loaded)
    schema = json.loads((ROOT / f"schema/agents/{agent}.output.schema.json").read_text())
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def example(agent: str) -> dict:
    text = (ROOT / f"agents/{agent}.md").read_text()
    block = re.search(r"```json\n(.*?)\n```", text, re.DOTALL)
    assert block, f"agents/{agent}.md has no JSON example"
    return json.loads(block.group(1))


@pytest.mark.parametrize("agent", AGENTS_WITH_SCHEMAS)
def test_documented_example_matches_schema(agent):
    errors = [e.message for e in validator(agent).iter_errors(example(agent))]
    assert errors == []


@pytest.mark.parametrize("agent", AGENTS_WITH_SCHEMAS)
def test_agent_doc_names_its_schema(agent):
    assert f"schema/agents/{agent}.output.schema.json" in (ROOT / f"agents/{agent}.md").read_text()


def test_photo_dimensions_must_be_low_confidence():
    out = copy.deepcopy(example("photo-extractor"))
    out["items"][0]["conf"] = "M"
    assert not validator("photo-extractor").is_valid(out)


def test_doc_facts_need_page_date_and_unit():
    v = validator("doc-extractor")
    for field in ("page", "doc_date", "unit"):
        out = copy.deepcopy(example("doc-extractor"))
        del out["facts"][0][field]
        assert not v.is_valid(out), field


def test_reviewer_verdict_is_constrained():
    out = copy.deepcopy(example("reviewer"))
    out["verdict"] = "looks fine"
    assert not validator("reviewer").is_valid(out)
