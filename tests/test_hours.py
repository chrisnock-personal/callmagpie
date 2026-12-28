"""Missed calls split by opening hours (#12)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from samples import argv

from callmagpie import hours

LONDON = ZoneInfo("Europe/London")


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=LONDON)


def call(when, state="missed", direction="inbound"):
    return {"callStartTime": when, "callDirection": direction, "callState": state}


def test_edges_weekend_and_overnight():
    week = hours.parse("Mon-Fri 09:00-17:30, Sat 22:00-02:00")
    assert hours.is_open(week, at("2026-12-21T09:00"))       # Monday, at opening
    assert not hours.is_open(week, at("2026-12-21T08:59"))
    assert not hours.is_open(week, at("2026-12-21T17:30"))   # at closing
    assert not hours.is_open(week, at("2026-12-20T12:00"))   # Sunday
    assert hours.is_open(week, at("2026-12-26T23:00"))       # Saturday night
    assert hours.is_open(week, at("2026-12-27T01:59"))       # and on into Sunday
    assert not hours.is_open(week, at("2026-12-26T01:00"))
    assert hours.words(week) == ["Mon–Fri 09:00–17:30", "Sat 22:00–02:00", "Sun closed"]


def test_split_uses_the_local_time_across_a_clock_change():
    records = [call("2026-03-27T08:30:00+00:00"), call("2026-03-30T08:30:00+00:00"),     # 08:30, then 09:30 local
               call("2026-03-28T10:00:00+00:00", "abandoned"), call("2026-03-30T09:00:00+00:00", "ended"),
               call("2026-03-30T09:00:00+00:00", direction="outbound")]
    got = hours.split(records, LONDON, hours.parse("Mon-Fri 09:00-17:00"))
    assert (got["inHours"], got["outOfHours"], got["outOfHoursPercent"]) == (1, 2, 67)
    assert got["byDay"] == [{"day": "Mon", "inHours": 1, "outOfHours": 0}, {"day": "Fri", "inHours": 0, "outOfHours": 1},
                            {"day": "Sat", "inHours": None, "outOfHours": 1}]


@pytest.mark.parametrize("text", ["9-5", "Mon 09:00", "Funday 09:00-10:00", "Mon 25:00-26:00", "Mon 09:00-09:00"])
def test_bad_hours_are_refused(text):
    with pytest.raises(ValueError, match="opening hours"):
        hours.parse(text)


def test_command_line(run):
    assert hours.parse("  ") is None
    code, out, _ = run(*argv("asterisk"), "--open-hours", "Mon-Fri 09:00-17:00")
    assert code == 0 and "Missed incoming calls:" in out and "Opening hours: Mon–Fri 09:00–17:00, Sat–Sun closed" in out
    code, out, _ = run(*argv("asterisk"), "--open-hours", "Mon-Fri 09:00-17:00", "--json")
    assert "inHours" in json.loads(out)["report"]["openingHours"]
    code, _, err = run(*argv("asterisk"), "--open-hours", "nine to five")
    assert code == 2 and "opening hours" in err
