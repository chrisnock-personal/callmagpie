"""Asterisk CDR: a call that only a menu answered is not a person's answered call (#30), and talk
time is the PBX's billable seconds, not end minus answer from truncated timestamps (#31)."""
import json

import pytest

TABLE_HEADER = ("calldate\tclid\tsrc\tdst\tdcontext\tchannel\tdstchannel\tlastapp\tlastdata\tduration\tbillsec\t"
                "disposition\tamaflags\taccountcode\tuniqueid\tuserfield\tdid\trecordingfile\tcnum\tcnam\t"
                "outbound_cnum\toutbound_cnam\tdst_cnam\tlinkedid\tpeeraccount\tsequence\n")


def table_row(calldate, dst, dstchannel, lastapp, duration, billsec, uid, sequence):
    cols = [calldate, '"Phone 4" <214>', "214", dst, "from-internal", "PJSIP/214-00000014", dstchannel,
            lastapp, "", str(duration), str(billsec), "ANSWERED", "3", "", uid, "", "", "", "214", "Phone 4",
            "", "", "", uid, "", str(sequence)]
    return "\t".join(cols) + "\n"


def csv_row(start, answer, end, dstchannel, lastapp, duration, billsec, uid):
    # cdr_csv (Master.csv): no header; start, answer and end are whole-second timestamps.
    cols = ['""', "01632960011", "600", "from-internal", '"Phone 4" <214>', "PJSIP/214-00000014", dstchannel,
            lastapp, "", start, answer, end, str(duration), str(billsec), "ANSWERED", "DOCUMENTATION", uid, ""]
    return ",".join(cols) + "\n"


@pytest.fixture
def cdr(tmp_path):
    def make(text, name="cdr.txt"):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return str(path)
    return make


def test_menu_only_call_with_a_dialled_channel_counts_as_ivr_only(cdr, run):
    # The menu ran on the extension's channel (WaitExten), then the call ended: no person answered.
    path = cdr(TABLE_HEADER + table_row("2026-12-20 09:20:16", "9003", "PJSIP/9003-0000002b", "WaitExten",
                                        45, 40, "1797758416.199", 157))
    code, out, _ = run(path, "--tz", "Europe/London", "--json")
    assert code == 0
    call = json.loads(out)["call"]
    assert call["outcome"] == "system"
    assert call["answeredBy"] == "a menu or announcement, not a person"


def test_menu_only_call_is_not_listed_as_who_handled_calls(cdr, run):
    menu = table_row("2026-12-20 09:20:16", "9003", "PJSIP/9003-0000002b", "WaitExten", 45, 40, "1797758416.199", 157)
    person = table_row("2026-12-20 09:06:20", "600", "PJSIP/211-00000015", "Dial", 41, 33, "1797757580.134", 101)
    code, out, _ = run(cdr(TABLE_HEADER + menu + person), "--tz", "Europe/London", "--json")
    assert code == 0
    report = json.loads(out)["report"]
    assert report["byDirection"]["internal"]["system"] == 1
    assert report["byDirection"]["internal"]["answered"] == 1
    assert [a["who"] for a in report["topAnswerers"]] == ["211"]


def test_a_phone_that_answered_is_still_a_person(cdr, run):
    path = cdr(TABLE_HEADER + table_row("2026-12-20 09:06:20", "600", "PJSIP/211-00000015", "Dial",
                                        41, 33, "1797757580.134", 101))
    code, out, _ = run(path, "--tz", "Europe/London", "--json")
    assert code == 0
    assert json.loads(out)["call"]["outcome"] == "answered"


@pytest.mark.parametrize("billsec", [33, 32, 30])
def test_talk_time_is_the_pbx_billable_seconds(cdr, run, billsec):
    # Answer 09:06:27 and end 09:07:01 are truncated timestamps: end minus answer is 34 s, but the PBX billed `billsec`.
    start, answer, end = "2026-12-20 09:06:20", "2026-12-20 09:06:27", "2026-12-20 09:07:01"
    path = cdr(csv_row(start, answer, end, "PJSIP/211-00000015", "Dial", 41, billsec, "1797757580.134"), "Master.csv")
    code, out, _ = run(path, "--tz", "Europe/London", "--json")
    assert code == 0
    parts = {p["part"]: p["seconds"] for p in json.loads(out)["call"]["parts"]}
    assert parts["Talking"] == billsec
