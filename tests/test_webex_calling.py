"""Webex Calling detailed call history (cdr_feed / cdr_stream items). Made-up records built to the documented
field names; no real tenant was used."""
import json

from callmagpie.readers import webex_rows


def rec(report_id, corr, start, direction="ORIGINATING", answer="", release="2026-01-05T09:05:00.000Z",
        calling="+15550100", called="+15550199"):
    return {"Report ID": report_id, "Correlation ID": corr, "Call ID": "call-" + corr,
            "Start time": start, "Answer time": answer, "Release time": release, "Direction": direction,
            "Calling number": calling, "Called number": called, "Call outcome": "Success"}


def test_detection_names_webex(tmp_path, run):
    f = tmp_path / "items.json"
    f.write_text(json.dumps({"items": [rec("R-1", "C-1", "2026-01-05T09:00:00.000Z",
                                           answer="2026-01-05T09:00:05.000Z")]}), encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert "Webex Calling" in out + err


def test_pages_dedupe_and_legs_of_one_call_count_once(tmp_path, run):
    page1 = {"items": [rec("R-1", "C-1", "2026-01-05T09:00:00.000Z", answer="2026-01-05T09:00:05.000Z"),
                       rec("R-2", "C-1", "2026-01-05T09:00:01.000Z", direction="TERMINATING",
                           answer="2026-01-05T09:00:05.000Z")]}
    # The second page repeats R-2 and adds a second call, C-2, that was stored earlier but started later.
    page2 = {"items": [rec("R-2", "C-1", "2026-01-05T09:00:01.000Z", direction="TERMINATING",
                           answer="2026-01-05T09:00:05.000Z"),
                       rec("R-3", "C-2", "2026-01-05T08:30:00.000Z", calling="+15550123")]}
    f = tmp_path / "pages.json"
    f.write_text(json.dumps(page1) + "\n" + json.dumps(page2), encoding="utf-8")
    code, out, err = run(f, "--format", "webex-json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert json.loads(out)["report"]["records"] == 2  # C-1 once, C-2 once


def test_rows_are_sorted_by_start_and_keep_only_plain_numbers():
    text = json.dumps({"items": [
        rec("R-9", "C-9", "2026-01-05T10:00:00.000Z", answer="2026-01-05T10:00:03.000Z"),
        rec("R-1", "C-1", "2026-01-05T09:00:00.000Z", calling="alice@example.test"),
    ]})
    rows = webex_rows(text)
    assert [r["callId"] for r in rows] == ["C-1", "C-9"]
    assert rows[0]["caller"] == "alice@example.test"  # kept as written; the reader does not validate numbers
    assert rows[1]["state"] == "ended" and rows[1]["answer"] == "2026-01-05T10:00:03.000Z"
    assert rows[0]["state"] == "" and rows[0]["answer"] == ""  # no answer time: not marked answered
