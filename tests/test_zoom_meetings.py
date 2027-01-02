"""Zoom Meetings: the dashboard list and participants pages, as documented (developers.zoom.us accounts API,
read 2026-12-29). Made-up data only: placeholder ids, times and names. Meetings are a summary, never calls."""
import json

MEETING_A = {"uuid": "made-up-uuid-a", "id": 1001, "topic": "Made-up topic A", "start_time": "2026-12-01T09:00:00Z",
             "end_time": "2026-12-01T09:45:00Z", "duration": "45", "participants": 2, "has_recording": True,
             "has_video": True}
MEETING_B = {"uuid": "made-up-uuid-b", "id": 1002, "topic": "Made-up topic B", "start_time": "2026-12-02T14:00:00Z",
             "end_time": "2026-12-02T14:20:00Z", "duration": "unknown", "participants": 1, "has_recording": False,
             "has_video": False}


def list_page(*meetings, token=""):
    return {"page_size": 300, "total_records": len(meetings), "next_page_token": token, "meetings": list(meetings)}


def participants_page(meeting_number, *names, token=""):
    return {"meeting_number": str(meeting_number), "next_page_token": token,
            "participants": [{"user_name": n, "join_time": "2026-12-01T09:01:00Z", "leave_time": "2026-12-01T09:40:00Z"}
                             for n in names]}


def write(tmp_path, *docs):
    f = tmp_path / "meetings.json"
    f.write_text("\n".join(json.dumps(d) for d in docs), encoding="utf-8")
    return f


def test_detects_the_meetings_list_and_says_it_is_a_summary(tmp_path, run):
    f = write(tmp_path, list_page(MEETING_A, MEETING_B))
    code, out, err = run(f, "--json")
    assert code == 0, err
    doc = json.loads(out)
    assert doc["view"] == "meetings"
    assert doc["format"] == "zoom-meetings-json"
    assert "Zoom Meetings" in err


def test_summary_counts_meetings_time_and_people(tmp_path, run):
    f = write(tmp_path, list_page(MEETING_A, MEETING_B), participants_page(1001, "Made-up A", "Made-up B"))
    code, out, err = run(f, "--json")
    assert code == 0, err
    s = json.loads(out)["summary"]
    assert s["meetings"] == 2
    assert s["totalMinutes"] == 45
    assert s["meetingsWithDuration"] == 1
    assert s["averageParticipants"] == 1.5
    assert s["mostParticipants"] == 2
    assert s["withRecording"] == 1 and s["withVideo"] == 1
    assert (s["firstDay"], s["lastDay"]) == ("2026-12-01", "2026-12-02")
    assert any("usable duration" in w for w in s["warnings"])


def test_text_summary_never_calls_a_meeting_missed(tmp_path, run):
    f = write(tmp_path, list_page(MEETING_A, MEETING_B))
    code, out, err = run(f)
    assert code == 0, err
    assert "Zoom Meetings: 2 meetings" in out
    assert "not calls" in out
    assert out.count("missed") == 1  # only in the sentence that says none is counted as missed


def test_a_meeting_on_two_pages_counts_once_and_its_people_once(tmp_path, run):
    f = write(tmp_path, list_page(MEETING_A), list_page(MEETING_A, token=""),
              participants_page(1001, "Made-up A"), participants_page(1001, "Made-up A"))
    code, out, err = run(f, "--json")
    assert code == 0, err
    s = json.loads(out)["summary"]
    assert s["meetings"] == 1
    assert s["averageParticipants"] == 1.0


def test_participants_without_a_meeting_number_are_not_linked_and_say_so(tmp_path, run):
    orphan = {"participants": [{"user_name": "Made-up C"}]}
    f = write(tmp_path, list_page(MEETING_A), orphan)
    code, out, err = run(f, "--json")
    assert code == 0, err
    doc = json.loads(out)
    assert any("no meeting_number" in w for w in doc["warnings"])
    assert doc["summary"]["averageParticipants"] == 2.0  # falls back to the list's count


def test_views_that_need_call_rows_are_refused(tmp_path, run):
    f = write(tmp_path, list_page(MEETING_A))
    code, out, err = run(f, "--list")
    assert code != 0
    assert "summary only" in err


def test_detection_does_not_take_zoom_phone_or_teams_json(tmp_path, run):
    from callmagpie.detect import detect
    phone = '{"call_logs": [{"call_history_uuid": "made-up-1"}]}'
    teams = '{"id": "made-up", "sessions": [{"segments": []}], "meetings": []}'
    assert detect(phone).format == "zoom-phone-json"
    assert detect(teams).format == "teams-json"


def test_a_next_page_token_is_warned_about_for_both_pages(tmp_path, run):
    f = write(tmp_path, list_page(MEETING_A, token="next-meetings"),
              participants_page(1001, "Made-up A", token="next-people"))
    code, out, err = run(f, "--json")
    assert code == 0, err
    warnings = json.loads(out)["warnings"]
    assert any("meetings page has a next_page_token" in w for w in warnings)
    assert any("participants page has a next_page_token" in w for w in warnings)
    assert json.loads(out)["summary"]["meetings"] == 1


def test_participants_only_input_says_there_is_no_meetings_list(tmp_path, run):
    f = write(tmp_path, participants_page(1001, "Made-up A"))
    code, out, err = run(f, "--json")
    assert code == 0, err
    doc = json.loads(out)
    assert doc["summary"]["meetings"] == 0
    assert any("no meetings list" in w for w in doc["warnings"])
