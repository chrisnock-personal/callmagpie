"""Read call records once and show what they say. Nothing is kept.

One call is shown step by step; many calls give a report. FILE is a call-record
export, or - to paste records or read them from a pipe.
"""
import argparse
import contextlib
import csv
import io
import json
import os
import re
import sys

from . import __version__, hours
from .compare import compare, figures, render as render_compare
from .callview import describe, render_call
from .convert import check_columns, convert, open_cdr, validate
from .detect import NAMES, detect, first_rows, is_count, is_time
from . import meetings
from .readers import (FORMATS, FS_STRUCTURED, GENESYS_STRUCTURED, MAP_KEYS, WEBEX_STRUCTURED, AVAYA_STRUCTURED, NO_HEADER, STATES, TEAMS_STRUCTURED, ZOOM_MEETINGS,
                      ZOOM_STRUCTURED, map_state, parse_time, parse_tz, read_header, read_rows, sqlite_to_json)
from .report import analyse, by_number_and_queue, dur, mask_text, masker, outcome, party_masker, render

MAX_WARNINGS = 20
EXAMPLES = """examples:
  callmagpie Master.csv --tz Europe/London
  callmagpie Master.csv --tz Europe/London --call 1797430275.0
  callmagpie export.csv --map map.json --tz -05:00 --preview
  pbpaste | callmagpie - --tz Europe/London --mask

exit codes: 0 result shown, 1 no calls found, 2 bad input or option"""


class InputError(ValueError):
    pass


# ---------- reading ----------

SQLITE_MAGIC = b"SQLite format 3\0"


def read_input(path):
    """(the input as text, whether it was an SQLite database). An SQLite database (mod_cdr_sqlite)
    is read into its rows, written as JSON text. Nothing is written anywhere."""
    if path == "-":
        if sys.stdin.isatty():
            print("Paste the records, then press Ctrl-D (Ctrl-Z and Enter on Windows).", file=sys.stderr)
        data = sys.stdin.buffer.read()
    else:
        with open(path, "rb") as f:
            data = f.read()
    where = "the pasted input" if path == "-" else path
    if data[:len(SQLITE_MAGIC)] == SQLITE_MAGIC:
        try:
            return sqlite_to_json(data), True
        except ValueError as e:
            raise InputError(f"{where} looks like an SQLite database but could not be read: {e}") from None
    return decode(data, where), False


def read_text(path):
    return read_input(path)[0]


def decode(data, where):
    if data[:4] == b"PK\x03\x04" or data[:4] == b"\xd0\xcf\x11\xe0":
        raise InputError(f"{where} is a spreadsheet or zip file: export it as CSV first")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:
        raise InputError(f"{where} is not UTF-8 text: save it as CSV with UTF-8 encoding first")
    return text


def load_map(values):
    """--map map.json or --map key=Column (repeatable). A file may also hold
    'states' ({value: state}), 'timeFormat' and 'queueNumbers' ('600,601')."""
    cmap, states, fmt, queues = {}, {}, None, ""
    for v in values or []:
        if "=" in v and not v.endswith(".json"):
            k, _, col = v.partition("=")
            cmap[k.strip()] = col.strip()
            continue
        with open(v, encoding="utf-8-sig") as f:
            try:
                doc = json.load(f)
            except json.JSONDecodeError as e:
                raise InputError(f"{v} is not a valid JSON column map: {e}") from None
        if not isinstance(doc, dict) or not isinstance(doc.get("states", {}), dict) \
                or not all(isinstance(x, str) for k, x in doc.items() if k != "states"):
            raise InputError(f"{v} must be an object of field names and column names, as in examples/generic-map.json")
        states.update(doc.pop("states", {}))
        fmt = doc.pop("timeFormat", fmt)
        queues = doc.pop("queueNumbers", queues)
        cmap.update(doc)
    return cmap, states, fmt, queues


def sample_values(rows, column, count=3):
    return list(dict.fromkeys(v for v in ((r.get(column) or "").strip() for r in rows) if v))[:count]


def not_recognised(text, guess, a):
    """Say what was seen and what to do, instead of guessing."""
    if guess.advised:
        return f"cannot read this file as it is: {guess.reason}."
    lines = [f"cannot tell which phone system wrote this file: {guess.reason}.",
             "Say which one with --format (asterisk, asterisk-db, freeswitch or cucm), or describe the columns "
             "with --map."]
    rows = first_rows(text, a.delimiter, 4)
    # Only a row of names is worth mapping, not a first row that already holds a call.
    if len(rows) > 1 and len(rows[0]) > 1 and not any(is_time(c) or is_count(c) for c in rows[0]):
        lines.append("Columns, with values below them:" if not a.mask else "Columns:")
        for i, name in enumerate(rows[0][:40]):
            below = " | ".join(r[i] for r in rows[1:] if i < len(r) and r[i]) if not a.mask else ""
            lines.append(f"  {name or '(empty)'}" + (f": {below}" if below else ""))
        lines.append("Map them with --map FIELD=COLUMN, once for each, and check with --preview. Only start is needed.")
        lines.append(f"Fields: {' '.join(MAP_KEYS)}")
    return "\n".join(lines)


def uneven_rows(text, fmt, columns, delimiter):
    """A warning when rows do not have the same number of fields as the header:
    their values may sit under the wrong name."""
    if fmt in NO_HEADER and not columns or fmt in FS_STRUCTURED or fmt in TEAMS_STRUCTURED or fmt in ZOOM_STRUCTURED or fmt in GENESYS_STRUCTURED or fmt in WEBEX_STRUCTURED or fmt in AVAYA_STRUCTURED:
        return []
    rows = first_rows(text, delimiter, None)
    width = len(columns) if columns else len(rows[0]) if rows else 0
    body = rows if columns else rows[1:]
    bad = [i for i, r in enumerate(body, 1 if columns else 2) if len(r) != width]
    if not bad:
        return []
    return [f"{len(bad)} row(s) do not have the {width} fields expected, first at row {bad[0]}: "
            "check that their values are in the right columns"]


def read_calls(a):
    """(Calls, format, how it was chosen, text, column map, outcome words)."""
    text, sqlite = read_input(a.input)
    if not text.strip():
        return None, None, "", text, {}, {}
    if sqlite != (a.format == "freeswitch-sqlite") and a.format:
        raise InputError("--format freeswitch-sqlite needs an SQLite database file, and an SQLite file needs that format")
    columns = [c.strip() for c in a.columns.split(",")] if a.columns else None
    cmap, states, time_format, queues = load_map(a.map)
    for pair in (a.states or "").split(","):
        if not pair.strip():
            continue
        if "=" not in pair:
            # Refuse rather than drop it silently: a dropped entry counts every call as unanswered (#20).
            raise InputError(f'--states entry "{pair.strip()}" needs the form VALUE=OUTCOME, as in Picked=answered')
        k, _, v = pair.partition("=")
        states[k.strip()] = v.strip()
    bad = sorted({str(v) for v in states.values() if v not in STATES})
    if bad:
        raise InputError(f"outcome values must be one of {' '.join(STATES)}, not {' '.join(bad)}")
    guess = detect(text, a.delimiter, columns)
    extra = []
    if a.format:
        fmt, how = a.format, "chosen with --format"
        if guess.format and guess.format != fmt and fmt != "csv":
            extra.append(f"read as {NAMES[fmt]} because of --format, but it looks like {NAMES[guess.format]}")
    elif sqlite:
        fmt, how = "freeswitch-sqlite", "an SQLite database, as written by mod_cdr_sqlite"
    elif cmap:
        fmt, how = "csv", "a column map was given"
    elif guess.format:
        fmt, how = guess.format, guess.reason
    else:
        raise InputError(not_recognised(text, guess, a))
    if cmap and fmt != "csv":
        raise InputError(f"--map is for other CSV files and does not work with --format {fmt}")
    if fmt in ZOOM_MEETINGS:
        return None, fmt, how, text, cmap, states
    if a.cmr and fmt != "cucm":
        raise InputError("--cmr works with Cisco files only")
    if a.queue_log and not fmt.startswith("asterisk"):
        raise InputError("--queue-log works with the Asterisk formats only")
    if columns and fmt not in NO_HEADER:
        raise InputError("--columns is for files without a header row (asterisk, freeswitch)")
    quality = io.StringIO(read_text(a.cmr)) if a.cmr else None
    queue_log = io.StringIO(read_text(a.queue_log)) if a.queue_log else None
    calls = convert(io.StringIO(text), fmt, cmap, states, parse_tz(a.tz), a.time_format or time_format, a.internal,
                    a.source_id, a.platform, a.vendor_prefix, columns, a.delimiter, a.voicemail, quality, queue_log,
                    {q.strip() for q in (a.queue_numbers or queues).split(",") if q.strip()})
    extra += uneven_rows(text, fmt, columns, a.delimiter)
    if not a.tz:
        extra.append("no --tz given: hours are shown in UTC" if fmt == "cucm" else
                     "no --tz given: times without an offset are read as UTC, and hours are shown in UTC")
    extra += [f"check this call: {p}" for r in calls.records for p in validate(r)]
    return calls._replace(warnings=extra + calls.warnings), fmt, how, text, cmap, states


# ---------- showing ----------

def call_line(r, tz, mask, internal):
    start = parse_time(r["interactionStartTime"]).astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
    direction = r["callDirection"]
    inside = (direction in ("outbound", "internal"), direction in ("inbound", "internal"))
    who = " -> ".join(party_masker(mask, internal, i)(p["extension"]) for i, p in zip(inside, r["participants"]))
    vendor = r["vendorSpecificFields"]
    unknown = any(k.endswith(".talkTimeUnknown") for k in vendor)
    words = {"system": "menu only", "missed": "not answered"}.get(outcome(r), outcome(r))
    if r["callType"] == "voicemail":
        words = "voicemail"
    length = "" if words in ("not answered", "abandoned") else "  talk time not known" if unknown else f"  {dur(r['durationSeconds'])}"
    return f"  {start}  {who}  {r['callDirection']}, {words}{length}  [{r['callId']}]"


def preview(a, calls, text, cmap, states, fmt, how, tz):
    """What each field is read from, with sample values, and the first calls."""
    internal = re.compile(a.internal)
    hide = masker(a.mask, internal)
    lines = [f"Read as {NAMES[fmt]}: {how}."]
    if fmt == "csv":
        header = read_header(text, a.delimiter)
        check_columns(cmap, header)
        rows = [r for _, r in read_rows(io.StringIO(text), "csv", None, a.delimiter)]
        lines.append(f"{len(rows)} rows. Field <- column: sample values")
        for k, col in cmap.items():
            values = sample_values(rows, col)
            if k in ("caller", "callee"):
                values = [hide(v) for v in values]
            elif k == "agent":
                values = [mask_text(v, a.mask, internal) for v in values]
            elif k == "callerName" and a.mask:
                values = ["(hidden)"] if values else []
            lines.append(f"  {k} <- {col}: {' | '.join(values) or '(always empty)'}")
        lines.append(f"Columns not used: {', '.join(c for c in header if c and c not in cmap.values()) or 'none'}")
        if "state" in cmap:
            lines.append("Outcomes:")
            lines += [f"  {v} -> {map_state(v, states) or 'NOT KNOWN, would count as missed (add it to states)'}"
                      for v in sample_values(rows, cmap["state"], 30)]
        else:
            lines.append("Outcomes: no state column, so a call counts as answered only if it has an answer or talk time")
    shown = calls.records[:a.rows]
    lines.append(f"First {len(shown)} of {len(calls.records)} calls (times in {tz}):")
    lines += [call_line(r, tz, a.mask, internal) for r in shown]
    lines.append("Check that these look right, then run again without --preview.")
    return "\n".join(lines) + "\n"


def find_call(records, wanted):
    """The call with this id, or with a row that has it."""
    hits = [r for r in records if r["callId"] == wanted] or [r for r in records if wanted in r["relatedCallIds"]]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise InputError(f"{wanted!r} belongs to {len(hits)} calls: {', '.join(r['callId'] for r in hits[:10])}")
    raise InputError(f"no call with id {wanted!r}. Use --list to see the ids")


def printable(text):
    """Control characters in a file must not reach the terminal."""
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "?", text)


def same_file(a, b):
    if os.path.exists(a) and os.path.exists(b):
        return os.path.samefile(a, b)
    return os.path.realpath(a) == os.path.realpath(b)


def check_outputs(a):
    """Never write over a file that is being read, or write two results to one file."""
    outputs = [p for p in (a.output, a.open_cdr) if p and p != "-"]
    inputs = [p for p in (a.input, a.compare, a.cmr, a.queue_log) if p and p != "-"]
    inputs += [v for v in a.map or [] if os.path.exists(v)]
    for out in outputs:
        if any(same_file(out, i) for i in inputs):
            raise InputError(f"refusing to write over an input file: {out}")
    if len(outputs) == 2 and same_file(*outputs):
        raise InputError("-o and --open-cdr name the same file")
    if a.mask and a.open_cdr:
        raise InputError("--open-cdr writes full numbers and cannot be masked: run it without --mask")


def write(path, text):
    if path in (None, "-"):
        sys.stdout.write(text)
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"wrote {path}", file=sys.stderr)


def build_parser():
    ap = argparse.ArgumentParser(prog="callmagpie", description=__doc__, epilog=EXAMPLES,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", metavar="FILE", help="call-record export, or - for pasted or piped input")
    ap.add_argument("--version", action="version", version=f"callmagpie {__version__}")
    g = ap.add_argument_group("what to show (one call: step by step; more: the report)")
    view = g.add_mutually_exclusive_group()
    view.add_argument("--call", metavar="ID", help="show this call step by step")
    view.add_argument("--list", action="store_true", help="list the calls with their ids")
    view.add_argument("--preview", action="store_true", help="show how the file was read and the first calls")
    view.add_argument("--compare", metavar="FILE2", help="show what changed from FILE to FILE2")
    g.add_argument("--rows", type=int, default=5, help="calls to show in --preview (default 5)")
    g.add_argument("--json", action="store_true", help="JSON instead of text, with the warnings")
    g.add_argument("--mask", action="store_true", help="hide all but the last 3 digits of outside numbers")
    g.add_argument("--sla", type=float, default=20.0, help="answer target in seconds (default 20)")
    g.add_argument("--mos-threshold", type=float, default=3.5, help="MOS below this is poor (default 3.5)")
    g.add_argument("--top", type=int, default=10, help="length of the top lists (default 10)")
    g.add_argument("--by-group", action="store_true", help="for many calls, also split the report by the number dialled and by queue")
    g.add_argument("--open-hours", metavar="HOURS", help="split missed calls in and out of hours: "
                                                         f"'{hours.EXAMPLE}', in the --tz zone")
    g = ap.add_argument_group("files to write (none unless you name one)")
    g.add_argument("-o", "--output", metavar="OUT", help="write the result here instead of showing it")
    g.add_argument("--open-cdr", metavar="OUT", help="also write all calls as Open CDR JSON; - shows it instead")
    g = ap.add_argument_group("how to read the file")
    g.add_argument("--format", choices=FORMATS, help="phone system, when it is not recognised")
    g.add_argument("--tz", help="zone of times without an offset, and of the hours shown: Europe/London, -05:00")
    g.add_argument("--map", action="append", help="columns of another CSV: map.json, or field=Column (repeat)")
    g.add_argument("--states", help="outcome words, such as 'Done=ended,No reply=missed'")
    g.add_argument("--queue-numbers", help="with --map: callee numbers that are the queue itself, not a phone: 600,601")
    g.add_argument("--time-format", help="strptime format, when times are not ISO or epoch")
    g.add_argument("--internal", default=r"\d{2,5}", help="regex for numbers inside the phone system "
                                                          "(default: 2 to 5 digits)")
    g.add_argument("--voicemail", help="regex: numbers or devices that are voicemail, not a person")
    g.add_argument("--columns", help="field order of a file without a header, comma-separated")
    g.add_argument("--delimiter", help="field separator (default: worked out from the first line)")
    g.add_argument("--cmr", help="Cisco CMR file, for call quality")
    g.add_argument("--queue-log", help="Asterisk queue_log, for exact queue waits and answer times")
    g.add_argument("--source-id", default="", help="name of this phone system, put before every call id")
    g.add_argument("--platform", help="sourcePlatformType in the Open CDR output")
    g.add_argument("--vendor-prefix", help="prefix for vendorSpecificFields in the Open CDR output")
    return ap


def join_offset(argv):
    """argparse takes the offset in '--tz -05:00' for an option; join the two."""
    out = []
    for arg in argv:
        if out and out[-1] == "--tz" and re.fullmatch(r"-\d{1,2}:?\d{2}", arg):
            out[-1] = f"--tz={arg}"
        else:
            out.append(arg)
    return out


def run_compare(a):
    """The same options for both files. Only totals come out, so there is nothing to mask."""
    if a.open_cdr or a.cmr or a.queue_log or a.open_hours:
        raise InputError("--compare cannot be used with --open-cdr, --cmr, --queue-log or --open-hours")
    tz = parse_tz(a.tz)
    sides, formats, warnings = [], [], []
    for name, path in (("A", a.input), ("B", a.compare)):
        calls, fmt, how, *_ = read_calls(argparse.Namespace(**{**vars(a), "input": path}))
        if calls is None or not calls.records:
            print(f"error: no calls found in file {name}", file=sys.stderr)
            return 1
        found = [f"file {name}: {printable(mask_text(w, a.mask, re.compile(a.internal)))}" for w in calls.warnings]
        print(f"File {name} read as {NAMES[fmt]}: {how}.", file=sys.stderr)
        for w in found[:MAX_WARNINGS]:
            print(f"warning: {w}", file=sys.stderr)
        warnings += found
        formats.append(fmt)
        sides.append(figures(calls.records, tz, a.internal))
    result = compare(*sides)
    if formats[0] != formats[1]:
        result["notes"].append("The files come from different phone systems, which may record outcomes differently.")
    write(a.output, json.dumps({"view": "compare", "warnings": warnings, "comparison": result}, indent=2) + "\n"
          if a.json else render_compare(result))
    return 0


def run_meetings(a, how, text):
    """Zoom Meetings: a summary of meetings, never calls. Views that need call rows are refused."""
    if a.preview or a.list or a.call or a.open_cdr or a.open_hours or a.by_group or a.cmr or a.queue_log:
        raise InputError("Zoom Meetings input shows a meetings summary only; leave out the call views and files")
    if not a.preview:
        print(f"Read as {NAMES[meetings.FORMAT]}: {how}.", file=sys.stderr)
    s = meetings.summarise(text)
    for w in s["warnings"][:MAX_WARNINGS]:
        print(f"warning: {printable(w)}", file=sys.stderr)
    result = json.dumps({"view": "meetings", "format": meetings.FORMAT, "warnings": s["warnings"],
                         "summary": s}, indent=2) + "\n" if a.json else meetings.render(s)
    write(a.output, result)
    return 0


def run(a):
    check_outputs(a)
    if sum(p == "-" for p in (a.input, a.compare, a.cmr, a.queue_log)) > 1:
        raise InputError("only one file can be read from -")
    if a.rows < 1 or a.top < 1:
        raise InputError("--rows and --top must be 1 or more")
    if a.compare:
        return run_compare(a)
    week = hours.parse(a.open_hours)
    calls, fmt, how, text, cmap, states = read_calls(a)
    if fmt in ZOOM_MEETINGS:
        return run_meetings(a, how, text)
    if calls is None:
        print("error: the input is empty", file=sys.stderr)
        return 1
    tz = parse_tz(a.tz)
    warnings = [printable(mask_text(w, a.mask, re.compile(a.internal)) if a.mask else w) for w in calls.warnings]
    if not a.preview:
        print(f"Read as {NAMES[fmt]}: {how}.", file=sys.stderr)
    for w in warnings[:MAX_WARNINGS]:
        print(f"warning: {w}", file=sys.stderr)
    if len(warnings) > MAX_WARNINGS:
        print(f"warning: ... and {len(warnings) - MAX_WARNINGS} more (--json shows all)", file=sys.stderr)
    records = calls.records
    if not records:
        print("error: no calls found in the input", file=sys.stderr)
        return 1
    internal = re.compile(a.internal)
    one = find_call(records, a.call) if a.call else records[0] if len(records) == 1 else None
    head = {"format": fmt, "warnings": warnings}
    if a.preview:
        if a.json:
            raise InputError("--preview is for reading: leave out --json")
        result = preview(a, calls, text, cmap, states, fmt, how, tz)
    elif a.list:
        if a.json:
            raise InputError("--list is for reading: use --open-cdr for the calls as JSON")
        result = f"{len(records)} calls (times in {tz}):\n" + "".join(call_line(r, tz, a.mask, internal) + "\n" for r in records)
    elif one:
        c = describe(one, calls.steps[one["callId"]], tz, a.mask, a.internal, a.mos_threshold)
        result = json.dumps({"view": "call", **head, "call": c}, indent=2) + "\n" if a.json else render_call(c)
    else:
        rep = analyse(records, tz, a.sla, a.mos_threshold, a.top, a.mask, a.internal)
        if a.by_group:
            rep["groups"] = by_number_and_queue(records, a.mask, a.internal, a.mos_threshold, a.top)
        if week:
            rep["openingHours"] = hours.split(records, tz, week)
        result = json.dumps({"view": "report", **head, "report": rep}, indent=2) + "\n" if a.json else \
            render(rep) + (hours.render(rep["openingHours"]) if week else "")
    if cmap and not a.preview:
        print("note: --preview shows how the columns were matched; check it before you rely on the figures",
              file=sys.stderr)
    if a.open_cdr:
        write(a.open_cdr, json.dumps(open_cdr(records), indent=2, allow_nan=False) + "\n")
    if a.open_cdr != "-" or a.output:
        write(a.output, result if a.json else "\n".join(printable(x) for x in result.split("\n")))
    return 0


def main(argv=None):
    a = build_parser().parse_args(join_offset(sys.argv[1:] if argv is None else argv))
    for stream in (sys.stdout, sys.stderr):  # names can hold letters the terminal's own encoding lacks
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")
    try:
        return run(a)
    except BrokenPipeError:  # for example: callmagpie FILE | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except re.error as e:
        print(f"error: --internal or --voicemail is not a valid pattern: {e}", file=sys.stderr)
    except (OSError, ValueError, OverflowError, csv.Error) as e:
        print(f"error: {printable_lines(e)}", file=sys.stderr)
    return 2


def printable_lines(e):
    return "\n".join(printable(x) for x in str(e).split("\n"))
