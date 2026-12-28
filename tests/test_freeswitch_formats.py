"""FreeSWITCH mod_cdr_json, mod_cdr_xml and mod_cdr_sqlite. The same made-up call is written in each
format and must read to the same call. Placeholder numbers, names and UUIDs only. These formats are not
yet checked against real exports: the reader says so when it names them."""
import json
import sqlite3

import pytest

CAN_READ_SQLITE = hasattr(sqlite3.Connection, "deserialize")  # Python 3.11 or newer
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
    assert json_call["callId"] == UUID_A
    assert xml_call == json_call
    if CAN_READ_SQLITE:
        assert call_of(run, files / "cdr.db")[0] == json_call


def test_each_format_says_it_is_unverified(files, run):
    for name, label in (("call.json", "mod_cdr_json"), ("call.xml", "mod_cdr_xml"), ("cdr.db", "mod_cdr_sqlite")):
        if name == "cdr.db" and not CAN_READ_SQLITE:
            continue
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


def encoded_variables():
    # mod_cdr_json and mod_cdr_xml URL-encode the values: a space is %20 and a colon is %3A.
    from urllib.parse import quote
    return {k: quote(v, safe="") for k, v in VARIABLES.items()}


def test_url_encoded_json_and_xml_read_the_same_call_as_plain_values(files, run):
    plain, _ = call_of(run, files / "call.json")
    encoded = json.loads(as_json())
    encoded["variables"] = encoded_variables()
    encoded["callflow"][0]["caller_profile"]["caller_id_name"] = "Test%20Caller"
    (files / "encoded.json").write_text(json.dumps(encoded), encoding="utf-8")
    body = "".join(f"<{k}>{v}</{k}>" for k, v in encoded_variables().items())
    (files / "encoded.xml").write_text(
        '<?xml version="1.0"?>\n<cdr core-uuid="00000000-0000-4000-8000-0000000000aa">\n'
        f"<variables>{body}</variables>\n</cdr>\n", encoding="utf-8")
    json_call, _ = call_of(run, files / "encoded.json")
    xml_call, _ = call_of(run, files / "encoded.xml")
    assert json_call == plain
    assert xml_call == plain
    assert json_call["started"].startswith("2026-01-05T09:00:00")


def test_xml_caller_profile_is_the_first_call_flows_own(files, run):
    # A nested originator profile must not replace the call's own caller names.
    nested = ('<cdr core-uuid="00000000-0000-4000-8000-0000000000aa">'
              "<callflow><caller_profile><caller_id_name>Test Caller</caller_id_name>"
              "<caller_id_number>5550100</caller_id_number><destination_number>2002</destination_number>"
              "<context>default</context>"
              "<originator_caller_profile><caller_id_name>Someone Else</caller_id_name>"
              "<caller_id_number>5550999</caller_id_number></originator_caller_profile>"
              "</caller_profile></callflow>"
              f"<variables>{''.join(f'<{k}>{v}</{k}>' for k, v in VARIABLES.items() if k not in ('caller_id_name', 'caller_id_number', 'destination_number', 'context'))}</variables>"
              "</cdr>")
    (files / "nested.xml").write_text(nested, encoding="utf-8")
    plain, _ = call_of(run, files / "call.json")
    xml_call, _ = call_of(run, files / "nested.xml")
    assert xml_call == plain


def test_a_json_list_with_sqlite_style_keys_is_not_called_sqlite(files, run):
    rows = [{k: v for k, v in VARIABLES.items()}]
    (files / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
    code, _, err = run(files / "rows.json", "--tz", "UTC")
    assert code != 0
    assert "mod_cdr_sqlite" not in err


@pytest.mark.skipif(CAN_READ_SQLITE, reason="only Python 3.10 cannot read an SQLite file")
def test_older_python_refuses_an_sqlite_file_with_the_reason(files, run):
    code, _, err = run(files / "cdr.db", "--tz", "UTC")
    assert code != 0 and "Python 3.11 or newer" in err
