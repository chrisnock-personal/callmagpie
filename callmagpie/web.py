"""The web page: add records, match columns, check, read the result.

The server remembers nothing. The browser keeps the file and sends it again
with each step; it is read in memory, answered, and forgotten. Nothing is
written to disk or logged, and only this computer can reach the page unless
--host says otherwise.
"""
import argparse
import csv
import io
import ipaddress
import json
import re
import signal
import socketserver
import sys
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files as package_files
from typing import NamedTuple
from urllib.parse import urlsplit
from zoneinfo import available_timezones

from . import __version__, hours, meetings, pages
from .callview import describe
from .cli import decode, sample_values, uneven_rows
from .compare import compare, figures
from .convert import Calls, check_columns, convert, open_cdr, validate
from .detect import NAMES, detect, first_rows, is_count, is_time
from .match import column_values, guess_map, guess_outcome, reads, time_formats
from .readers import MAP_KEYS, STATES, ZOOM_MEETINGS, map_state, parse_time, parse_tz, read_header, read_rows
from .report import masker, not_called_back

LIMIT_MB = 10
LIMIT = LIMIT_MB * 1024 * 1024
SETTINGS_LIMIT = 256 * 1024
FILES = ("calls", "queueLog", "cmr", "callsB")
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin"}
NO_CALLS = "We could not find any calls in this.\nUse a CSV or text export with one row per call. For Excel, save it as CSV first."


class Problem(ValueError):
    """Something to tell the person, with what to show under it."""
    def __init__(self, text, extra=""):
        super().__init__(text)
        self.extra = extra


class Read(NamedTuple):
    calls: Calls
    format: str
    how: str
    tz: object
    internal: str
    dates: list  # the ways to read the dates of a mapped file, the one used first


# ---------- what the browser sent ----------

def clean(raw):
    """The settings, with every value of the kind expected. The browser's word is not taken for it."""
    if not isinstance(raw, dict):
        raise Problem("The page sent something this server does not understand. Reload the page.")

    def text(key, default=""):
        return raw[key] if isinstance(raw.get(key), str) else default

    def words(value):
        return {k: v for k, v in value.items() if isinstance(v, str)} if isinstance(value, dict) else {}
    extensions = text("extensions")
    queues = raw.get("queueNumbers")
    if isinstance(queues, str):  # a saved map holds '600,601'
        queues = queues.split(",")
    return {"step": text("step", "start"), "kind": text("kind"), "call": text("call"), "mask": raw.get("mask") is True,
            "map": {k: v for k, v in words(raw.get("map")).items() if k in MAP_KEYS and v} or None,
            "states": {k: v for k, v in words(raw.get("states")).items() if v in STATES},
            "timeFormat": text("timeFormat"), "tz": text("tz"), "voicemail": text("voicemail"), "columns": text("columns"),
            "hours": text("hours"),
            "queueNumbers": [q.strip() for q in queues if isinstance(q, str) and q.strip()] if isinstance(queues, list) else [],
            "recent": raw.get("recent") is True,
            "extensions": extensions if extensions in pages.EXTENSIONS else "2-5"}


def unpack(body):
    """(settings, {name: bytes}): one line of JSON, then the files one after the other."""
    head, _, rest = body.partition(b"\n")
    try:
        raw = json.loads(head)
        sizes = [(k, raw["sizes"][k]) for k in FILES if k in raw["sizes"]]
        if any(type(n) is not int or n < 0 for _, n in sizes) or sum(n for _, n in sizes) != len(rest):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Problem("The page sent something this server does not understand. Reload the page.") from None
    found, at = {}, 0
    for k, n in sizes:
        found[k] = rest[at:at + n]
        at += n
    return clean(raw), found


def voicemail_pattern(text):
    """'8000, VoiceMail*' -> '8000|VoiceMail.*'."""
    return "|".join(re.escape(p.strip()).replace(r"\*", ".*") for p in text.split(",") if p.strip()) or None


def zones(wanted):
    """(zones to choose from, the one to start with)."""
    known = sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "posix/", "right/", "SystemV/")))
    if not known:  # Windows without the tzdata package
        known = [f"{sign}{n:02d}:00" for sign, hours in (("-", range(12, 0, -1)), ("+", range(1, 15))) for n in hours]
    if wanted and wanted != "UTC" and wanted not in known:
        try:
            parse_tz(wanted)
            known.insert(0, wanted)
        except ValueError:
            wanted = "UTC"
    return ["UTC", *known], wanted or "UTC"


# ---------- reading, the same way the command line does ----------

def recognise(s, data):
    """(text, format or None, how, fields of a file without a heading row)."""
    if not data.get("calls", b"").strip():
        raise Problem("There is nothing in this file." if "calls" in data else "Add a call records file first.")
    text = decode(data["calls"], "this file")
    columns = [c.strip() for c in s["columns"].split(",") if c.strip()] or None
    if s["map"] and set(s["map"].values()) <= set(read_header(text)):
        return text, "csv", "a column map was given", None
    guess = detect(text, None, columns)
    if guess.format:
        return text, guess.format, guess.reason, columns
    if guess.advised or columns:
        raise Problem(pages.sentence(guess.reason), pages.columns_box() if "field order" in pages.plain(guess.reason) else "")
    rows = first_rows(text, None, 5)
    if not rows or len(rows[0]) < 2:
        raise Problem(NO_CALLS)
    if any(is_time(c) or is_count(c) for c in rows[0]):
        raise Problem("We do not know this file, and it has no heading row: its first row already holds a call.\n"
                      f"Export it again with headings, or add a row of them at the top. ({pages.sentence(guess.reason)})",
                      pages.columns_box())
    return text, None, guess.reason, None


def csv_rows(text):
    return [r for _, r in read_rows(io.StringIO(text), "csv")]


def date_formats(rows, cmap, chosen):
    """The ways to read the times, the one to use first."""
    if "start" not in cmap:
        return []
    values = [column_values(rows, cmap[k]) for k in ("start", "answer", "end") if k in cmap]
    found = time_formats(sum(values, [])) or time_formats(values[0])
    if chosen and values[0] and all(reads(v, chosen) for v in values[0][:200]):
        found = [chosen] + [f for f in found if f != chosen]
    return found


def date_choices(found, first):
    """[(format, the first date read that way)]."""
    return [(f, "{} {:%B %Y}".format(t.day, t) + (f" ({'day' if f.index('%d') < f.index('%m') else 'month'} first)" if "%d" in f and "%m" in f else ""))
            for f in found if f for t in [reads(first, f)]]


def read(s, data):
    text, fmt, how, columns = recognise(s, data)
    if fmt is None:
        raise Problem("Match the columns first.")
    _, zone = zones(s["tz"])
    tz = parse_tz(zone)
    low, high = s["extensions"].split("-")
    internal = rf"\d{{{low},{high}}}"
    cmap = s["map"] if fmt == "csv" else {}
    dates = []
    if fmt == "csv":
        if "start" not in cmap:
            raise Problem("Choose the column that says when the call started.")
        dates = use_format(text, cmap, s["timeFormat"])
        s["timeFormat"] = dates[0][0] if dates else ""
    extra = {k: io.StringIO(decode(data[k], words)) for k, words in (
        ("cmr", "the call quality file"), ("queueLog", "the queue log")) if data.get(k, b"").strip()}
    calls = convert(io.StringIO(text), fmt, cmap, s["states"], tz, s["timeFormat"] if fmt == "csv" and s["timeFormat"] else None,
                    internal, columns=columns, voicemail=voicemail_pattern(s["voicemail"]),
                    quality=extra.get("cmr") if fmt == "cucm" else None,
                    queue_log=extra.get("queueLog") if fmt.startswith("asterisk") else None,
                    queue_numbers=set(s["queueNumbers"]))
    if not calls.records:
        raise Problem(NO_CALLS)
    warnings = uneven_rows(text, fmt, columns, None) + [f"check this call: {p}" for r in calls.records for p in validate(r)]
    return Read(calls._replace(warnings=warnings + calls.warnings), fmt, how, tz, internal, dates)


def use_format(text, cmap, chosen):
    """The ways to read the times, as date_choices: the first is used. None for ISO or epoch times."""
    check_columns(cmap, read_header(text))
    rows = csv_rows(text)
    found = date_formats(rows, cmap, chosen)
    if not found:
        values = column_values(rows, cmap["start"])
        raise Problem(f"We cannot read the times in “{cmap['start']}”" + (f", such as “{values[0][:60]}”" if values else ": it is empty")
                      + ".\nChoose a column with the date and the time together.")
    return date_choices(found, column_values(rows, cmap["start"])[0])


# ---------- the steps ----------

def show_match(s, data, message=""):
    text, *_ = recognise({**s, "map": None}, data)
    header, rows = read_header(text), csv_rows(text)
    guessed, why = guess_map(header, rows)
    given = {k: c for k, c in (s["map"] or {}).items() if header.count(c) == 1}
    missing = [c for c in (s["map"] or {}).values() if c not in header]
    if missing and not message:
        message = f"The column map names columns that are not in this file: {', '.join(missing)}."
    cmap = given or guessed
    check = {k: w for k, w in why.items() if cmap.get(k) == guessed[k]}
    dates = date_formats(rows, cmap, s["timeFormat"])
    first = column_values(rows, cmap["start"])[0] if dates else ""
    shown = date_choices(dates, first)
    words = []
    if "state" in cmap:
        for word, _ in Counter(column_values(rows, cmap["state"])).most_common(30):
            state, sure = guess_outcome(word)
            words.append((word, s["states"].get(word, state), sure or word in s["states"]))
    s.update(map=cmap, timeFormat=dates[0] if dates else "", states={w: x for w, x, _ in words if map_state(w, {}) != x})
    examples = {c: sample_values(rows, c) for c in header}
    return {"step": 2, "html": pages.match_screen(header, cmap, check, examples, [c for c in header if c and c not in cmap.values()],
                                                  shown, words, message), "settings": kept(s)}


def queue_like(calls):
    """Callee numbers on missed queue rows of a mapped file that never answer: maybe the queue itself."""
    rang, answered = Counter(), set()
    for leg in (leg for legs in calls.steps.values() for leg in legs):
        if leg["person"]:
            answered.add(leg["agent"] or leg["dst"])
        elif leg["queue"] and leg["state"] == "missed" and leg["dst"] and leg["dst"] != leg["queue"]:
            rang[leg["dst"]] += 1
    return [n for n, _ in rang.most_common() if n not in answered][:8]


def kept(s):
    return {k: s[k] for k in ("map", "states", "timeFormat", "queueNumbers", "tz", "extensions", "voicemail", "columns", "hours")}


def show_confirm(s, data, r):
    offer, s["tz"] = zones(s["tz"])
    rows = [pages.call_row(x, r.tz, internal=r.internal) for x in r.calls.records[:5]]
    how = f"Read as {NAMES[r.format]}" + ("." if r.format == "csv" else f": {pages.plain(r.how)}.")
    return {"step": 3, "settings": kept(s), "html": pages.confirm_screen(
        r.calls, rows, how, r.format, offer, s["tz"], s["extensions"], s["voicemail"],
        queue_like(r.calls) if r.format == "csv" else [], s["queueNumbers"], set(data), r.dates, s["hours"])}


def describe_call(r, wanted, mask=False):
    rec = next((x for x in r.calls.records if x["callId"] == wanted), None)
    if rec is None:
        raise Problem("That call is not in this file.")
    return describe(rec, r.calls.steps[wanted], r.tz, mask, r.internal)


def compare_step(s, data):
    """The compare screen, with what changed once both files are there. Each is read and let go in turn."""
    sides, formats = [], []
    for name, key in (("Period A", "calls"), ("Period B", "callsB")):
        if key not in data or len(data) < 2:
            continue
        try:
            one = {"calls": data[key]}
            fmt = recognise(s, one)[1]
            if fmt is None:
                raise Problem("we do not know this file format. Open the file on the first screen, match its columns, "
                              "save the column map, then load it here.")
            if fmt in ZOOM_MEETINGS:
                raise Problem(f"{name}: Zoom Meetings files are a summary, not calls, and cannot be compared.")
            r = read(dict(s), one)
        except (ValueError, csv.Error) as e:
            raise Problem(f"{name}: {pages.sentence(str(e))}") from None
        sides.append(figures(r.calls.records, r.tz, r.internal))
        formats.append(r.format)
    result = compare(*sides) if len(sides) == 2 else None
    if result and formats[0] != formats[1]:
        result["notes"].append("The files come from different phone systems, which may record outcomes differently.")
    return {"step": 4 if result else 1, "narrow": not result, "settings": kept(s),
            "html": pages.compare_screen(result, LIMIT_MB)}


def meetings_step(s, data):
    """Zoom Meetings: the summary screen, never a call result. Meetings have no answered/missed outcome."""
    text = decode(data["calls"], "this file")
    s["step"] = "meetings"
    return {"step": 4, "settings": kept(s), "html": pages.meetings_screen(meetings.summarise(text))}


def step(s, data):
    """The next screen: {step, html, settings} and, for the result, the calls."""
    if s["step"] == "compare":
        return compare_step(s, data)
    if s["step"] == "meetings":
        return meetings_step(s, data)
    if s["step"] == "start":
        fmt = recognise(s, data)[1]
        if fmt in ZOOM_MEETINGS:
            return meetings_step(s, data)
        s["step"] = "confirm" if fmt else "match"
    if s["step"] == "match":
        return show_match(s, data)
    week = hours.parse(s["hours"])  # before reading: a mistake here is not one in the columns
    try:
        r = read(s, data)
    except ValueError as e:
        if s["map"] and recognise({**s, "map": None}, data)[1] is None:  # back to the columns, with the reason
            return show_match(s, data, pages.sentence(str(e)))
        raise
    if s["step"] == "confirm":
        return show_confirm(s, data, r)
    records = r.calls.records
    if s["step"] == "call" or len(records) == 1:
        c = describe_call(r, s["call"] if s["step"] == "call" else records[0]["callId"])
        return {"step": 4, "narrow": True, "settings": kept(s), "call": c["callId"],
                "html": pages.call_screen(c, r.format, len(records) == 1)}
    rows = []
    for x in records:
        c = pages.call_row(x, r.tz, internal=r.internal)
        c["pill"] = ["warn", "Voicemail"] if c.pop("voicemail") else pages.OUTCOME[c["outcome"]]
        c["sound"] = None if c["mos"] is None else [*pages.sound_words(c["mos"]), f"{c['mos']:.1f}"]
        rows.append(c)
    return {"step": 4, "settings": kept(s), "calls": rows[::-1],
            "html": pages.result_screen(r.calls, r.format, r.tz, r.internal, set(data), week)}


def download(s, data):
    """(file name, content type, bytes)."""
    def as_json(value):
        return (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()
    if recognise(s, data)[1] in ZOOM_MEETINGS:
        raise Problem("A Zoom Meetings file has a summary on screen only; there is nothing to download.")
    r = read(s, data)
    if s["kind"] == "map" and r.format == "csv":
        return "callmagpie-map.json", "application/json", as_json(
            {**s["map"], **({"timeFormat": s["timeFormat"]} if s["timeFormat"] else {}),
             **({"states": s["states"]} if s["states"] else {}),
             **({"queueNumbers": ",".join(s["queueNumbers"])} if s["queueNumbers"] else {})})
    if s["kind"] == "open-cdr":
        return "open-cdr.json", "application/json", as_json(open_cdr(
            [x for x in r.calls.records if s["call"] in ("", x["callId"])]))
    if s["kind"] == "callbacks":
        back = not_called_back(r.calls.records, r.tz, masker(s["mask"], re.compile(r.internal)))
        return "not-called-back.csv", "text/csv; charset=utf-8", callbacks_csv(back["recent" if s["recent"] else "callers"])
    if s["kind"] == "report":
        one = s["call"] or (r.calls.records[0]["callId"] if len(r.calls.records) == 1 else "")
        page = pages.call_report_page(describe_call(r, one, s["mask"]), s["mask"]) if one else \
            pages.report_page(r.calls, r.tz, s["mask"], r.internal, hours.parse(s["hours"]))
        return ("call-report.html" if not one else "one-call.html"), "text/html; charset=utf-8", page.encode()
    raise Problem("There is no such download.")


def callbacks_csv(rows):
    """For a spreadsheet. Text from a file must not be run there as a formula."""
    def safe(value):
        body = value.lstrip(" ")  # spaces before a formula character do not stop a spreadsheet from running it
        return "'" + value if re.match(r"[=+\-@\t\r]", body) and not re.fullmatch(r"\+[\d ().*-]+", body) else value
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(("Caller", "Missed", "First missed", "Last missed"))
    writer.writerows((safe(c["caller"]), c["missed"], c["first"], c["last"]) for c in rows)
    return out.getvalue().encode("utf-8-sig")


# ---------- the server ----------

class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "CallMagpie", ""
    timeout = 120
    allowed = frozenset(("localhost", "127.0.0.1", "[::1]"))
    busy = threading.Lock()  # one file at a time: reading 10 MB takes a lot of memory

    def log_message(self, *args):
        """No log: a request says something about the person's calls."""

    def reply(self, code, content_type, body, name=None):
        self.send_response(code)
        for k, v in HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def reply_json(self, code, value):
        self.reply(code, "application/json", json.dumps(value).encode())

    def problem(self, code, text, extra="", title=None):
        self.reply_json(code, {"error": text, "html": pages.h("{a}{b}", a=pages.error_box(text, title), b=extra)})

    def known_host(self):
        """Only names of this computer, so that no other site can reach the page through the browser."""
        host = self.headers.get("Host", "")
        return re.sub(r":\d+$", "", host).lower() in self.allowed

    def do_GET(self):
        if not self.known_host():
            return self.reply(403, "text/plain; charset=utf-8", b"Open this page as http://localhost\n")
        path = urlsplit(self.path).path
        if path == "/":
            return self.reply(200, "text/html; charset=utf-8", pages.index(LIMIT_MB).encode())
        kind = {"/app.css": "text/css", "/app.js": "text/javascript"}.get(path)
        if kind:
            return self.reply(200, f"{kind}; charset=utf-8", package_files("callmagpie").joinpath("static", path[1:]).read_bytes())
        return self.reply(404, "text/plain; charset=utf-8", b"Not here\n")

    do_HEAD = do_GET

    def do_POST(self):
        origin = self.headers.get("Origin")
        # Another site cannot send this content type without asking first, and it is never told yes.
        if not self.known_host() or self.headers.get("Content-Type") != "application/x-callmagpie" \
                or (origin is not None and urlsplit(origin).netloc != self.headers.get("Host")):
            return self.problem(403, "This request did not come from the CallMagpie page.")
        action = {"/step": self.do_step, "/download": self.do_download}.get(self.path)
        if not action:
            return self.problem(404, "Not here.")
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"\d{1,12}", length):
            return self.problem(411, "The size of the request is missing.")
        length = int(length)
        if length > LIMIT + SETTINGS_LIMIT:
            left = min(length, 8 * LIMIT)  # let the browser finish sending, so that it can show the answer
            while left and (got := self.rfile.read1(min(left, 65536))):
                left -= len(got)
            return self.too_big(length)
        body = self.rfile.read(length)
        if len(body) != length:
            return None  # the browser went away
        try:
            s, data = unpack(body)
            del body
            size = sum(map(len, data.values()))
            if size > LIMIT:
                return self.too_big(size)
            with self.busy:
                return action(s, data)
        except Problem as e:
            return self.problem(400, str(e), e.extra)
        except (ValueError, OverflowError, csv.Error) as e:
            return self.problem(400, pages.sentence(str(e)))
        except (ConnectionError, TimeoutError):
            return None
        except Exception as e:  # say what kind of error, never what was in the file
            print(f"error: {type(e).__name__} in {traceback_place(e)}", file=sys.stderr)
            return self.problem(500, "Something went wrong while reading this. Nothing was kept.")

    def too_big(self, size):
        return self.problem(413, "Nothing was read or kept. Export a shorter date range and try again.",
                            title=f"That is {max(size / 1024 / 1024, LIMIT_MB + .1):.1f} MB. The limit is {LIMIT_MB} MB.")

    def do_step(self, s, data):
        self.reply_json(200, step(s, data))

    def do_download(self, s, data):
        name, kind, body = download(s, data)
        self.reply(200, kind, body, name)


def traceback_place(e):
    tb = e.__traceback__
    while tb.tb_next:
        tb = tb.tb_next
    return f"{tb.tb_frame.f_code.co_name}, line {tb.tb_lineno}"


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # HTTPServer looks up this computer's name here, which can ask a DNS server.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        """Nothing: the standard message would print what was being read."""


def make_server(host="127.0.0.1", port=8321, names=()):
    handler = type("PageHandler", (Handler,), {"allowed": Handler.allowed | {n.lower() for n in names}})
    return Server((host, port), handler)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="callmagpie-web", description="The CallMagpie web page, on this computer only.")
    ap.add_argument("--version", action="version", version=f"callmagpie {__version__}")
    ap.add_argument("--port", type=int, default=8321, help="default 8321")
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1: this computer only)")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="another name the page may be opened with. The page has no login")
    a = ap.parse_args(argv)
    try:
        server = make_server(a.host, a.port, a.allow_host)
    except (OSError, OverflowError) as e:
        print(f"error: cannot listen on {a.host} port {a.port}: {e}", file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"CallMagpie is at http://localhost:{server.server_port} (Ctrl-C to stop)", flush=True)
    if not ipaddress.ip_address(server.server_address[0]).is_loopback:
        print("note: listening on more than this computer, and there is no login", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
