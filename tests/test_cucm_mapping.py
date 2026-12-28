"""Cisco CUCM CDR field mapping (field names from the CUCM 12.5(1) CDR administration guide).
Uses examples/cucm-mapping.csv: made-up numbers, names and device names only."""
import io
from datetime import timezone
from pathlib import Path

import pytest

from callmagpie.callview import describe
from callmagpie.convert import convert
from callmagpie.readers import cucm_device_kind

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "cucm-mapping.csv"
EXAMPLES_CDR = Path(__file__).resolve().parent.parent / "examples" / "cucm-cdr.csv"


@pytest.fixture(scope="module")
def calls():
    return convert(io.StringIO(SAMPLE.read_text(encoding="utf-8")), fmt="cucm", tz=timezone.utc)


def record(calls, n):
    """Record for CDR row n of the sample (call ids are 1-<row number>)."""
    return next(r for r in calls.records if r["callId"] == f"1-{n}")


def flags(rec):
    return {k.split(".")[-1] for k in rec["vendorSpecificFields"]}


def parts(rec):
    return {p["role"]: p for p in rec["participants"]}


def test_internal_call_uses_user_login_ids_for_names(calls):
    rec = record(calls, 2001)
    assert rec["callDirection"] == "internal"
    assert rec["callState"] == "ended" and rec["durationSeconds"] == 200.0
    assert parts(rec)["caller"]["displayName"] == "Test Alice"
    assert parts(rec)["callee"]["displayName"] == "Test Bob"
    assert parts(rec)["callee"]["userId"] == "5002"


def test_inbound_call_from_trunk_names_the_phone_that_answered(calls):
    rec = record(calls, 2002)
    assert rec["callDirection"] == "inbound"
    assert parts(rec)["caller"]["extension"] == "0115550100"
    assert "displayName" not in parts(rec)["caller"]
    assert parts(rec)["callee"]["extension"] == "5002"


def test_outbound_call_does_not_treat_the_outside_number_as_an_agent(calls):
    rec = record(calls, 2003)
    assert rec["callDirection"] == "outbound"
    callee = parts(rec)["callee"]
    assert callee["extension"] == "0115550199"
    assert callee["userId"] is None  # an outside number is not a user


def test_forwarded_call_keeps_the_dialled_number_and_the_person_who_answered(calls):
    rec = record(calls, 2004)
    assert rec["callDirection"] == "inbound"
    assert rec["callSource"]["huntNumber"] == "5003"  # the number dialled
    assert parts(rec)["callee"]["extension"] == "5004"
    assert parts(rec)["callee"]["displayName"] == "Test Dan"
    assert "forwarded" in flags(rec)


def test_transfer_split_row_is_not_reported_as_a_failure(calls):
    rec = record(calls, 2005)
    assert rec["callState"] == "ended"  # answered before the transfer; not a miss


def test_voicemail_is_recognised_from_the_device_name(calls):
    rec = record(calls, 2006)
    assert rec["callType"] == "voicemail"
    assert parts(rec)["voicemail"]["extension"] == "5005"  # the mailbox that was dialled
    assert "forwarded" in flags(rec)


def test_queued_call_gets_the_exact_wait_from_the_cdr(calls):
    rec = record(calls, 2007)
    assert rec["callSource"]["queueInfo"] == "5500"
    assert rec["callSource"]["timeInQueueSeconds"] == 12.0
    assert "queueWaitEstimated" not in flags(rec)


def test_missing_disconnect_time_is_worked_out_from_connect_and_duration(calls):
    rec = record(calls, 2008)
    assert rec["callStartTime"] == "2026-01-01T00:15:10.000Z"
    assert rec["callEndTime"] == "2026-01-01T00:17:10.000Z"  # connect + 120 s
    assert rec["durationSeconds"] == 120.0
    assert "endTimeCalculated" in flags(rec)


def test_unanswered_call_with_no_end_time_ends_at_its_start(calls):
    rec = record(calls, 2009)
    assert rec["callState"] == "missed"
    assert rec["callEndTime"] == rec["callStartTime"] == rec["interactionStartTime"]
    assert "endTimeCalculated" in flags(rec)


def test_calculated_end_time_is_said_on_screen(calls):
    rec = record(calls, 2008)
    notes = describe(rec, calls.steps[rec["callId"]], timezone.utc)["notes"]
    assert any("worked out from the start and duration" in n for n in notes)


def test_forward_is_said_on_screen(calls):
    rec = record(calls, 2004)
    notes = describe(rec, calls.steps[rec["callId"]], timezone.utc)["notes"]
    assert any("forwarded or redirected" in n for n in notes)


def test_call_detail_record_type_2_is_skipped_with_a_warning(calls):
    assert not any(r["callId"] == "1-2010" for r in calls.records)
    assert any("cdrRecordType 2" in w for w in calls.warnings)


def test_conference_bridge_is_not_a_trunk_so_no_direction_is_given(calls):
    rec = record(calls, 2011)
    assert rec["callDirection"] == "unknown"  # phone to a conference bridge: not outbound
    assert parts(rec)["caller"]["extension"] == "5001"
    assert parts(rec)["callee"]["extension"] == "5009"  # the number dialled, not a media resource


@pytest.mark.parametrize("name, kind", [
    ("SEPAAAA00000001", "phone"), ("ATA0123456789AB", "phone"), ("SPA0011223344AA", "phone"),
    ("CSFtest.user", "phone"), ("TCTAAAA00000001", "phone"),
    ("CFB_2", "media"), ("MTP_2", "media"), ("MOH_1", "media"), ("ANN_1", "media"),
    ("CTIRP-Pilot", "media"), ("CiscoUM1-VI1", "voicemail"),
    ("SPATrunk", "trunk"), ("TABLE-GW", "trunk"), ("SIPTrunk-PSTN", "trunk"), ("SEP12", "trunk"),
])
def test_device_names_are_classified_by_shape(name, kind):
    assert cucm_device_kind(name) == kind


def test_failed_call_names_the_cause_instead_of_no_answer():
    """A call that never connected because the number was unallocated (Q.850 cause 1) says so, not "no answer" (#33)."""
    text = EXAMPLES_CDR.read_text(encoding="utf-8").splitlines()
    head, rows = text[0].split(","), [line.split(",") for line in text[1:]]
    row = next(r for r in rows if r[head.index("origCause_value")] == "16" and r[head.index("dateTimeConnect")] == "0")
    row[head.index("origCause_value")] = "0"
    row[head.index("destCause_value")] = "1"
    row[head.index("huntPilotDN")] = ""  # a direct call to a phone, not a queue
    calls = convert(io.StringIO(",".join(head) + "\n" + ",".join(row) + "\n"), fmt="cucm", tz=timezone.utc)
    rec = calls.records[0]
    shown = describe(rec, calls.steps[rec["callId"]], timezone.utc)
    assert shown["rang"][0]["result"] == "not answered: unallocated number"
