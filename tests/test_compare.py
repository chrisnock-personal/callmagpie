"""Compare two periods (#11)."""
import json
from datetime import timezone

from samples import argv

from callmagpie import compare, web


def call(day, state="ended", wait=None, mos=None):
    r = {"callId": f"{day}-{state}", "callStartTime": f"2026-12-{day:02d}T10:00:00+00:00",
         "callEndTime": f"2026-12-{day:02d}T10:01:00+00:00", "callDirection": "inbound", "callState": state,
         "participants": [{"role": "caller", "extension": "07700900123"}]}
    if wait is not None:
        r["callSource"] = {"timeInQueueSeconds": wait}
    if mos is not None:
        r["qos"] = {"mosScore": mos}
    return r


def side(*records):
    return compare.figures(list(records), timezone.utc)


def rows(a, b):
    return {r["key"]: (r["a"], r["b"], r["change"]) for r in compare.compare(a, b)["rows"]}


def test_the_same_calls_give_no_change():
    a = side(call(1, wait=30, mos=4.0), call(2, "missed", wait=10))
    for x, y, changed in rows(a, a).values():
        assert changed == ("not known" if x == "not known" else "no change") and x == y


def test_unequal_periods_get_per_day_figures():
    got = rows(side(call(1, "missed"), call(2, "missed")), side(call(1, "missed"), call(4, "missed")))
    assert got["missed"] == ("2", "2", "no change")
    assert got["missedPerDay"] == ("1.0", "0.5", "−50%")


def test_missing_figures_are_not_known_never_zero():
    got = rows(side(call(1, wait=30, mos=4.2)), side(call(1)))
    assert got["mos"] == ("4.2", "not known", "not known")
    assert got["waitSeconds"] == ("30s", "not known", "not known")


def test_command_line(run):
    first = argv("asterisk")
    code, out, _ = run(*first, "--compare", first[0])
    assert code == 0 and "What changed, A to B:" in out and "(no change)" in out
    code, out, _ = run(*first, "--compare", first[0], "--json")
    assert json.loads(out)["comparison"]["a"] == json.loads(out)["comparison"]["b"]
    code, _, err = run(*first, "--compare", first[0], "--open-cdr", "-")
    assert code == 2 and "--compare" in err
    code, _, err = run(*first, "--compare", first[0], "--open-hours", "Mon-Fri 09:00-17:00")
    assert code == 2 and "--open-hours" in err


def test_the_page_names_the_file_that_cannot_be_read(run):
    data = {"calls": open(argv("asterisk")[0], "rb").read(), "callsB": b"a,b\nx,y\n"}
    try:
        web.compare_step(web.clean({"step": "compare"}), data)
    except web.Problem as e:
        assert str(e).startswith("Period B: ")
    else:
        raise AssertionError("an unknown file was accepted")
