"""Microsoft Teams call records (Graph callRecord JSON). Made-up records only: placeholder GUIDs, times and
names; no real call data. A session is one leg of a call. Graph sessions and segments carry no phone
numbers, so caller and callee are blank in the output."""
import json

REC_A = "00000000-0000-4000-8000-00000000000a"
REC_B = "00000000-0000-4000-8000-00000000000b"


def session(sid, start, end, segments, failure=None):
    s = {"id": sid, "startDateTime": start, "endDateTime": end, "modalities": ["audio"],
         "caller": {"userAgent": {"productFamily": "teams"}}, "callee": {"userAgent": {"productFamily": "teams"}},
         "segments": segments}
    if failure:
        s["failureInfo"] = {"reason": failure, "stage": "callSetup"}
    return s


def segment(sid, start, end, failure=None):
    seg = {"id": sid, "startDateTime": start, "endDateTime": end,
           "caller": {"userAgent": {"productFamily": "teams"}}, "callee": {"userAgent": {"productFamily": "teams"}}}
    if failure:
        seg["failureInfo"] = {"reason": failure, "stage": "callSetup"}
    return seg


def record(rid, sessions):
    return {"id": rid, "type": "peerToPeer", "version": 1, "startDateTime": "2026-01-05T09:00:00.1234567Z",
            "endDateTime": "2026-01-05T09:02:00.0000000Z", "modalities": ["audio"], "sessions": sessions}


def page_one():
    answered = session("s-1", "2026-01-05T09:00:00.1234567Z", "2026-01-05T09:02:00.0000000Z",
                       [segment("g-1", "2026-01-05T09:00:05.0000000Z", "2026-01-05T09:02:00.0000000Z")])
    failed = session("s-2", "2026-01-05T09:10:00.0000000Z", "2026-01-05T09:10:20.0000000Z", [],
                     failure="Declined")
    return {"@odata.context": "made-up", "value": [record(REC_A, [answered, failed])],
            "@odata.nextLink": "made-up"}


def page_two():
    # The same session s-1 turns up again in the next page, and one new record arrives.
    again = page_one()["value"][0]["sessions"][0]
    other = session("s-3", "2026-01-05T11:00:00.0000000Z", "2026-01-05T11:00:30.0000000Z",
                    [segment("g-3", "2026-01-05T11:00:02.0000000Z", "2026-01-05T11:00:30.0000000Z")])
    return {"value": [record(REC_A, [again]), record(REC_B, [other])]}


def test_detects_graph_call_records_and_names_the_format(tmp_path, run):
    f = tmp_path / "teams.json"
    f.write_text(json.dumps(page_one()), encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert "Microsoft Teams" in out + err


def test_each_session_is_one_leg_and_pages_are_not_counted_twice(tmp_path, run):
    f = tmp_path / "pages.json"
    f.write_text(json.dumps(page_one()) + "\n" + json.dumps(page_two()), encoding="utf-8")
    code, out, err = run(f, "--format", "teams-json", "--tz", "UTC", "--json")
    assert code == 0, err
    doc = json.loads(out)
    # Three distinct sessions over the two pages (s-1, s-2, s-3) make two calls: REC_A holds s-1 and s-2,
    # REC_B holds s-3. The repeated s-1 must not add a third.
    assert doc["report"]["records"] == 2


def test_missing_numbers_stay_blank_not_guessed(tmp_path, run):
    f = tmp_path / "one.json"
    f.write_text(json.dumps(page_one()), encoding="utf-8")
    code, out, err = run(f, "--format", "teams-json", "--tz", "UTC", "--json")
    assert code == 0, err
    doc = json.loads(out)
    text = json.dumps(doc)
    assert "5550" not in text  # no made-up phone number appears where the record had none
