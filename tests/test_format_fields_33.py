"""Fields from the #33 field reference: FreeSWITCH cc_agent and rates, CUCM codec capabilities
and CMR concealment. Made-up rows only (numbers, names, UUIDs and times are invented)."""
import csv
import io
from datetime import timezone

from callmagpie.convert import convert
from callmagpie.readers import FREESWITCH_COLUMNS, cucm_codec, cucm_quality
from test_samples import validator

QUEUE_COLUMNS = FREESWITCH_COLUMNS + ["cc_queue", "cc_agent", "cc_queue_joined_epoch", "cc_queue_answered_epoch",
                                      "read_rate", "write_rate"]


def fs_row(**kw):
    base = {"caller_id_name": "Test Caller", "caller_id_number": "5550100", "destination_number": "support",
            "context": "default", "start_stamp": "2026-01-05 09:00:00", "answer_stamp": "2026-01-05 09:00:05",
            "end_stamp": "2026-01-05 09:01:05", "duration": "65", "billsec": "60", "hangup_cause": "NORMAL_CLEARING",
            "uuid": "00000000-0000-4000-8000-000000000011", "bleg_uuid": "", "accountcode": "",
            "read_codec": "PCMA", "write_codec": "PCMA", "cc_queue": "support@default", "cc_agent": "",
            "cc_queue_joined_epoch": "1798450000", "cc_queue_answered_epoch": "1798450012",
            "read_rate": "8000", "write_rate": "8000"}
    base.update(kw)
    return base


def freeswitch(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=QUEUE_COLUMNS, extrasaction="ignore")
    w.writerows(rows)
    return convert(io.StringIO(buf.getvalue()), fmt="freeswitch", columns=QUEUE_COLUMNS, tz=timezone.utc)


def test_answered_agent_leg_names_the_agent_from_cc_agent():
    # Queue call answered by agent 1000; cc_agent is the configured agent name 1000@default.
    rec = freeswitch([fs_row(destination_number="1000", cc_agent="1000@default", billsec="50",
                             answer_stamp="2026-01-05 09:00:12")]).records[0]
    callee = next(p for p in rec["participants"] if p["role"] == "callee")
    assert callee["extension"] == "1000"
    assert {"eventType": "connected", "detail": "answered by 1000"}.items() <= next(
        e for e in rec["events"] if e["eventType"] == "connected").items()


def test_agent_name_is_opaque_and_only_the_part_before_at_is_shown():
    from callmagpie.readers import fs_agent
    assert fs_agent({"cc_agent": "1000@default"}, True, "", "") == "1000"
    assert fs_agent({"cc_agent": "Sales Desk"}, True, "", "") == "Sales Desk"
    # An unanswered agent leg does not take the name from cc_agent, and no destination is named.
    assert fs_agent({"cc_agent": "1000@default"}, False, "", "1000") == ""


def test_rates_and_codecs_are_kept_as_vendor_fields():
    rec = freeswitch([fs_row()]).records[0]
    keys = set(rec["vendorSpecificFields"])
    assert any(k.endswith(".read_rate") for k in keys)
    assert any(k.endswith(".write_rate") for k in keys)


def test_hold_time_is_kept_as_a_vendor_field_when_the_template_has_it():
    # hold_accum_seconds (FreeSWITCH, time on hold per call) is only in the CSV when the template names it.
    columns = QUEUE_COLUMNS + ["hold_accum_seconds"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    w.writerow(fs_row(hold_accum_seconds="12"))
    rec = convert(io.StringIO(buf.getvalue()), fmt="freeswitch", columns=columns, tz=timezone.utc).records[0]
    assert any(k.endswith(".hold_accum_seconds") and v == "12" for k, v in rec["vendorSpecificFields"].items())


def test_cucm_codec_names():
    assert cucm_codec("4") == "G.711 u-law 64k"
    assert cucm_codec("11") == "G.729"
    assert cucm_codec("90") == "Opus"
    assert cucm_codec("0") == "no media"
    assert cucm_codec("999") == "codec 999"
    assert cucm_codec("") == ""


CUCM_HEADER = ("cdrRecordType,globalCallID_callManagerId,globalCallID_callId,dateTimeOrigination,"
               "callingPartyNumber,originalCalledPartyNumber,finalCalledPartyNumber,dateTimeConnect,"
               "dateTimeDisconnect,duration,origCause_value,destCause_value,origDeviceName,destDeviceName,"
               "origMediaCap_payloadCapability,destMediaCap_payloadCapability,pkid")
CUCM_TYPES = ",".join(["INTEGER"] * 17)


def cucm(row):
    text = "\n".join([CUCM_HEADER, CUCM_TYPES, row])
    return convert(io.StringIO(text), fmt="cucm", tz=timezone.utc)


def test_cucm_codecs_on_the_participants():
    rec = cucm("1,1,700,1798450000,5550101,1001,1001,1798450002,1798450062,60,16,16,"
               "SEP00000000000A,SEP00000000000B,4,11,00000000-0000-4000-8000-000000000021").records[0]
    assert "codecs" not in rec
    caller, callee = rec["participants"]
    assert caller["device"] == {"audioCodec": "G.711 u-law 64k"}
    assert callee["device"] == {"audioCodec": "G.729"}


def test_cucm_client_matter_code_and_auth_description_are_vendor_fields():
    # Made-up values: a billing code and an authorisation name, carried as vendor fields like the other CUCM columns.
    header = CUCM_HEADER + ",clientMatterCode,authCodeDescription"
    row = ("1,1,702,1798450000,5550101,1001,1001,1798450002,1798450062,60,16,16,"
           "SEP00000000000A,SEP00000000000B,4,4,00000000-0000-4000-8000-000000000023,"
           "CM-0042,Test Auth Team")
    text = "\n".join([header, CUCM_TYPES + ",STRING,STRING", row])
    rec = convert(io.StringIO(text), fmt="cucm", tz=timezone.utc).records[0]
    vendor = rec["vendorSpecificFields"]
    assert any(k.endswith(".clientMatterCode") and v == "CM-0042" for k, v in vendor.items())
    assert any(k.endswith(".authCodeDescription") and v == "Test Auth Team" for k, v in vendor.items())


def test_cucm_remaining_thread_fields_are_vendor_fields():
    # Made-up values: numbers sent out on a trunk, encryption status and endpoint addresses.
    header = CUCM_HEADER + (",outpulsedCallingPartyNumber,outpulsedCalledPartyNumber,callSecuredStatus,"
                            "origIpv4v6Addr,destIpv4v6Addr")
    row = ("1,1,703,1798450000,5550101,1001,1001,1798450002,1798450062,60,16,16,"
           "SEP00000000000A,SEP00000000000B,4,4,00000000-0000-4000-8000-000000000024,"
           "0115550199,0115550100,1,198.51.100.10,198.51.100.20")
    text = "\n".join([header, CUCM_TYPES + ",STRING,STRING,STRING,STRING,STRING", row])
    rec = convert(io.StringIO(text), fmt="cucm", tz=timezone.utc).records[0]
    vendor = rec["vendorSpecificFields"]
    assert any(k.endswith(".outpulsedCallingPartyNumber") and v == "0115550199" for k, v in vendor.items())
    assert any(k.endswith(".outpulsedCalledPartyNumber") and v == "0115550100" for k, v in vendor.items())
    assert any(k.endswith(".callSecuredStatus") and v == "1" for k, v in vendor.items())
    assert any(k.endswith(".origIpv4v6Addr") and v == "198.51.100.10" for k, v in vendor.items())
    assert any(k.endswith(".destIpv4v6Addr") and v == "198.51.100.20" for k, v in vendor.items())
    page = {"data": [rec], "pagination": {"page": 1, "pageSize": 1, "totalPages": 1, "totalRecords": 1}}
    assert [e.message for e in validator(True).iter_errors(page)] == []


def test_cucm_remaining_thread_fields_are_absent_when_blank():
    header = CUCM_HEADER + (",outpulsedCallingPartyNumber,outpulsedCalledPartyNumber,callSecuredStatus,"
                            "origIpv4v6Addr,destIpv4v6Addr")
    row = ("1,1,704,1798450000,5550101,1001,1001,1798450002,1798450062,60,16,16,"
           "SEP00000000000A,SEP00000000000B,4,4,00000000-0000-4000-8000-000000000025,,,,,")
    text = "\n".join([header, CUCM_TYPES + ",STRING,STRING,STRING,STRING,STRING", row])
    rec = convert(io.StringIO(text), fmt="cucm", tz=timezone.utc).records[0]
    keys = set(rec["vendorSpecificFields"])
    for name in ("outpulsedCallingPartyNumber", "outpulsedCalledPartyNumber", "callSecuredStatus",
                 "origIpv4v6Addr", "destIpv4v6Addr"):
        assert not any(k.endswith("." + name) for k in keys)


def test_cucm_codecs_pass_the_schema():
    rec = cucm("1,1,700,1798450000,5550101,1001,1001,1798450002,1798450062,60,16,16,"
               "SEP00000000000A,SEP00000000000B,4,11,00000000-0000-4000-8000-000000000021").records[0]
    page = {"data": [rec], "pagination": {"page": 1, "pageSize": 1, "totalPages": 1, "totalRecords": 1}}
    assert [e.message for e in validator(True).iter_errors(page)] == []


def test_cucm_no_media_side_is_named_and_missing_codec_is_absent():
    rec = cucm("1,1,701,1798450000,5550101,1001,1001,1798450002,1798450062,60,16,16,"
               "SEP00000000000A,SEP00000000000B,0,,00000000-0000-4000-8000-000000000022").records[0]
    assert "codecs" not in rec
    caller, callee = rec["participants"]
    assert "device" not in caller or "audioCodec" not in caller["device"]  # "no media" is not a codec
    assert "device" not in callee or "audioCodec" not in callee["device"]


def test_cmr_concealment_keys_are_read_with_spaces_and_optional_keys():
    quality = io.StringIO("cdrRecordType,globalCallID_callManagerId,globalCallID_callId,callIdentifier,varVQMetrics\n"
                          "2,1,700,1,\"MLQKav=4.1000;CCR=0.0120;ICR=0.0000; CS=4;SCS=1\"\n"
                          "2,1,701,2,\"MLQKav=3.9000;CCR=1.7;CS=-2\"\n")
    out = cucm_quality(quality)
    # Key is (callManagerId, callIdentifier).
    good = out[("1", "1")]
    assert good["concealmentRatio"] == 0.012
    assert good["concealedSeconds"] == 4.0
    assert good["severelyConcealedSeconds"] == 1.0
    assert good["mosScore"] == 4.1
    bad = out[("1", "2")]
    assert "concealmentRatio" not in bad and "concealedSeconds" not in bad
    assert bad["mosScore"] == 3.9
