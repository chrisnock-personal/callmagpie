"""FreeSWITCH mod_cdr_json, mod_cdr_xml and mod_cdr_sqlite. The same made-up call is written in each
format and must read to the same call. Placeholder numbers, names and UUIDs only. These formats are not
yet checked against real exports: the reader says so when it names them."""
import json
import sqlite3

import pytest

UUID_A = "00000000-0000-4000-8000-000000000011"
UUID_B = "00000000-0000-4000-8000-000000000012"
VARIABLES = {
    "caller_id_name": "Test Caller", "caller_id_number": "5550100", "destination_number": "2002",
    "context": "default", "start_stamp": "2026-01-05 09:00:00", "answer_stamp": "2026-01-05 09:00:05",
    "end_stamp": "2026-01-05 09:01:05", "start_epoch": "1767603600", "answer_epoch": "1767603605",
    "end_epoch": "1767603665", "duration": "65", "billsec": "60", "hangup_cause": "NORMAL_CLEARING",
    "uuid": UUID_A, "bleg_uuid": UUID_B, "read_codec": "PCMA", "write_codec": "PCMA",
}


def as_json():
    return json.dumps({"core-uuid": "00000000-0000-4000-8000-0000000000aa",
                       "callflow": [{"caller_profile": {"caller_id_name": "Test Caller",
                                                        "caller_id_number": "5550100",
                                                        "destination_number": "2002", "context": "default"}}],
                       "variables": VARIABLES})


def as_xml():
    body = "".join(f"<{k}>{v}</{k}>" for k, v in VARIABLES.items())
    return ('<?xml version="1.0"?>\n<cdr core-uuid="00000000-0000-4000-8000-0000000000aa">\n'
            f"<variables>{body}</variables>\n</cdr>\n")


def as_sqlite(path):
    con = sqlite3.connect(path)
    cols = ", ".join(f'"{k}"' for k in VARIABLES)
    con.execute(f"create table cdr ({cols})")
    con.execute(f"insert into cdr values ({', '.join('?' for _ in VARIABLES)})", list(VARIABLES.values()))
    con.commit()
    con.close()


@pytest.fixture
def files(tmp_path):
    (tmp_path / "call.json").write_text(as_json(), encoding="utf-8")
    (tmp_path / "call.xml").write_text(as_xml(), encoding="utf-8")
    as_sqlite(str(tmp_path / "cdr.db"))
    return tmp_path


def call_of(run, path):
    code, out, err = run(path, "--tz", "UTC", "--json")
    assert code == 0, err
    doc = json.loads(out)
    return doc["call"], err


def test_three_formats_read_the_same_call(files, run):
    json_call, _ = call_of(run, files / "call.json")
    xml_call, _ = call_of(run, files / "call.xml")
    db_call, _ = call_of(run, files / "cdr.db")
    assert json_call["callId"] == UUID_A
    assert xml_call == json_call
    assert db_call == json_call


def test_each_format_says_it_is_unverified(files, run):
    for name, label in (("call.json", "mod_cdr_json"), ("call.xml", "mod_cdr_xml"), ("cdr.db", "mod_cdr_sqlite")):
        _, err = call_of(run, files / name)
        assert label in err and "unverified" in err


def test_format_flag_must_match_the_file(files, run):
    code, _, err = run(files / "cdr.db", "--format", "freeswitch-json", "--tz", "UTC")
    assert code != 0 and "SQLite" in err
    code, _, err = run(files / "call.json", "--format", "freeswitch-sqlite", "--tz", "UTC")
    assert code != 0 and "SQLite" in err


def test_a_file_that_is_not_a_database_is_refused_with_the_reason(files, run):
    bad = files / "broken.db"
    bad.write_bytes(b"SQLite format 3\0" + b"\x00" * 40)
    code, _, err = run(bad, "--tz", "UTC")
    assert code != 0 and "SQLite database" in err


def test_json_holding_several_calls_reads_each_call(files, run):
    second = json.loads(as_json())
    second["variables"]["uuid"] = "00000000-0000-4000-8000-000000000021"
    (files / "two.json").write_text(as_json() + "\n" + json.dumps(second) + "\n", encoding="utf-8")
    code, out, err = run(files / "two.json", "--tz", "UTC", "--json")
    assert code == 0, err
    assert json.loads(out)["report"]["records"] == 2
