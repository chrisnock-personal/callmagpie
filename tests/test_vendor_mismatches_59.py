"""Seven reader mismatches from issue #59. Every sample is made up: numbers, names, device names and UUIDs are
invented, and the layouts follow the documented field names. Nothing here was checked on a live export."""
import csv
import io
import json
import sqlite3
from datetime import timezone

from callmagpie.convert import convert
from callmagpie.readers import cucm_quality, sqlite_records

UUID_A = "00000000-0000-4000-8000-000000000059"
CUCM_COLUMNS = ("cdrRecordType,globalCallID_callManagerId,globalCallID_callId,dateTimeOrigination,"
                "callingPartyNumber,originalCalledPartyNumber,finalCalledPartyNumber,huntPilotDN,"
                "calledPartyPatternUsage,dateTimeConnect,dateTimeDisconnect,duration,origCause_value,"
                "destCause_value,origDeviceName,destDeviceName,pkid").split(",")


def cucm_text(*rows):
    """A CUCM CDR file: header, data-type row, then the made-up rows (dicts keyed by column name)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CUCM_COLUMNS)
    w.writerow(["INTEGER"] * len(CUCM_COLUMNS))
    for r in rows:
        w.writerow([r.get(c, "") for c in CUCM_COLUMNS])
    return buf.getvalue()


def cucm_call(**kw):
    base = {"cdrRecordType": "1", "globalCallID_callManagerId": "1", "globalCallID_callId": "900",
            "dateTimeOrigination": "1798450000", "callingPartyNumber": "5550101",
            "originalCalledPartyNumber": "2000", "finalCalledPartyNumber": "2000", "huntPilotDN": "",
            "calledPartyPatternUsage": "7", "dateTimeConnect": "0", "dateTimeDisconnect": "1798450030",
            "duration": "30", "origCause_value": "16", "destCause_value": "0",
            "origDeviceName": "SEP00000000000A", "destDeviceName": "", "pkid": UUID_A}
    base.update(kw)
    return base


def cucm(text):
    return convert(io.StringIO(text), fmt="cucm", tz=timezone.utc)


def test_unanswered_hunt_pilot_call_takes_the_pilot_as_its_queue():
    # Made up: caller 5550101 rings hunt pilot 2000 and hangs up before anyone answers. huntPilotDN is empty.
    rec = cucm(cucm_text(cucm_call())).records[0]
    assert rec["callSource"]["queueInfo"] == "2000"
    assert rec["callState"] == "abandoned"


def test_answered_call_without_pilot_is_not_a_queue():
    # Made up: a direct call to phone 2000 that was answered. Pattern usage 7 is not in play.
    rec = cucm(cucm_text(cucm_call(dateTimeConnect="1798450002", origCause_value="0", destCause_value="16",
                                   destDeviceName="SEP00000000000B", calledPartyPatternUsage="2"))).records[0]
    assert not (rec.get("callSource") or {}).get("queueInfo")
    assert rec["callState"] == "ended"


def test_cmr_segments_of_one_leg_are_combined_not_overwritten():
    # Made up: one call leg (callIdentifier 100) with a bad hold segment first and a good one last.
    quality = io.StringIO(
        "cdrRecordType,globalCallID_callManagerId,globalCallID_callId,callIdentifier,varVQMetrics,"
        "numberPacketsLost,numberPacketsReceived\n"
        "2,1,700,100,\"MLQKav=2.0000;CS=30\",50,950\n"
        "2,1,700,100,\"MLQKav=4.4000;CS=0\",0,1000\n")
    leg = cucm_quality(quality)[("1", "100")]
    assert leg["mosScore"] == 2.0          # the worst segment is kept
    assert leg["concealedSeconds"] == 30.0  # concealed seconds add up
    assert leg["packetLossPercent"] == 5.0  # the worst loss figure is kept


def test_analog_gateway_port_is_a_phone_not_a_trunk():
    # Made up: an analog port on a VG gateway (AN + hex) calls a desk phone. Both ends are phones: internal.
    rec = cucm(cucm_text(cucm_call(origDeviceName="AN1AE2857BE2400", destDeviceName="SEP001122334455",
                                   originalCalledPartyNumber="2002", finalCalledPartyNumber="2002",
                                   calledPartyPatternUsage="2", dateTimeConnect="1798450002", destCause_value="0",
                                   origCause_value="0"))).records[0]
    assert rec["callDirection"] == "internal"


def webex_record(report_id, corr, direction, call_type="", user_type="", answer="2026-01-05T09:00:05.000Z",
                 calling="2001", called="2002"):
    return {"Report ID": report_id, "Correlation ID": corr, "Call ID": "call-" + corr,
            "Start time": "2026-01-05T09:00:00.000Z", "Answer time": answer,
            "Release time": "2026-01-05T09:01:00.000Z", "Direction": direction, "Call type": call_type,
            "User type": user_type, "Calling number": calling, "Called number": called, "Call outcome": "Success"}


def webex(*records):
    return convert(io.StringIO(json.dumps({"items": list(records)})), fmt="webex-json", tz=timezone.utc)


def test_webex_sip_enterprise_between_two_numbers_is_internal():
    # Made up: one internal call, two records (ORIGINATING and TERMINATING) with the same Correlation ID.
    # The meaning of SIP_ENTERPRISE is from a community thread; the README says so.
    out = webex(webex_record("R-1", "C-1", "ORIGINATING", call_type="SIP_ENTERPRISE"),
                webex_record("R-2", "C-1", "TERMINATING", call_type="SIP_ENTERPRISE"))
    assert [r["callDirection"] for r in out.records] == ["internal"]


def test_webex_auto_attendant_answer_is_the_system_not_a_person():
    # Made up: a call answered by an auto attendant menu ("AutomatedAttendantVideo") that rang extension 2000.
    rec = webex(webex_record("R-3", "C-2", "TERMINATING", user_type="AutomatedAttendantVideo",
                             called="2000")).records[0]
    vendor = rec["vendorSpecificFields"]
    assert any(k.endswith(".answeredBy") and v == "system" for k, v in vendor.items())
    assert not any(p.get("role") == "callee" and p.get("extension") == "2000" and p.get("kind") == "person"
                   for p in rec["participants"])


def test_asterisk_newcdrcolumns_file_is_detected_and_its_legs_are_one_call(tmp_path, run):
    # Made up: two 21-column cdr_csv rows (newcdrcolumns=yes) of one call: same linkedid, different uniqueid.
    rows =[["", "5550101", "2000", "from-trunk", "\"Test Caller\" <5550101>", "SIP/trunk-0001", "SIP/2000-0002",
             "Dial", "SIP/2000", "2026-01-05 09:00:00", "2026-01-05 09:00:05", "2026-01-05 09:01:05", "65", "60",
             "ANSWERED", "DOCUMENTATION", "1767603600.10", "", "", "1767603600.10", "1"],
            ["", "5550101", "2000", "from-trunk", "\"Test Caller\" <5550101>", "SIP/2000-0002", "",
             "AppDial", "", "2026-01-05 09:00:00", "2026-01-05 09:00:05", "2026-01-05 09:01:05", "65", "60",
             "ANSWERED", "DOCUMENTATION", "1767603600.11", "", "", "1767603600.10", "2"]]
    f = tmp_path / "Master.csv"
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    f.write_text(buf.getvalue(), encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert "Asterisk" in out + err
    doc = json.loads(out)
    assert doc["view"] == "call" and "call" in doc  # one call: both rows joined on linkedid


def test_sqlite_account_code_is_read_as_accountcode(tmp_path):
    # Made up: a mod_cdr_sqlite table, whose column is named account_code.
    db = tmp_path / "cdr.db"
    con = sqlite3.connect(db)
    con.execute("create table cdr (caller_id_number, destination_number, uuid, account_code)")
    con.execute("insert into cdr values ('5550100', '2002', ?, 'acme')", (UUID_A,))
    con.commit()
    con.close()
    rows = sqlite_records(db.read_bytes())
    assert rows[0]["accountcode"] == "acme"
