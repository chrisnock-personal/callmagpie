"""Genesys Cloud CX conversation details. Made-up records built to the documented field names."""
import json

PID_CUST = "11111111-aaaa-4bbb-8ccc-000000000001"
PID_ACD = "11111111-aaaa-4bbb-8ccc-000000000002"
PID_CHAT = "11111111-aaaa-4bbb-8ccc-000000000003"
PID_AGENT = "11111111-aaaa-4bbb-8ccc-000000000004"
PID_VM = "11111111-aaaa-4bbb-8ccc-000000000005"


def seg(kind, start, end):
    return {"segmentType": kind, "segmentStart": start, "segmentEnd": end}


def session(sid, media="voice", ani="tel:+15550100", dnis="tel:+15550199", segments=None):
    return {"sessionId": sid, "mediaType": media, "ani": ani, "dnis": dnis, "segments": segments or []}


def conv(cid, participants):
    return {"conversationId": cid, "conversationStart": "2026-01-05T09:00:00Z",
            "conversationEnd": "2026-01-05T09:05:00Z", "originatingDirection": "inbound",
            "participants": [{"participantId": pid, "purpose": purpose, "sessions": sessions}
                             for pid, purpose, sessions in participants]}


def answered_call(cid, sid="S-1"):
    segs = [seg("alert", "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z"),
            seg("interact", "2026-01-05T09:00:05Z", "2026-01-05T09:03:00Z")]
    return conv(cid, [(PID_CUST, "customer", [session(sid, segments=segs)]),
                      (PID_ACD, "acd", [session(sid + "-acd", segments=segs)]),
                      (PID_AGENT, "agent", [session(sid + "-agent", segments=segs)])])


def test_detection_names_genesys(tmp_path, run):
    f = tmp_path / "one.json"
    f.write_text(json.dumps({"conversations": [answered_call("CONV-A")]}), encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert "Genesys Cloud CX" in out + err


def test_two_sides_of_one_call_count_once_and_pages_do_not_repeat(tmp_path, run):
    page1 = {"conversations": [conv("CONV-A", [(PID_CUST, "customer", [session("S-1", segments=[
        seg("alert", "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z"),
        seg("interact", "2026-01-05T09:00:05Z", "2026-01-05T09:03:00Z")])]),
        (PID_CHAT, "customer", [session("S-9", media="chat")])])]}
    page2 = {"conversations": [
        conv("CONV-A", [(PID_CUST, "customer", [session("S-1", segments=[
            seg("alert", "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z"),
            seg("interact", "2026-01-05T09:00:05Z", "2026-01-05T09:03:00Z")])]),
            (PID_CHAT, "customer", [session("S-9", media="chat")])]),
        conv("CONV-B", [(PID_CUST, "customer", [session("S-2", segments=[
            seg("alert", "2026-01-05T10:00:00Z", "2026-01-05T10:00:20Z")])])])]}
    f = tmp_path / "pages.json"
    f.write_text(json.dumps(page1) + "\n" + json.dumps(page2), encoding="utf-8")
    code, out, err = run(f, "--format", "genesys-json", "--tz", "UTC", "--json")
    assert code == 0, err
    doc = json.loads(out)
    assert doc["report"]["records"] == 2  # CONV-A once, CONV-B once
    assert "1 non-voice session(s) skipped" in err  # the chat session counted once, not once per page


def test_numbers_come_from_ani_and_dnis_only_when_they_are_numbers(tmp_path, run):
    f = tmp_path / "numbers.json"
    f.write_text(json.dumps({"conversations": [conv("CONV-C", [
        (PID_CUST, "customer", [session("S-3", ani="tel:+15550123", dnis="sip:agent-desk-7@example.test",
                                       segments=[seg("interact", "2026-01-05T11:00:00Z",
                                                     "2026-01-05T11:01:00Z")])])])]}),
        encoding="utf-8")
    code, out, err = run(f, "--format", "genesys-json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert "+15550123" in out
    assert "agent-desk-7" not in out
    assert "example.test" not in out


def test_direction_is_read_from_the_documented_fields(tmp_path, run):
    """originatingDirection (conversation) and direction (session) are documented; a made-up outbound call must not show inbound."""
    segs = [seg("alert", "2026-01-05T09:00:00Z", "2026-01-05T09:00:05Z"),
            seg("interact", "2026-01-05T09:00:05Z", "2026-01-05T09:03:00Z")]
    out_call = conv("CONV-OUT", [(PID_CUST, "customer", [session("S-O", segments=segs)])])
    out_call["originatingDirection"] = "outbound"
    f = tmp_path / "out.json"
    f.write_text(json.dumps({"conversations": [out_call]}), encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert json.loads(out)["call"]["direction"] == "outbound"
    # The session's own direction is used when it is given, even if the conversation says otherwise.
    sess = session("S-P", segments=segs)
    sess["direction"] = "inbound"
    both = conv("CONV-IN", [(PID_CUST, "customer", [sess])])
    both["originatingDirection"] = "outbound"
    f2 = tmp_path / "both.json"
    f2.write_text(json.dumps({"conversations": [both]}), encoding="utf-8")
    code, out, err = run(f2, "--tz", "UTC", "--json")
    assert code == 0, err
    assert json.loads(out)["call"]["direction"] == "inbound"


ALERT_ONLY = [seg("alert", "2026-01-05T09:00:00Z", "2026-01-05T09:00:20Z"),
              seg("interact", "2026-01-05T09:00:20Z", "2026-01-05T09:05:00Z")]


def test_customer_in_interact_with_no_agent_is_not_answered():
    """Repro from the vendor docs: the customer can stay in Interact for the whole interaction, so an
    abandoned call (customer and ACD only, no agent or user) is not answered."""
    from callmagpie.readers import genesys_rows
    c = conv("CONV-ABANDON", [(PID_CUST, "customer", [session("S-1", segments=ALERT_ONLY)]),
                              (PID_ACD, "acd", [session("S-1-acd", segments=ALERT_ONLY)])])
    rows = genesys_rows(json.dumps({"conversations": [c]}))
    assert rows and all(r.get("answer", "") == "" for r in rows)
    assert all("state" not in r for r in rows)


def test_a_voicemail_interact_is_not_an_answer():
    from callmagpie.readers import genesys_rows
    c = conv("CONV-VM", [(PID_CUST, "customer", [session("S-2", segments=ALERT_ONLY)]),
                         (PID_VM, "voicemail", [session("S-2-vm", segments=ALERT_ONLY)])])
    rows = genesys_rows(json.dumps({"conversations": [c]}))
    assert rows and all(r.get("answer", "") == "" for r in rows)


def test_an_agent_interact_is_the_answer():
    from callmagpie.readers import genesys_rows
    rows = genesys_rows(json.dumps({"conversations": [answered_call("CONV-ANS")]}))
    agent_rows = [r for r in rows if r.get("answer")]
    assert agent_rows and agent_rows[0]["answer"] == "2026-01-05T09:00:05Z"
    assert agent_rows[0]["state"] == "ended"
