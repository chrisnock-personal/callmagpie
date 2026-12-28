"""What a person meets: one call, unclear files, missing columns, masking, outputs."""
import io
import json
import os
import pathlib
import subprocess
import sys

import pytest
from samples import CASES, EXAMPLES, ROOT, argv

ASTERISK, FREESWITCH = EXAMPLES / "Master.csv", EXAMPLES / "freeswitch-Master.csv"
GENERIC, MAP = EXAMPLES / "generic-export.csv", EXAMPLES / "generic-map.json"
ANSWERED = ('"","01632960011","201","from-trunk","""Alex Example"" <01632960011>","PJSIP/trunk-00000001",'
            '"PJSIP/201-00000002","Dial","PJSIP/201,20","2026-07-14 09:05:00","2026-07-14 09:05:12",'
            '"2026-07-14 09:06:12","72","60","ANSWERED","DOCUMENTATION","1784019900.1",""\n')
UNANSWERED = ANSWERED.replace('"2026-07-14 09:05:12"', '""').replace("09:06:12", "09:05:20").replace(
    '"72","60","ANSWERED"', '"20","0","NO ANSWER"')


@pytest.fixture
def file(tmp_path):
    def make(text, name="calls.csv"):
        path = tmp_path / name
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return path
    return make


# ---------- one call ----------

def test_single_answered_call_opens_the_step_view(file, run):
    code, out, err = run(file(ANSWERED), "--tz", "UTC")
    assert code == 0 and "Read as Asterisk Master.csv" in err
    assert "Who called    01632960011, Alex Example" in out
    assert "Who answered  201" in out
    assert "201 answered" in out and "Call ended" in out
    assert "Before a person answered          12s" in out and "1m00s" in out
    assert "Sound         not in the export" in out


def test_single_unanswered_call(file, run):
    code, out, _ = run(file(UNANSWERED), "--tz", "UTC")
    assert code == 0
    assert "not answered" in out and "Who answered  nobody" in out
    assert "Talking" not in out and "201 answered" not in out


def test_one_call_out_of_many_also_by_the_id_of_a_row(run):
    code, out, _ = run(EXAMPLES / "cucm-cdr.csv", "--call", "1-1002")
    assert code == 0 and out.startswith("Call 1-1002") and "abandoned in a queue" in out


def test_unknown_call_id(run):
    code, out, err = run(ASTERISK, "--call", "nope")
    assert (code, out) == (2, "") and "no call with id 'nope'" in err


def test_unknown_answer_time_is_not_made_up(run):
    code, out, _ = run(EXAMPLES / "freepbx-live-cdr.txt", "--tz", "UTC", "--call", "1797757628.148")
    assert code == 0
    assert "answered, time not known" in out and "Before a person answered          not known" in out


def test_estimates_are_labelled(run):
    assert "(estimated)" in run(EXAMPLES / "cucm-cdr.csv", "--call", "1-1002")[1]


def test_list_shows_ids_and_no_length_for_abandoned(run):
    _, out, _ = run(GENERIC, "--map", MAP, "--tz", "UTC", "--list")
    assert "abandoned  [C-1002]" in out and "answered  6m00s  [C-1001]" in out


# ---------- recognising the file ----------

@pytest.mark.parametrize("text", [
    "a,b,c\n1,2,3\n",
    "just some words\n",
    "Start,From,To,Result\n2026-07-14 09:00:00,201,202,ok\n",
    ANSWERED + "one,odd,row\n",                              # one row that does not fit
    ANSWERED.replace('"1784019900.1"', '""'),                # no uniqueid to join rows by
    ANSWERED.replace('"ANSWERED"', '"HELLO"'),
])
def test_unclear_file_is_refused(text, file, run):
    code, out, err = run(file(text))
    assert (code, out) == (2, "") and "--format" in err


def test_refusal_shows_columns_with_samples_but_hides_them_with_mask(run):
    _, _, err = run(GENERIC)
    assert "From: +12025550101" in err and "--map" in err
    _, _, err = run(GENERIC, "--mask")
    assert "From" in err and "2025550101" not in err


def test_first_row_with_a_call_in_it_is_not_shown_as_column_names(file, run):
    _, _, err = run(file(ANSWERED + "one,odd,row\n"))
    assert "01632960011" not in err


@pytest.mark.parametrize("name, hint", [
    ("cucm-cmr.csv", "--cmr"), ("freeswitch-live-rich-Master.csv", "--columns"),
    ("generic-map.json", "JSON"), ("asterisk-live-queue_log.txt", "--format")])
def test_other_files_get_a_fitting_hint(name, hint, run):
    code, out, err = run(EXAMPLES / name)
    assert (code, out) == (2, "") and hint in err


def test_format_option(file, run):
    code, out, err = run(FREESWITCH, "--format", "asterisk")
    assert (code, out) == (2, "") and "Is --format asterisk right for this file?" in err
    code, out, _ = run(file(ANSWERED.replace('"1784019900.1"', '""')), "--format", "asterisk", "--tz", "UTC")
    assert code == 0 and "Who answered  201" in out


def test_spreadsheet_and_other_encodings_are_refused(file, run):
    for data, word in ((b"PK\x03\x04rest", "spreadsheet"), ("a,b\n".encode("utf-16"), "UTF-8"), (b"\xff\xfe\xfd", "UTF-8")):
        code, out, err = run(file(data))
        assert (code, out) == (2, "") and word in err


def test_byte_order_mark_is_accepted(file, run):
    assert run(file(b"\xef\xbb\xbf" + ANSWERED.encode()), "--tz", "UTC")[0] == 0


# ---------- empty input ----------

@pytest.mark.parametrize("text", ["", "\n \n", "calldate,src,dst,duration,billsec,disposition,uniqueid\n"])
def test_no_calls(text, file, run):
    code, out, err = run(file(text))
    assert (code, out) == (1, "") and err.startswith(("error:", "Read as"))
    assert "empty" in err or "no calls" in err


def test_missing_file(tmp_path, run):
    assert run(tmp_path / "none.csv")[0] == 2


# ---------- column maps ----------

def test_missing_mapped_column(run):
    code, out, err = run(GENERIC, "--map", MAP, "--map", "agent=Operator")
    assert (code, out) == (2, "") and "Operator" in err


def test_unknown_map_field_and_bad_map_file(file, run):
    assert run(GENERIC, "--map", MAP, "--map", "colour=From")[0] == 2
    for text in ("{oops", "[1]", '{"start": 5}'):
        code, _, err = run(GENERIC, "--map", file(text, "bad.json"))
        assert code == 2 and "bad.json" in err


def test_preview_shows_matches_first_calls_and_unused_columns(run):
    code, out, _ = run(GENERIC, "--map", MAP, "--tz", "-05:00", "--preview", "--rows", "2")
    assert code == 0
    assert "caller <- From: +12025550101" in out and "Caller Abandoned -> abandoned" in out
    assert "First 2 of 5 calls" in out and "[C-1002]" in out and "[C-1003]" not in out
    code, out, _ = run(GENERIC, "--map", "start=Started", "--time-format", "%m/%d/%Y %I:%M:%S %p", "--preview")
    assert code == 0 and "Columns not used: Call ID" in out


def test_outcome_words_that_are_not_known_are_pointed_out(file, run):
    path = file("When,Result\n2026-07-14 09:00:00,Zonk\n")
    _, out, _ = run(path, "--map", "start=When", "--map", "state=Result", "--preview")
    assert "Zonk -> NOT KNOWN" in out


def test_impossible_quality_values_are_left_out(file, run):
    path = file("When,MOS,Loss\n2026-07-14 09:00:00,99,nan\n2026-07-14 09:01:00,4.1,0.5\n")
    code, out, err = run(path, "--map", "start=When", "--map", "mos=MOS", "--map", "loss=Loss", "--open-cdr", "-")
    page = json.loads(out)  # a nan would have failed here
    assert code == 0 and "warning" in err
    assert "99" not in json.dumps([r.get("qosInfo") for r in page["data"]])


def test_identical_rows_keep_separate_ids(file, run):
    path = file("When,From\n" + "2026-07-14 09:00:00,201\n" * 3)
    code, out, err = run(path, "--map", "start=When", "--map", "caller=From", "--open-cdr", "-")
    ids = [r["callId"] for r in json.loads(out)["data"]]
    assert code == 0 and len(set(ids)) == 3 and "warning" in err


# ---------- time zones ----------

@pytest.mark.parametrize("tz", [["--tz", "-05:00"], ["--tz=-05:00"], ["--tz", "America/Bogota"]])
def test_offsets_with_a_minus_sign(tz, run):
    code, out, _ = run(GENERIC, "--map", MAP, *tz, "--open-cdr", "-")
    assert code == 0 and json.loads(out)["data"][0]["interactionStartTime"].startswith("2026-03-02T14:00:00")


def test_no_time_zone_is_said(run):
    assert "no --tz given" in run(ASTERISK)[2]
    assert run(ASTERISK, "--tz", "Nowhere/None")[0] == 2


# ---------- masking ----------

@pytest.mark.parametrize("name", CASES)
def test_mask_hides_outside_numbers_everywhere(name, run):
    _, out, _ = run(*argv(name), "--open-cdr", "-")
    records = json.loads(out)["data"]
    numbers = {p["extension"] for r in records for p in r["participants"]
               if len("".join(c for c in p["extension"] if c.isdigit())) > 5}
    assert numbers or name.startswith("freepbx")  # that sample has internal calls only
    views = [[], ["--json"], ["--list"], ["--preview", "--rows", "99"]]
    views += [["--call", r["callId"], *j] for r in records for j in ([], ["--json"])]
    for view in views:
        code, out, err = run(*argv(name), *view, "--mask")
        assert code == 0
        assert [n for n in numbers if n in out + err] == []


def test_mask_keeps_staff_names_and_extensions(run):
    _, out, _ = run(GENERIC, "--map", MAP, "--tz", "UTC", "--list", "--mask")
    assert "agent-07 -> agent-12" in out and "-> Support" in out and "*********101" in out


def test_mask_hides_an_outside_callers_name(file, run):
    path = file(ANSWERED)
    assert "Alex Example" in run(path)[1]
    for view in ([], ["--json"], ["--list"], ["--preview"]):
        assert "Alex" not in run(path, *view, "--mask")[1]


def test_mask_and_open_cdr_do_not_mix(tmp_path, run):
    code, _, err = run(ASTERISK, "--mask", "--open-cdr", tmp_path / "o.json")
    assert code == 2 and "masked" in err and not list(tmp_path.iterdir())


# ---------- outputs ----------

def test_json_report_and_warnings(run):
    code, out, _ = run(ASTERISK, "--json")
    doc = json.loads(out)
    assert code == 0 and doc["view"] == "report" and doc["format"] == "asterisk" and doc["warnings"]


def test_named_outputs_are_the_only_files_written(tmp_path, run):
    code, out, _ = run(ASTERISK, "--tz", "UTC", "-o", tmp_path / "r.txt", "--open-cdr", tmp_path / "c.json")
    assert (code, out) == (0, "")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["c.json", "r.txt"]
    assert json.loads((tmp_path / "c.json").read_text())["data"] and (tmp_path / "r.txt").read_text()


def test_inputs_are_never_written_over(file, tmp_path, run):
    path = file(ANSWERED)
    os.symlink(path, tmp_path / "link.csv")
    for out in (path, tmp_path / "link.csv"):
        for option in ("-o", "--open-cdr"):
            code, _, err = run(path, option, out)
            assert code == 2 and "refusing" in err
    assert run(path, "-o", tmp_path / "x", "--open-cdr", tmp_path / "x")[0] == 2
    assert path.read_text() == ANSWERED


def test_control_characters_do_not_reach_the_terminal(file, run):
    _, out, err = run(file(ANSWERED.replace("Alex", "Al\x1b[2Jex")), "--tz", "UTC")
    assert "Example" in out and "\x1b" not in out + err


def test_pasted_input(monkeypatch, run):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(ANSWERED.encode())))
    code, out, _ = run("-", "--tz", "UTC")
    assert code == 0 and "Who answered  201" in out


# ---------- ground rules ----------

WATCH = """
import os, pathlib, sys
events = []
def hook(name, args):
    if name.startswith(("socket.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "urllib.", "http.")):
        events.append((name, str(args)))
    elif name in ("os.mkdir", "os.remove", "os.rename", "os.rmdir", "shutil.copyfile", "tempfile.mkstemp"):
        events.append((name, str(args)))
    elif name == "open" and (set(str(args[1] or "")) & set("wax+") or (args[2] or 0) & (os.O_WRONLY | os.O_RDWR)):
        events.append((name, str(args)))
sys.path.insert(0, sys.argv[1])
sys.addaudithook(hook)
from callmagpie import cli
code = cli.main(sys.argv[2:])
third = sorted({n.partition(".")[0] for n in sys.modules} - set(sys.stdlib_module_names) - {"callmagpie", "__main__"})
sys.stderr.write(f"\\nWATCH {code} {events} {third}")
"""


def watch(tmp_path, *args):
    # -S -I: without site-packages, so anything but the standard library would fail to import
    done = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", WATCH, str(ROOT), *map(str, args)], cwd=tmp_path,
                          capture_output=True, text=True, encoding="utf-8")
    assert "WATCH" in done.stderr, done.stderr
    return done.stderr.rsplit("WATCH ", 1)[1]


@pytest.mark.parametrize("name", CASES)
def test_no_network_no_files_and_standard_library_only(name, tmp_path):
    for view in ([], ["--json"], ["--list"], ["--preview"], ["--open-cdr", "-"]):
        assert watch(tmp_path, *argv(name), *view) == "0 [] []"
    assert not list(tmp_path.iterdir())


def test_the_watch_notices_a_written_file(tmp_path):
    assert "r.txt" in watch(tmp_path, ASTERISK, "-o", tmp_path / "r.txt")


def test_no_network_module_is_imported():
    for path in pathlib.Path(ROOT, "callmagpie").glob("*.py"):
        if path.name == "web.py":
            continue  # it listens for the browser; test_web.py checks that it calls nobody
        text = path.read_text(encoding="utf-8")
        banned = ("import socket", "import urllib", "import http", "import ssl")
        if path.name != "readers.py":  # readers.py reads a mod_cdr_sqlite file in memory (never written)
            banned += ("sqlite3",)
        assert not [m for m in banned if m in text]


# ---------- a column map: who answered, and a phone in a queue that rang unanswered ----------

HEADER = "G,S,A,E,F,T,Who,R,Q\n"
MAPPED = ["--map", "group=G", "--map", "start=S", "--map", "answer=A", "--map", "end=E",
          "--map", "caller=F", "--map", "callee=T", "--map", "agent=Who", "--map", "state=R",
          "--map", "queue=Q", "--states", "Yes=ended,No=missed", "--tz", "UTC"]


def test_agent_named_in_the_export_is_not_called_unnamed(file, run):
    text = HEADER + "1,2026-12-01 10:00:00,2026-12-01 10:00:05,2026-12-01 10:01:00,+441632960001,201,201,Yes,Reception\n"
    code, out, _ = run(file(text, "named.csv"), *MAPPED)
    assert code == 0
    assert "Who answered  201\n" in out
    assert "the number dialled" not in out and "names the number dialled" not in out


def test_unnamed_answer_on_the_dialled_number_still_says_so(file, run):
    text = HEADER + "1,2026-12-01 10:00:00,2026-12-01 10:00:05,2026-12-01 10:01:00,+441632960001,201,,Yes,Reception\n"
    code, out, _ = run(file(text, "unnamed.csv"), *MAPPED)
    assert code == 0
    assert "(the number dialled; the export does not name the person or phone)" in out
    assert "the export names the number dialled" in out


def test_report_does_not_note_named_agents_as_dialled_only(file, run):
    text = HEADER + ("1,2026-12-01 10:00:00,2026-12-01 10:00:05,2026-12-01 10:01:00,+441632960001,201,201,Yes,Reception\n"
                     "2,2026-12-01 11:00:00,2026-12-01 11:00:05,2026-12-01 11:01:00,+441632960002,201,201,Yes,Reception\n")
    code, out, _ = run(file(text, "named-many.csv"), *MAPPED)
    assert code == 0 and "2 calls" in out
    assert "name only the number dialled" not in out


def test_phone_in_a_queue_that_rang_unanswered_is_shown(file, run):
    text = HEADER + ("1,2026-12-01 10:00:00,,2026-12-01 10:00:15,+441632960001,202,,No,Reception\n"
                     "1,2026-12-01 10:00:15,2026-12-01 10:00:19,2026-12-01 10:01:00,+441632960001,203,203,Yes,Reception\n")
    code, out, _ = run(file(text, "queue-rang.csv"), *MAPPED)
    assert code == 0
    assert "What rang     202: not answered (15s)\n              203: answered after 4s\n" in out
    assert "Who answered  203\n" in out


def test_abandoned_queue_row_does_not_claim_a_phone_rang(file, run):
    text = HEADER + "1,2026-12-01 10:00:00,,2026-12-01 10:00:20,+441632960001,+441632960100,,Abandoned,Reception\n"
    code, out, _ = run(file(text, "abandoned.csv"), *MAPPED)
    assert code == 0
    assert "What rang     not in the export\n" in out
    assert "abandoned in a queue" in out


def test_queue_wait_is_not_shown_as_ringing_time(file, run):
    text = "G,S,A,E,F,T,Who,R,Q,W\n1,2026-12-01 10:00:00,,2026-12-01 10:00:30,+441632960001,202,,No,Reception,12\n"
    code, out, _ = run(file(text, "queue-wait.csv"), *MAPPED, "--map", "queueWait=W")
    assert code == 0
    assert "What rang     202: not answered\n" in out
    assert "Waiting in the queue" in out and "12s" in out


# A caller reaches a menu extension: the menu (Background) answers on a channel that has a dialled party, and
# the call ends with no agent reached. It must count as an IVR/announcement call, not as a person's answer (#30).
MENU_ONLY = ('"","01632960011","9003","from-trunk","""Alex Example"" <01632960011>","PJSIP/trunk-00000001",'
             '"PJSIP/9003-00000002","Answer","","2026-07-14 09:05:00","2026-07-14 09:05:01",'
             '"2026-07-14 09:06:05","65","64","ANSWERED","DOCUMENTATION","1784019900.1",""\n')


def test_menu_only_call_is_counted_as_ivr_not_as_a_person(file, run):
    second = MENU_ONLY.replace("09:05:00", "09:10:00").replace("09:05:01", "09:10:01").replace(
        "09:06:05", "09:11:05").replace("1784019900.1", "1784019900.2")
    code, out, _ = run(file(MENU_ONLY + second), "--tz", "UTC", "--json")
    assert code == 0
    report = json.loads(out)["report"]
    assert report["inbound"]["systemOnly"] == 2 and report["inbound"]["answered"] == 0
    assert report["topAnswerers"] == []


# ---------- a --states entry with no "=" is refused, not dropped (#20) ----------

def test_states_entry_without_equals_is_refused(file, run):
    text = HEADER + "1,2026-12-01 10:00:00,2026-12-01 10:00:05,2026-12-01 10:01:00,+441632960001,201,201,Picked,Reception\n"
    args = [a if a != "Yes=ended,No=missed" else "Yes=ended,Picked" for a in MAPPED]
    code, out, err = run(file(text, "bad-states.csv"), *args, "--list")
    assert code != 0
    assert 'entry "Picked" needs the form VALUE=OUTCOME' in err + out
    assert "Who answered" not in out
