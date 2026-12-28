"""Missed callers never called back (#13)."""
from datetime import timezone

from callmagpie import web
from callmagpie.report import not_called_back, number_key


def call(day, direction, number, state="missed", minute=0):
    role = "callee" if direction == "outbound" else "caller"
    return {"callStartTime": f"2026-12-{day:02d}T10:{minute:02d}:00+00:00", "callDirection": direction,
            "callState": state, "participants": [{"role": role, "extension": number}]}


def listed(records, key="callers"):
    return [(c["caller"], c["missed"]) for c in not_called_back(records, timezone.utc, str)[key]]


def test_the_same_number_written_differently():
    assert number_key("+44 7700 900123") == number_key("07700 900123") == number_key("9-07700900123")
    assert number_key("201") == "201" and number_key("alice") == "alice"
    assert number_key("anonymous") is None and number_key(None) is None


def test_who_counts_as_called_back():
    records = [
        call(1, "inbound", "07700900001"), call(1, "outbound", "+447700900001", "ended", 5),  # phoned
        call(1, "inbound", "07700900002"), call(2, "inbound", "07700900002", "ended"),       # got through
        call(1, "inbound", "07700900003"), call(2, "outbound", "07700900003", "missed"),     # tried
        call(1, "outbound", "07700900004", "ended"), call(2, "inbound", "07700900004", "abandoned"),  # before
        call(1, "inbound", "07700900005"), call(2, "outbound", "07700900005", "ended"),
        call(3, "inbound", "07700900005"), call(4, "inbound", "07700900005"),                # missed again
    ]
    got = not_called_back(records, timezone.utc, str)
    assert [(c["caller"], c["missed"]) for c in got["callers"]] == [("07700900005", 2), ("07700900004", 1)]
    assert got["callers"][0]["first"].startswith("2026-12-03") and got["callers"][0]["last"].startswith("2026-12-04")


def test_withheld_numbers_are_counted_apart():
    got = not_called_back([call(1, "inbound", "anonymous"), call(2, "inbound", None)], timezone.utc, str)
    assert got["callers"] == [] and got["withheld"] == 2


def test_last_seven_days_of_the_file():
    records = [call(1, "inbound", "07700900001"), call(2, "inbound", "07700900002"),
               call(20, "inbound", "07700900002")]
    assert listed(records) == [("07700900002", 2), ("07700900001", 1)]
    assert listed(records, "recent") == [("07700900002", 1)]
    assert not_called_back(records, timezone.utc, str)["longerThanRecent"]


def test_csv_does_not_hand_formulas_to_a_spreadsheet():
    rows = [{"caller": c, "missed": 1, "first": "a", "last": "b"} for c in ("=1+1", "+44 7700 900123", "@x")]
    lines = web.callbacks_csv(rows).decode("utf-8-sig").splitlines()
    assert [line.split(",")[0] for line in lines[1:]] == ["'=1+1", "+44 7700 900123", "'@x"]
