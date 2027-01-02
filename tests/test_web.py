"""The web page: the same figures as the command line, nothing kept, and text from a file only ever shown."""
import http.client
import json
import os
import re
import subprocess
import sys
import threading

import pytest
from samples import CASES, EXAMPLES, RICH, ROOT, argv, leaves, read

from callmagpie import cli, match, pages, web
from callmagpie.report import analyse

FERNLEIGH = EXAMPLES / "fernleigh-calls.csv"
MAP = json.loads((EXAMPLES / "fernleigh-map.json").read_text())
EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>'


@pytest.fixture(scope="module")
def server():
    s = web.make_server(port=0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_port
    s.shutdown()
    s.server_close()


def pack(settings, files):
    files = {k: files[k] for k in web.FILES if k in files}
    return json.dumps({**settings, "sizes": {k: len(v) for k, v in files.items()}}).encode() + b"\n" + b"".join(files.values())


def send(port, path, body, headers=None, method="POST"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request(method, path, body, {"Content-Type": "application/x-callmagpie", **(headers or {})})
    r = c.getresponse()
    return r.status, r.headers, r.read()


def step(port, settings, calls, **extra):
    status, _, body = send(port, "/step", pack(settings, {"calls": calls, **extra}))
    return status, json.loads(body)


def by_map(m):
    m = dict(m)
    return {"states": m.pop("states", {}), "timeFormat": m.pop("timeFormat", ""), "map": m}


def request(name):
    """(settings, files) that a person would give for a sample."""
    a = cli.build_parser().parse_args(argv(name))
    settings = {"tz": a.tz}
    files = {"calls": open(a.input, "rb").read()}
    if a.map:
        settings.update(by_map(json.load(open(a.map[0]))))
    if a.columns:
        settings["columns"] = a.columns
    if a.voicemail:
        settings["voicemail"] = "8000, CiscoUM*"
    for key, path in (("cmr", a.cmr), ("queueLog", a.queue_log)):
        if path:
            files[key] = open(path, "rb").read()
    return settings, files


# ---------- the same figures as the command line ----------

@pytest.mark.parametrize("name", CASES)
def test_figures_match_the_command_line(name, server, run):
    settings, files = request(name)
    calls, report = read(name)
    r = web.read(web.clean(settings), files)
    assert leaves(json.loads(json.dumps(analyse(r.calls.records, r.tz, internal=r.internal)))) == leaves(report)
    # over HTTP: the same calls, and the same figures on the screen and in the report
    status, _, body = send(server, "/download", pack({**settings, "kind": "open-cdr"}, files))
    assert status == 200 and json.loads(body) == json.loads(run(*argv(name), "--open-cdr", "-")[1])
    status, page = step(server, {**settings, "step": "result"}, files.pop("calls"), **files)
    assert status == 200 and len(page["calls"]) == report["records"]
    i = report.get("inbound")
    if i is None:  # every call in the file is internal
        assert f'<strong class="">{report["records"]}</strong>' in page["html"]
        return
    for shown in (f"<strong class=\"\">{i['answerRatePercent']:.0f}%</strong>", f"{i['answered']} of {i['total']} calls",
                  f">{i['missed']}</strong>", f">{i['abandoned']}</strong>"):
        assert shown in page["html"]


@pytest.mark.parametrize("name", CASES)
def test_the_page_does_not_speak_command_line(name, server):
    settings, files = request(name)
    calls = files.pop("calls")
    for where in ("confirm", "result"):
        html = step(server, {**settings, "step": where}, calls, **files)[1]["html"]
        assert not re.search(r"--[a-z]", html)
    ids = [c["id"] for c in step(server, {**settings, "step": "result"}, calls, **files)[1]["calls"]]
    for one in ids[:25]:
        status, page = step(server, {**settings, "step": "call", "call": one}, calls, **files)
        assert status == 200 and one in page["html"] and not re.search(r"--[a-z]", page["html"])


def test_known_formats_skip_the_matching_step(server):
    for name in ("asterisk", "freepbx-live", "freeswitch", "cucm"):
        assert step(server, {"step": "start"}, request(name)[1]["calls"])[1]["step"] == 3


# ---------- an unknown file ----------

def test_columns_are_guessed_and_the_unsure_ones_marked(server):
    status, page = step(server, {"step": "start"}, FERNLEIGH.read_bytes())
    assert (status, page["step"]) == (200, 2)
    s = page["settings"]
    assert s["map"] == by_map(MAP)["map"] and s["states"] == MAP["states"] and s["timeFormat"] == MAP["timeFormat"]
    assert "07700 900605" in page["html"] and "Not used: Cost." in page["html"]
    # three columns, the order of day and month, and three outcome words that are not standard
    assert page["html"].count('class="unsure"') == 7 and "7 need your eye" in page["html"]
    # the guess gives the figures of the map written by hand
    result = step(server, {**s, "step": "result", "tz": "Europe/London"}, FERNLEIGH.read_bytes())[1]["html"]
    assert "96 of 580 incoming calls went unanswered. 08:00 and 09:00 lost the most." in result


def test_a_saved_map_skips_matching_and_works_on_the_command_line_too(server, run, tmp_path):
    settings = {**step(server, {"step": "start"}, FERNLEIGH.read_bytes())[1]["settings"], "queueNumbers": ["600"]}
    status, headers, body = send(server, "/download", pack({**settings, "kind": "map"}, {"calls": FERNLEIGH.read_bytes()}))
    assert status == 200 and "callmagpie-map.json" in headers["Content-Disposition"]
    saved = json.loads(body)
    assert saved == {**MAP, "queueNumbers": "600"}
    again = {**by_map(saved), "queueNumbers": saved["queueNumbers"], "step": "start"}
    again["map"].pop("queueNumbers")
    assert step(server, again, FERNLEIGH.read_bytes())[1]["step"] == 3
    (tmp_path / "m.json").write_bytes(body)
    assert "Inbound answer rate: 83.4% (484 of 580" in run(FERNLEIGH, "--map", tmp_path / "m.json")[1]
    other = step(server, again, b"When,Who\n2026-12-07 08:00:00,5\n")[1]
    assert other["step"] == 2 and "not in this file" in other["html"]


def test_a_wrong_choice_comes_back_to_the_columns_with_the_reason(server):
    for start in ("From", ""):
        m = {k: v for k, v in {**by_map(MAP)["map"], "start": start}.items() if v}
        status, page = step(server, {"step": "confirm", "map": m}, FERNLEIGH.read_bytes())
        assert (status, page["step"]) == (200, 2)
        assert ("cannot read the times in “From”" if start else "Choose the column that says when the call started") in page["html"]


def test_dates_that_fit_both_orders_are_never_read_silently(server):
    text = b"Date,From,To\n01/05/2026 10:00:00,0201,201\n12/05/2026 09:00:00,0202,201\n07/12/2026 11:00:00,0203,201\n"
    page = step(server, {"step": "start"}, text)[1]
    assert page["step"] == 2 and "How dates are written" in page["html"]
    # a column map without a date order skips the matching screen
    m = {"map": {"start": "Date", "caller": "From", "callee": "To"}}
    page = step(server, {**m, "step": "start"}, text)[1]
    assert page["step"] == 3 and "Please check the dates" in page["html"]
    assert "1 May 2026 (day first)" in page["html"] and "5 January 2026 (month first)" in page["html"]
    page = step(server, {**m, "step": "confirm", "timeFormat": "%m/%d/%Y %H:%M:%S"}, text)[1]
    assert page["settings"]["timeFormat"] == "%m/%d/%Y %H:%M:%S" and "Please check the dates" in page["html"]
    assert "12 Jul" in page["html"] and "7 Dec" not in page["html"]
    # nothing to ask when only one order fits
    page = step(server, {**m, "step": "start"}, text + b"25/12/2026 11:00:00,0204,201\n")[1]
    assert page["step"] == 3 and "Please check the dates" not in page["html"]


@pytest.mark.parametrize("value, formats", [
    (["2026-12-07 08:00:00"], [""]), (["1797430275"], [""]), (["25/12/2026 08:00"], ["%d/%m/%Y %H:%M"]),
    (["12/25/2026 8:00 AM"], ["%m/%d/%Y %I:%M %p"]), (["nonsense"], []), ([], []),
    (["07/12/2026 08:00", "11/12/2026 08:00"], ["%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M"])])
def test_date_formats(value, formats):
    assert match.time_formats(value) == formats


def test_lengths_written_as_a_clock(server):
    text = b"Date,From,To,Status,Duration\n2026-12-07 08:00:00,0201,201,Answered,0:01:30\n2026-12-07 09:00:00,0202,201,Answered,01:00:00\n"
    s = step(server, {"step": "start"}, text)[1]["settings"]
    assert s["map"]["duration"] == "Duration"
    status, _, body = send(server, "/download", pack({**s, "kind": "open-cdr"}, {"calls": text}))
    assert [r["callEndTime"][11:19] for r in json.loads(body)["data"]] == ["08:01:30", "10:00:00"]


QUEUE = (b"Ref,Part of,Start,Answered,End,From,To,Agent,Result,Queue\n"
         b"1,A,2026-12-07 09:00:00,,2026-12-07 09:00:40,07700900101,600,,Missed,Reception\n"
         b"2,B,2026-12-07 09:05:00,2026-12-07 09:05:09,2026-12-07 09:06:00,07700900102,202,202,Answered,Reception\n")


def test_a_queue_number_that_looks_like_a_phone_can_be_corrected(server):
    s = step(server, {"step": "start"}, QUEUE)[1]["settings"]
    page = step(server, {**s, "step": "confirm"}, QUEUE)[1]["html"]
    assert 'data-queue="600"' in page and 'data-queue="202"' not in page
    before = step(server, {**s, "step": "call", "call": "A"}, QUEUE)[1]["html"]
    after = step(server, {**s, "step": "call", "call": "A", "queueNumbers": ["600"]}, QUEUE)[1]["html"]
    assert "Calling 600" in before and "Calling 600" not in after and "Reached queue Reception" in after


def test_a_phone_that_rang_is_not_called_a_dialled_number(run):
    out = run(FERNLEIGH, "--map", EXAMPLES / "fernleigh-map.json", "--list")[1]
    assert "727 calls" in out
    calls = web.read(web.clean(by_map(MAP)), {"calls": FERNLEIGH.read_bytes()}).calls
    several = [k for k, legs in calls.steps.items() if len(legs) > 1]
    assert several
    for k in several[:50]:
        assert "not the phone that rang" not in run(FERNLEIGH, "--map", EXAMPLES / "fernleigh-map.json", "--call", k)[1]


# ---------- one call ----------

def test_a_single_call_goes_straight_to_its_steps(server):
    text = b"\n".join(QUEUE.splitlines()[:1] + QUEUE.splitlines()[2:])
    s = step(server, {"step": "start"}, text)[1]["settings"]
    page = step(server, {**s, "step": "result"}, text)[1]
    assert page["narrow"] and "Answered after 9\u00a0s" in page["html"] and "All calls" not in page["html"]
    assert "Answered after 9\u00a0s".encode() in send(server, "/download", pack({**s, "kind": "report"}, {"calls": text}))[2]


# ---------- text from a file is shown, never run ----------

def evil_file():
    q = '"' + EVIL.replace('"', '""') + '"'
    head = f"Call started,Ended,From,Caller name,To,Agent,Result,Queue,Ref,{q}"
    rows = [f"2026-12-07 08:00:00,2026-12-07 08:01:00,{q},{q},{q},{q},{r},{q},{i}{q},{q}" for i, r in enumerate([q, "Answered"])]
    return "\n".join([head, *rows]).encode()


def test_text_from_a_file_is_shown_and_never_run(server):
    text = evil_file()
    s = step(server, {"step": "start"}, text)[1]["settings"]
    s["states"] = {EVIL: "abandoned"}
    seen = [step(server, {**s, "step": x}, text)[1] for x in ("start", "match", "confirm", "result")]
    ids = [c["id"] for c in seen[-1]["calls"]]
    seen += [step(server, {**s, "step": "call", "call": i}, text)[1] for i in ids]
    html = [p["html"] for p in seen]
    html += [send(server, "/download", pack({**s, "kind": "report", "call": i}, {"calls": text}))[2].decode() for i in ["", *ids]]
    # the same text in places that report errors
    html += [step(server, {"step": "start", "map": {"start": EVIL}}, text)[1]["html"],
             step(server, {**s, "step": "confirm", "map": {**s["map"], "start": "From"}}, text)[1]["html"],
             step(server, {"step": "call", "call": EVIL}, (EXAMPLES / "Master.csv").read_bytes())[1]["html"]]
    for h in html:
        assert "<script" not in h and "<img" not in h
    assert all("&lt;script&gt;" in h for h in html[:8])


def test_the_browser_is_told_to_run_nothing_else(server):
    status, headers, body = send(server, "/", None, method="GET")
    policy = headers["Content-Security-Policy"]
    assert status == 200 and "default-src 'none'" in policy and "script-src 'self'" in policy and "unsafe" not in policy
    assert headers["Cache-Control"] == "no-store"
    assert not re.search(rb"https?://(?!www\.w3\.org)", body.replace(b"http://localhost", b""))
    js = (ROOT / "callmagpie/static/app.js").read_text()
    assert not re.search(r"localStorage|sessionStorage|indexedDB|cookie|eval\(|https?://", js)


# ---------- the report ----------

def test_the_report_holds_everything_and_hides_numbers_on_request(server):
    s = {**by_map(MAP), "tz": "Europe/London", "kind": "report"}
    full = send(server, "/download", pack(s, {"calls": FERNLEIGH.read_bytes()}))[2].decode()
    hidden = send(server, "/download", pack({**s, "mask": True}, {"calls": FERNLEIGH.read_bytes()}))[2].decode()
    for page in (full, hidden):
        assert "96 of 580 incoming calls" in page and "<script" not in page
        assert not re.search(r'(src|href)=|url\(|@import', page)
    raw = [r.split(",") for r in FERNLEIGH.read_text().splitlines()[1:]]
    outside = {r[5] for r in raw if len(r[5]) > 5} | {r[7] for r in raw if len(r[7]) > 5}
    names = {r[6] for r in raw if r[6]}
    assert any(n in full for n in outside) and any(n in full for n in names)
    assert not [n for n in outside | names if n in hidden]


def test_one_call_can_hide_numbers_too(server):
    calls = (EXAMPLES / "Master.csv").read_bytes()
    r = web.read(web.clean({}), {"calls": calls})
    for rec in r.calls.records:
        number = rec["participants"][0]["extension"]
        if len(number) > 6:
            page = send(server, "/download", pack({"kind": "report", "mask": True, "call": rec["callId"]}, {"calls": calls}))[2].decode()
            assert number not in page


# ---------- limits and wrong input ----------

def test_size_limit(server):
    line = b"2026-12-07 08:00:00,5\n"
    ok = b"Start,From\n" + line
    big = ok + b"\n" * (web.LIMIT - len(ok))
    assert step(server, {"step": "start"}, big)[0] == 200
    for size in (1, web.LIMIT):
        status, page = step(server, {"step": "start"}, big + b"\n" * size)
        assert status == 413 and "The limit is 10 MB" in page["html"] and "Nothing was read or kept" in page["html"]


@pytest.mark.parametrize("text, words", [
    (b"", "nothing in this file"), (b"hello\nworld\n", "could not find any calls"), (b"PK\x03\x04aaaa", "spreadsheet"),
    (b"\xff\xfe\x00a", "not UTF-8"), (b'[{"a": 1}]', "JSON"), (b"2026-12-07 08:00:00,201,202\n", "no heading row")])
def test_wrong_files_get_a_clear_answer(text, words, server):
    status, page = step(server, {"step": "start"}, text)
    assert status == 400 and words in page["html"] and not re.search(r"--[a-z]", page["html"])


def test_a_freeswitch_template_can_be_described(server):
    text = (EXAMPLES / "freeswitch-live-rich-Master.csv").read_bytes()
    status, page = step(server, {"step": "start"}, text)
    assert status == 400 and 'name="columns"' in page["html"]
    assert step(server, {"step": "start", "columns": RICH}, text)[1]["step"] == 3


def test_odd_requests(server):
    good = pack({"step": "start"}, {"calls": b"a"})
    assert send(server, "/step", b"not json\n")[0] == 400
    assert send(server, "/step", b"[" * 100000 + b"\n")[0] == 400
    assert send(server, "/step", b'{"sizes": {"calls": 99}}\nabc')[0] == 400
    assert send(server, "/step", b'{"sizes": {"calls": 1}, "map": 5, "states": [], "tz": {}, "extensions": "(a+)+"}\nx')[0] == 400
    assert send(server, "/step", good, {"Origin": "https://example.com"})[0] == 403
    assert send(server, "/step", good, {"Content-Type": "text/plain"})[0] == 403
    for method, path in (("POST", "/step"), ("GET", "/")):
        assert send(server, path, good, {"Host": "evil.example"}, method)[0] == 403
    assert send(server, "/../cli.py", None, method="GET")[0] == 404


def test_it_listens_on_this_computer_only(server):
    assert web.make_server.__defaults__[0] == "127.0.0.1"


# ---------- nothing on disk, nothing in a log, no calls out ----------

WATCH = """
import json, os, sys, threading, http.client
sys.path[:0] = [{root!r}, {tests!r}]
import test_web as t
seen = []
def hook(event, args):
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        mode, flags = args[1], args[2] or 0
        if (isinstance(mode, str) and set(mode) & set("wax+")) or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            seen.append(("write", str(args[0])))
    elif event in ("os.mkdir", "os.rename", "tempfile.mkstemp", "socket.getaddrinfo", "socket.gethostbyaddr", "socket.gethostbyname"):
        if event == "socket.getaddrinfo" and args[0] == "127.0.0.1":
            return
        seen.append((event, str(args[0])))
    elif event == "socket.connect" and args[1][0] != "127.0.0.1":
        seen.append((event, str(args[1])))
s = t.web.make_server(port=0)
sys.addaudithook(hook)
s2 = t.web.make_server(port=0)
threading.Thread(target=s.serve_forever, daemon=True).start()
port = s.server_port
for name in ("generic", "asterisk-live-with-queue-log"):
    settings, files = t.request(name)
    for path, more in [("/step", {{"step": x}}) for x in ("start", "match", "confirm", "result")] + \\
            [("/download", {{"kind": x}}) for x in ("report", "open-cdr", "map")]:
        t.send(port, path, t.pack({{**settings, **more}}, files))
t.send(port, "/step", t.pack({{"step": "result"}}, {{"calls": b"secret-07700900999,x"}}))
t.web.convert = lambda *a, **k: 1 / 0 if a[0].read() else 0
assert t.send(port, "/step", t.pack({{"step": "result"}}, t.request("asterisk")[1]))[0] == 500
print(seen)
"""


def test_nothing_is_written_logged_or_sent(tmp_path):
    code = WATCH.format(root=str(ROOT), tests=str(ROOT / "tests"))
    r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, cwd=tmp_path, timeout=120,
                       env={**os.environ, "TMPDIR": str(tmp_path)})
    assert r.stdout == "[]\n" and not list(tmp_path.iterdir())
    # the only words are the kind of the error made on purpose
    assert [x for x in r.stderr.splitlines() if "RuntimeWarning" not in x] == ["error: ZeroDivisionError in <lambda>, line 1"] or \
        re.fullmatch(r"error: ZeroDivisionError in <lambda>, line \d+", r.stderr.strip().splitlines()[-1])
    assert "0770" not in r.stderr and "Traceback" not in r.stderr


def test_every_word_put_on_a_page_is_escaped_unless_it_is_markup():
    assert pages.h("{a}{b}{c}", a="<", b=pages.h("<b>{x}</b>", x="&"), c=["'", None]) == "&lt;<b>&amp;</b>&#x27;"


# ---------- Zoom Meetings: a summary, never calls (#49) ----------

MEETINGS_SAMPLE = json.dumps({
    "page_size": 300, "total_records": 2, "next_page_token": "", "meetings": [
        {"uuid": "made-up-uuid-a", "id": 1001, "start_time": "2026-12-01T09:00:00Z", "duration": "45",
         "participants": 2, "has_recording": True, "has_video": True},
        {"uuid": "made-up-uuid-b", "id": 1002, "start_time": "2026-12-02T14:00:00Z", "duration": "20",
         "participants": 1, "has_recording": False, "has_video": False},
    ]}).encode() + b"\n" + json.dumps({
    "meeting_number": "1001", "next_page_token": "", "participants": [
        {"user_name": "Made-up A", "join_time": "2026-12-01T09:01:00Z", "leave_time": "2026-12-01T09:40:00Z"},
        {"user_name": "Made-up B", "join_time": "2026-12-01T09:02:00Z", "leave_time": "2026-12-01T09:41:00Z"},
    ]}).encode()


def test_zoom_meetings_in_the_web_is_a_summary_never_calls(server):
    status, page = step(server, {"step": "start"}, MEETINGS_SAMPLE)
    assert status == 200 and page["step"] == 4
    assert "calls" not in page
    html = page["html"]
    for words in ("Zoom Meetings summary", "2 meetings", "1 h 05 min", "avg 1.5", "With a recording",
                  "Meetings are not calls", "None is counted as answered or missed", "Business plan",
                  "next_page_token", "Start again"):
        assert words in html, words
    for banned in ("Missed calls", "Gave up waiting", "Rang out", "All calls", "07700"):
        assert banned not in html, banned


def test_zoom_meetings_web_shows_warnings_and_handles_no_meetings(server):
    doc = json.dumps({"meetings": [{"uuid": "made-up-uuid-c", "id": 1003, "start_time": "2026-12-03T10:00:00Z",
                                    "duration": "unknown"}], "next_page_token": "more"}).encode()
    status, page = step(server, {"step": "start"}, doc)
    assert status == 200 and "usable duration" in page["html"] and "next_page_token" in page["html"]
    # A participants-only paste is recognised, says there is no meetings list and shows no meetings.
    only_people = json.dumps({"meeting_number": "1001", "participants": [{"user_name": "Made-up A"}]}).encode()
    status, page = step(server, {"step": "start"}, only_people)
    assert status == 200 and "No meetings found in this file." in page["html"]
    assert "no meetings list" in page["html"] and "Meetings are not calls" in page["html"]


def test_zoom_meetings_cannot_be_compared_or_downloaded(server):
    status, _, body = send(server, "/step", pack({"step": "compare"}, {"calls": MEETINGS_SAMPLE, "callsB": MEETINGS_SAMPLE}))
    assert status == 400 and "cannot be compared" in json.loads(body)["error"]
    status, _, body = send(server, "/download", pack({"kind": "report"}, {"calls": MEETINGS_SAMPLE}))
    assert status == 400 and "nothing to download" in json.loads(body)["error"].lower()
