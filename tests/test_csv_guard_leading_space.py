"""The spreadsheet guard also covers values that start with spaces before a formula character (#41)."""
import csv
import io

import pytest

from callmagpie import web


def guarded(caller):
    rows = [{"caller": caller, "missed": 1, "first": "2026-01-01", "last": "2026-01-02"}]
    text = web.callbacks_csv(rows).decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))[1][0]


@pytest.mark.parametrize("value", [
    "=SUM(1,1)", "+cmd", "-2+3", "@SUM(A1)", "\tcmd",
    " =SUM(1,1)", "  +cmd", " -2+3", "   @SUM(A1)", " \t=cmd",
])
def test_formula_starts_are_neutralised_even_after_spaces(value):
    assert guarded(value) == "'" + value


@pytest.mark.parametrize("value", ["+1 (555) 010-2030", "+44 20 7946 0958", "Jane Doe", "  Jane Doe", ""])
def test_phone_numbers_and_plain_names_are_left_as_they_are(value):
    assert guarded(value) == value
