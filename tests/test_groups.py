"""By number dialled and by queue (#17): inbound calls split per destination and per queue."""
import re

from callmagpie.report import by_number_and_queue, groups, render


def call(number, state="ended", dialled="600", queue=None, wait=None, mos=None, answered_by="person"):
    src = {"huntNumber": dialled}
    if queue:
        src["queueInfo"] = queue
    if wait is not None:
        src["timeInQueueSeconds"] = wait
    rec = {"callId": f"c{number}{state}{dialled}{queue}{wait}{mos}", "callDirection": "inbound", "callState": state,
           "callStartTime": "2026-12-28T09:00:00+00:00", "interactionStartTime": "2026-12-28T09:00:00+00:00",
           "participants": [{"role": "caller", "extension": number}], "callSource": src,
           "vendorSpecificFields": {} if answered_by == "person" else {"x.answeredBy": "system"}}
    if mos is not None:
        rec["qos"] = {"mosScore": mos}
    return rec


def test_destinations_worst_first_with_figures():
    recs = [call("01", "ended", "600", wait=10, mos=4.0), call("02", "missed", "600"),
            call("03", "ended", "400", wait=30, mos=3.0), call("04", "ended", "400", wait=50, mos=2.0),
            call("05", "abandoned", "400", wait=8), call("06", "ended", "500")]
    rows = by_number_and_queue(recs)["destinations"]
    assert [r["name"] for r in rows] == ["400", "600", "500"]
    first = rows[0]
    assert (first["calls"], first["answered"], first["notAnswered"]) == (3, 2, 1)
    assert first["medianWait"] == 30  # of 30, 50 and 8: the middle of 8, 30, 50
    assert first["averageMos"] == 2.5 and first["belowThreshold"] == 2  # 3.0 and 2.0 are both under 3.5
    last = rows[2]
    assert last["averageMos"] is None and last["medianWait"] is None, "no MOS or wait: no figure, not 0"


def test_outbound_calls_are_left_out():
    out = dict(call("01"), callDirection="outbound")
    assert by_number_and_queue([out, call("02")])["destinations"][0]["calls"] == 1


def test_queues_only_when_the_export_names_them():
    assert "queues" not in by_number_and_queue([call("01")])
    with_queue = by_number_and_queue([call("01", queue="support", wait=5)])
    assert with_queue["queues"][0]["name"] == "support"
    assert with_queue["queues"][0]["medianWait"] == 5


def test_rest_go_into_one_others_row():
    recs = [call(f"0{i}", "missed", str(600 + i)) for i in range(4)]
    rows = groups(recs, lambda r: r["callSource"]["huntNumber"], lambda k: k, top=2)
    assert [r["name"] for r in rows] == ["600", "601", "others"]
    assert rows[2]["calls"] == 2 and rows[2]["notAnswered"] == 2


def test_masking_hides_outside_numbers_not_the_destination_extension():
    recs = [call("07700900123", "missed", "600"), call("9", "missed", "500")]
    rows = by_number_and_queue(recs, mask=True, internal=r"\d{2,5}")["destinations"]
    names = {r["name"] for r in rows}
    assert "600" in names and "500" in names, "internal extensions stay visible"


def test_text_lines_only_when_asked():
    base = {"records": 1, "timezone": "UTC", "period": {"first": "x", "last": "y"}, "byDirection": {},
            "talkTime": None, "busiestHours": [], "busiestDays": [], "topCallers": [], "topAnswerers": [],
            "quality": {"withMos": 0, "withoutMos": 1, "threshold": 3.5, "belowThreshold": 0, "worst": []}, "notes": []}
    assert "By number dialled" not in render(base)
    base["groups"] = {"destinations": [{"name": "600", "calls": 2, "answered": 1, "missed": 1, "abandoned": 0,
                                        "notAnswered": 1, "medianWait": None, "p90Wait": None,
                                        "averageMos": None, "belowThreshold": 0, "withoutMos": 2}]}
    text = render(base)
    assert "By number dialled, inbound:" in text
    assert "600: 2 calls, 1 not answered, median wait -, sound -" in text


def on_trunk(rec, trunk):
    return dict(rec, vendorSpecificFields={"x.trunk": trunk})


def test_trunks_listed_only_when_the_export_names_them():
    assert "trunks" not in by_number_and_queue([call("01")])
    recs = [on_trunk(call("01", "missed"), "telco-a"), on_trunk(call("02"), "telco-a"), on_trunk(call("03", "missed"), "telco-b")]
    rows = by_number_and_queue(recs)["trunks"]
    assert [r["name"] for r in rows] == ["telco-a", "telco-b"]
    assert (rows[0]["calls"], rows[0]["notAnswered"]) == (2, 1)


def test_masked_trunks_are_numbered_not_named():
    recs = [on_trunk(call("01", "missed"), "telco-a"), on_trunk(call("02"), "telco-b")]
    names = [r["name"] for r in by_number_and_queue(recs, mask=True)["trunks"]]
    assert names == ["trunk 1", "trunk 2"]


def test_trunk_text_line_and_outbound_left_out():
    recs = [on_trunk(call("01", "missed"), "telco-a"), dict(on_trunk(call("02"), "telco-a"), callDirection="outbound")]
    rep = by_number_and_queue(recs)
    assert rep["trunks"][0]["calls"] == 1
    base = {"records": 2, "timezone": "UTC", "period": {"first": "x", "last": "y"}, "byDirection": {},
            "talkTime": None, "busiestHours": [], "busiestDays": [], "topCallers": [], "topAnswerers": [],
            "quality": {"withMos": 0, "withoutMos": 2, "threshold": 3.5, "belowThreshold": 0, "worst": []},
            "notes": [], "groups": rep}
    assert "By trunk, inbound:" in render(base)
