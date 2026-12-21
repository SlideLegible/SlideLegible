"""Reports always match the published JSON Schema, and filters only narrow findings."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable

import decks
import jsonschema
import pytest
from slidelegible.api import REPORT_SCHEMA_VERSION, analyze_presentation, report_schema
from slidelegible.errors import InvalidInput
from slidelegible.policy import get_policy

DECKS: list[Callable[[], bytes]] = [
    decks.deck_basic,
    decks.deck_gradients,
    decks.deck_image,
    decks.deck_table,
    decks.deck_misc,
    decks.deck_group,
    decks.demo_deck,
]
VALIDATOR = jsonschema.Draft202012Validator(report_schema())


def test_schema_is_valid_and_versioned() -> None:
    jsonschema.Draft202012Validator.check_schema(report_schema())
    assert report_schema()["properties"]["schema_version"] == {"const": REPORT_SCHEMA_VERSION}  # type: ignore[index]


@pytest.mark.parametrize("build", DECKS, ids=lambda f: f.__name__)
@pytest.mark.parametrize("policy", ["comfortable", "projector", "strict_aaa"])
def test_reports_match_the_schema(build: Callable[[], bytes], policy: str) -> None:
    result = analyze_presentation(build(), "t.pptx", get_policy(policy, soften=True))
    report = json.loads(json.dumps(result.report()))  # what clients actually receive
    VALIDATOR.validate(report)


def test_schema_rejects_an_unannounced_field() -> None:
    report = json.loads(
        json.dumps(
            analyze_presentation(decks.demo_deck(), "t.pptx", get_policy("comfortable")).report()
        )
    )
    changed = copy.deepcopy(report)
    changed["findings"][0]["run"]["new_field"] = 1
    assert not VALIDATOR.is_valid(changed)
    changed = copy.deepcopy(report)
    del changed["summary"]["fail"]
    assert not VALIDATOR.is_valid(changed)


def test_filters() -> None:
    result = analyze_presentation(decks.demo_deck(), "t.pptx", get_policy("comfortable"))
    full = result.report()
    fails = result.report(statuses=["fail"])
    assert {f["status"] for f in fails["findings"]} == {"fail"}  # type: ignore[attr-defined, index]
    assert fails["summary"] == full["summary"] and fails["plan"] == full["plan"]
    slide2 = result.report(slides=[2])
    assert {f["run"]["slide"] for f in slide2["findings"]} == {2}  # type: ignore[attr-defined, index]
    VALIDATOR.validate(json.loads(json.dumps(slide2)))
    assert result.select_findings([99]) == []
    assert len(result.select_findings()) == len(result.findings)
    with pytest.raises(InvalidInput):
        result.select_findings(statuses=["nope"])
