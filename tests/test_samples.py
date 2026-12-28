"""Every sample: recognised, same figures as the skill, and valid Open CDR."""
import copy
import json

import pytest
import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from samples import CASES, ROOT, argv, leaves, read

from callmagpie.report import render

BASE = "https://example.invalid/cdr"


def validator(strict):
    """Checks a page of call records against the published schema. Strict also refuses
    fields that the schema does not define, which the schema itself lets through."""
    doc = copy.deepcopy(yaml.safe_load((ROOT / "tests/schema/cdr-schema.yaml").read_text(encoding="utf-8")))
    if strict:
        for s in doc["components"]["schemas"].values():
            if "properties" in s:
                s["additionalProperties"] = False
    registry = Registry().with_resource(BASE, Resource.from_contents(doc, default_specification=DRAFT202012))
    return Draft202012Validator({"$ref": BASE + "#/components/schemas/CallRecordPage"}, registry=registry,
                                format_checker=Draft202012Validator.FORMAT_CHECKER)


def expected(name):
    return json.loads((ROOT / "tests/expected" / f"{name}.json").read_text(encoding="utf-8"))


CONCEALMENT = ("concealmentRatio", "concealedSeconds", "severelyConcealedSeconds")


@pytest.mark.parametrize("name", CASES)
def test_same_figures_as_the_skill(name):
    calls, report = read(name)  # also checks that the format was recognised
    want = expected(name)
    for q in report.get("quality", {}).get("worst", []):  # the skill has no CMR concealment fields (#33)
        for k in CONCEALMENT:
            q.pop(k, None)
    assert leaves(report) == leaves(want["report"])
    assert render(report) == want["text"]
    for r in want["records"]:
        r.pop("answerTimeUnknown", None)  # the one change: not a field of the schema
    for r in calls.records:  # the other changes: the column map names the agent, and CUCM marks forwarded calls;
        r["vendorSpecificFields"] = {k: v for k, v in r["vendorSpecificFields"].items()  # the skill has neither
                                     if not k.endswith((".agentNamed", ".forwarded"))}
        for k in CONCEALMENT:
            (r.get("qos") or {}).pop(k, None)
    assert calls.records == want["records"]


@pytest.mark.parametrize("name", CASES)
def test_command_line_prints_the_skills_report(name, run):
    code, out, _ = run(*argv(name))
    assert (code, out) == (0, expected(name)["text"])


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("name", CASES)
def test_open_cdr_passes_the_schema(name, strict, run):
    code, out, _ = run(*argv(name), "--open-cdr", "-")
    assert code == 0
    page = json.loads(out)
    assert page["pagination"]["totalRecords"] == len(page["data"]) > 0
    assert [f"{list(e.absolute_path)}: {e.message}" for e in validator(strict).iter_errors(page)] == []


def test_schema_check_can_fail():
    """The check above means something: broken records do not pass it."""
    from jsonschema import FormatChecker
    assert "date-time" in FormatChecker().checkers, "install rfc3339-validator (a dev dependency in pyproject.toml)"
    page = {"data": copy.deepcopy(expected("generic")["records"]),
            "pagination": {"page": 1, "pageSize": 5, "totalPages": 1, "totalRecords": 5}}
    page["data"][0]["interactionStartTime"] = "yesterday"
    del page["data"][1]["callId"]
    assert len(list(validator(False).iter_errors(page))) == 2
    page["data"][2]["surprise"] = 1
    assert len(list(validator(True).iter_errors(page))) == 3


@pytest.mark.parametrize("name", CASES)
def test_every_call_has_a_step_view(name, run):
    for r in expected(name)["records"]:
        code, out, _ = run(*argv(name), "--call", r["callId"], "--json")
        assert code == 0
        call = json.loads(out)["call"]
        assert call["steps"]
        times = [s["afterSeconds"] for s in call["steps"] if s["afterSeconds"] is not None]
        assert times and times == sorted(times)
