"""Zoom Phone call history: the list and detail responses of the call history API, as documented
(developers.zoom.us, phone call-logs, read 2026-12-29). Made-up data only: placeholder UUIDs, numbers
(E.164 for the 555 range) and names. Names are never used as numbers. The detail's call_path holds the
legs of a call; with the list alone, the legs are missing and the reader says so."""
import json

UUID_A = "00000000-0000-4000-8000-0000000000a1"
UUID_B = "00000000-0000-4000-8000-0000000000b2"


def list_item(uuid, start, answer, end, direction="inbound", duration=60):
    return {"call_history_uuid": uuid, "call_id": "made-up-" + uuid[-4:], "start_time": start,
            "answer_time": answer, "end_time": end, "duration": duration, "direction": direction,
            "call_type": "general", "connect_type": "external", "caller_name": "Test Caller",
            "caller_did_number": "+15555550100", "callee_ext_number": "2002", "callee_name": "Test Desk"}


def leg(lid, start, answer, end, direction="inbound"):
    return {"id": lid, "start_time": start, "answer_time": answer, "end_time": end, "direction": direction,
            "caller_did_number": "+15555550100", "callee_ext_number": "2002", "hold_time": 0,
            "waiting_time": 3, "result": "connected"}


def detail(uuid, legs):
    return {"call_history_uuid": uuid, "id": "made-up-summary", "start_time": "2026-01-05T09:00:00Z",
            "end_time": "2026-01-05T09:02:00Z", "direction": "inbound", "call_path": legs,
            "call_elements": []}


def list_page():
    return {"page_size": 30, "total_records": 2, "next_page_token": "", "call_history": [
        list_item(UUID_A, "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z", "2026-01-05T09:02:00Z"),
        list_item(UUID_B, "2026-01-05T11:00:00Z", None, "2026-01-05T11:00:20Z", duration=20)]}


def test_detects_zoom_phone_and_names_the_format(tmp_path, run):
    f = tmp_path / "list.json"
    f.write_text(json.dumps(list_page()), encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert "Zoom Phone" in out + err


def test_detail_legs_build_the_call_and_the_list_is_not_counted_twice(tmp_path, run):
    legs = [leg("L1", "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z", "2026-01-05T09:01:00Z"),
            leg("L2", "2026-01-05T09:01:00Z", "2026-01-05T09:01:02Z", "2026-01-05T09:02:00Z")]
    f = tmp_path / "all.json"
    f.write_text(json.dumps(list_page()) + "\n" + json.dumps(detail(UUID_A, legs)), encoding="utf-8")
    code, out, err = run(f, "--format", "zoom-phone-json", "--tz", "UTC", "--json")
    assert code == 0, err
    doc = json.loads(out)
    # UUID_A has its detail (two legs, one call); UUID_B has only the list row: two calls in all.
    assert doc["report"]["records"] == 2
    # Only UUID_B (list-only) is warned about; UUID_A has its legs, so no leg warning for it.
    assert err.count("its legs (the call detail) are missing") == 1
    assert "unknown state" not in err


def test_list_only_warns_that_legs_are_missing(tmp_path, run):
    f = tmp_path / "list.json"
    f.write_text(json.dumps(list_page()), encoding="utf-8")
    code, out, err = run(f, "--format", "zoom-phone-json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert "legs" in err and "missing" in err


def test_numbers_come_from_did_or_extension_and_names_are_not_numbers(tmp_path, run):
    f = tmp_path / "list.json"
    f.write_text(json.dumps(list_page()), encoding="utf-8")
    code, out, err = run(f, "--format", "zoom-phone-json", "--tz", "UTC", "--json")
    assert code == 0, err
    text = json.dumps(json.loads(out))
    assert "+15555550100" in text  # the DID from the record
    assert "2002" in text  # the extension, for callee when no DID is given


def test_legs_in_call_elements_are_read_when_call_path_is_missing(tmp_path, run):
    """The docs say call_elements replaces call_path. Its legs have call_element_id; numbers that the leg lacks come from the call."""
    d = {"call_history_uuid": UUID_A, "start_time": "2026-01-05T09:00:00Z", "end_time": "2026-01-05T09:02:00Z",
         "direction": "inbound", "caller_did_number": "+15555550100", "callee_ext_number": "2002",
         "call_elements": [
             {"call_element_id": "E1", "start_time": "2026-01-05T09:00:00Z", "answer_time": "2026-01-05T09:00:05Z",
              "end_time": "2026-01-05T09:01:00Z", "direction": "inbound", "result": "connected"},
             {"call_element_id": "E2", "start_time": "2026-01-05T09:01:00Z", "answer_time": "2026-01-05T09:01:02Z",
              "end_time": "2026-01-05T09:02:00Z", "direction": "inbound", "result": "connected"}]}
    f = tmp_path / "elements.json"
    f.write_text(json.dumps(d), encoding="utf-8")
    code, out, err = run(f, "--format", "zoom-phone-json", "--tz", "UTC", "--json")
    assert code == 0, err
    doc = json.loads(out)
    assert doc["call"]["callId"] == UUID_A
    assert doc["call"]["caller"]["number"] == "+15555550100"  # from the call, because the legs have none
    assert [s["what"] for s in doc["call"]["steps"] if "answered" in s["what"]] == ["2002 answered"]
    assert "legs (the call detail) are missing" not in err


def test_per_user_call_history_page_rows_are_read(tmp_path, run):
    """GET /phone/users/{userId}/call_history: rows in a top-level call_elements list, no call id at the top."""
    page = {"page_size": 30, "next_page_token": "", "call_elements": [
        list_item(UUID_A, "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z", "2026-01-05T09:02:00Z"),
        list_item(UUID_B, "2026-01-05T11:00:00Z", None, "2026-01-05T11:00:20Z", duration=20)]}
    f = tmp_path / "user.json"
    f.write_text(json.dumps(page), encoding="utf-8")
    code, out, err = run(f, "--format", "zoom-phone-json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert json.loads(out)["report"]["records"] == 2
    assert "no start time" not in err and "no calls found" not in err


def test_a_call_logs_page_is_detected(tmp_path, run):
    f = tmp_path / "logs.json"
    f.write_text(json.dumps({"call_logs": [list_item(UUID_A, "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z", "2026-01-05T09:02:00Z")]}),
                 encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert "Zoom Phone" in out + err


def test_per_user_elements_of_one_call_are_each_a_row(tmp_path, run):
    """Two call_elements with the same call_history_uuid are two legs of one call: two rows, not one.
    A repeated element (same call_element_id) still counts once."""
    e1 = list_item(UUID_A, "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z", "2026-01-05T09:01:00Z", duration=60)
    e1["call_element_id"] = "el-1"
    e2 = list_item(UUID_A, "2026-01-05T09:01:00Z", "2026-01-05T09:01:05Z", "2026-01-05T09:02:00Z", duration=60)
    e2["call_element_id"] = "el-2"
    page = {"page_size": 30, "next_page_token": "", "call_elements": [e1, e2, dict(e1)]}
    f = tmp_path / "elements.json"
    f.write_text(json.dumps(page), encoding="utf-8")
    # The CLI shows one call with both legs, so count the rows the reader returns.
    from callmagpie.readers import zoom_rows
    rows = list(zoom_rows(json.dumps(page)))
    assert len(rows) == 2
    assert {r["callId"] for r in rows} == {UUID_A}
