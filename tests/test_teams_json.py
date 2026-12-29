"""Microsoft Teams call records (Graph callRecord JSON). Made-up records only: placeholder GUIDs, times and
names; no real call data. A session is one leg of a call. Numbers appear only where a sample puts a phone
identity on an endpoint; the other samples carry none, so their caller and callee stay blank."""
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


def phone_endpoint(number, key="associatedIdentity"):
    return {key: {"phone": {"id": number, "phoneType": "mobile"}}}


def test_phone_numbers_in_e164_form_fill_the_matching_leg(tmp_path, run):
    seg = segment("g-4", "2026-01-05T12:00:05.0000000Z", "2026-01-05T12:01:00.0000000Z")
    seg["caller"] = phone_endpoint("+447700900123")
    seg["callee"] = phone_endpoint("+15555550100")
    sess = session("s-4", "2026-01-05T12:00:00.0000000Z", "2026-01-05T12:01:00.0000000Z", [seg])
    f = tmp_path / "phones.json"
    f.write_text(json.dumps({"value": [record("00000000-0000-4000-8000-00000000000c", [sess])]}), encoding="utf-8")
    code, out, err = run(f, "--format", "teams-json", "--tz", "UTC", "--json")
    assert code == 0, err
    text = json.dumps(json.loads(out))
    assert "+447700900123" in text
    assert "+15555550100" in text


def test_session_endpoint_fills_when_segments_have_no_number(tmp_path, run):
    sess = session("s-5", "2026-01-05T13:00:00.0000000Z", "2026-01-05T13:01:00.0000000Z",
                   [segment("g-5", "2026-01-05T13:00:05.0000000Z", "2026-01-05T13:01:00.0000000Z")])
    sess["caller"] = phone_endpoint("+447700900456", key="identity")
    f = tmp_path / "session_phone.json"
    f.write_text(json.dumps({"value": [record("00000000-0000-4000-8000-00000000000d", [sess])]}), encoding="utf-8")
    code, out, err = run(f, "--format", "teams-json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert "+447700900456" in json.dumps(json.loads(out))


def test_numbers_not_in_e164_form_stay_blank(tmp_path, run):
    seg = segment("g-6", "2026-01-05T14:00:05.0000000Z", "2026-01-05T14:01:00.0000000Z")
    seg["caller"] = phone_endpoint("0044 7700 900789")
    seg["callee"] = phone_endpoint("tel:+447700900789")
    sess = session("s-6", "2026-01-05T14:00:00.0000000Z", "2026-01-05T14:01:00.0000000Z", [seg])
    f = tmp_path / "bad_phone.json"
    f.write_text(json.dumps({"value": [record("00000000-0000-4000-8000-00000000000e", [sess])]}), encoding="utf-8")
    code, out, err = run(f, "--format", "teams-json", "--tz", "UTC", "--json")
    assert code == 0, err
    text = json.dumps(json.loads(out))
    assert "7700900789" not in text
    assert "900789" not in text


def test_phone_identity_in_associated_identity_fills_the_leg(tmp_path, run):
    """Documented shape: associatedIdentity is one identity; a phone identity is {id: E.164, displayName}."""
    seg = segment("g-7", "2026-01-05T15:00:05.0000000Z", "2026-01-05T15:01:00.0000000Z")
    seg["caller"] = {"associatedIdentity": {"@odata.type": "#microsoft.graph.communicationsPhoneIdentity",
                                            "id": "+15555550199", "displayName": "Test Caller"}}
    sess = session("s-7", "2026-01-05T15:00:00.0000000Z", "2026-01-05T15:01:00.0000000Z", [seg])
    f = tmp_path / "associated_phone.json"
    f.write_text(json.dumps({"value": [record("00000000-0000-4000-8000-00000000000f", [sess])]}), encoding="utf-8")
    code, out, err = run(f, "--format", "teams-json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert "+15555550199" in json.dumps(json.loads(out))


def test_a_user_guid_in_associated_identity_is_not_a_number(tmp_path, run):
    seg = segment("g-8", "2026-01-05T16:00:05.0000000Z", "2026-01-05T16:01:00.0000000Z")
    seg["caller"] = {"associatedIdentity": {"@odata.type": "#microsoft.graph.communicationsUserIdentity",
                                            "id": "00000000-0000-4000-8000-0000000000aa", "displayName": "Test User"}}
    sess = session("s-8", "2026-01-05T16:00:00.0000000Z", "2026-01-05T16:01:00.0000000Z", [seg])
    f = tmp_path / "user_guid.json"
    f.write_text(json.dumps({"value": [record("00000000-0000-4000-8000-000000000010", [sess])]}), encoding="utf-8")
    code, out, err = run(f, "--format", "teams-json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert "00000000-0000-4000-8000-0000000000aa" not in json.dumps(json.loads(out))
