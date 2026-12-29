"""Recognise which phone system wrote an export, from its contents only.

A format is named only when the file matches it fully. Anything less gives
format None and the reason, so the caller can ask instead of guessing.
"""
import csv
import re
from itertools import islice
from typing import NamedTuple, Optional

from .readers import (ASTERISK_COLUMNS, DISPOSITIONS, FREESWITCH_COLUMNS, parse_time,
                      sniff_delimiter)

NAMES = {"asterisk": "Asterisk Master.csv", "asterisk-db": "Asterisk CDR table (FreePBX)",
         "freeswitch": "FreeSWITCH mod_cdr_csv", "cucm": "Cisco Unified CM CDR",
         "csv": "a CSV file, with your column map",
         "zoom-phone-json": "Zoom Phone call history (API JSON: list and detail; made-up samples only so far)",
         "zoom-meetings-json": "Zoom Meetings (dashboard list and participants JSON; a summary, not calls; made-up samples only)",
         "teams-json": "Microsoft Teams call records (Graph callRecord JSON; made-up samples only so far)",
         "genesys-json": "Genesys Cloud CX conversation details (JSON; made-up samples only so far)",
         "webex-json": "Webex Calling detailed call history (JSON; made-up samples only so far)",
         "avaya-cdr": "Avaya Aura Communication Manager CDR (unformatted fixed-width layout; made-up samples only)",
         "freeswitch-json": "FreeSWITCH mod_cdr_json (unverified: no real export checked yet)",
         "freeswitch-xml": "FreeSWITCH mod_cdr_xml (unverified: no real export checked yet)",
         "freeswitch-sqlite": "FreeSWITCH mod_cdr_sqlite (unverified: no real export checked yet)"}
SAMPLE_ROWS = 50
UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
UNIQUEID = re.compile(r"(.+-)?\d{9,11}\.\d+")
CAUSE = re.compile(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)+|NONE")
ASTERISK_DB = {"calldate", "src", "dst", "duration", "billsec", "disposition", "uniqueid"}
CUCM = {"globalCallID_callId", "globalCallID_callManagerId", "dateTimeOrigination",
        "dateTimeConnect", "dateTimeDisconnect", "callingPartyNumber"}


class Guess(NamedTuple):
    format: Optional[str]
    reason: str
    advised: bool = False  # the reason already says what to do


def avaya_like(text):
    """Fixed-width Avaya records: at least three lines of 42+ characters that start with a time, with
    no commas, tabs or semicolons. A `date YYYY-MM-DD` line is ignored."""
    lines = [l for l in text.splitlines() if l.strip() and not l.lower().lstrip().startswith("date ")][:20]
    return len(lines) >= 3 and all(
        len(l) >= 42 and l[:4].isdigit() and l[4:8].replace(" ", "").isdigit() and not set(l) & set(",;\t")
        for l in lines)


def first_rows(text, delimiter=None, limit=SAMPLE_ROWS):
    rows = csv.reader(text.splitlines(), delimiter=delimiter or sniff_delimiter(text))
    return list(islice(([c.strip() for c in r] for r in rows if any(c.strip() for c in r)), limit))


def is_time(value):
    try:
        return parse_time(value) is not None
    except (ValueError, OverflowError):
        return False


def is_count(value):
    return re.fullmatch(r"\d+", value) is not None


def asterisk_row(r):
    """None when the row is a default cdr_csv row, else what is wrong with it."""
    if not 16 <= len(r) <= 21:
        return "field count"
    c = dict(zip(ASTERISK_COLUMNS, r))
    if c["disposition"].upper() not in DISPOSITIONS or not is_time(c["start"]) \
            or not (is_count(c["duration"]) and is_count(c["billsec"])):
        return "field order"
    if not UNIQUEID.fullmatch(c.get("uniqueid", "")):
        return "uniqueid"
    return None


def freeswitch_row(r):
    if len(r) != len(FREESWITCH_COLUMNS):
        return False
    c = dict(zip(FREESWITCH_COLUMNS, r))
    return bool(is_time(c["start_stamp"]) and is_time(c["end_stamp"]) and CAUSE.fullmatch(c["hangup_cause"])
                and UUID.fullmatch(c["uuid"]) and is_count(c["duration"]) and is_count(c["billsec"])
                and (not c["bleg_uuid"] or UUID.fullmatch(c["bleg_uuid"])))


def detect(text, delimiter=None, columns=None):
    """Guess(format or None, reason)."""
    if columns:
        if "hangup_cause" in columns:
            return Guess("freeswitch", "--columns names FreeSWITCH fields")
        if "disposition" in columns:
            return Guess("asterisk", "--columns names Asterisk fields")
        return Guess(None, "--columns does not show which phone system wrote the file")
    if text.lstrip()[:1] in ("{", "[") and (('"meetings"' in text[:20000] and '"uuid"' in text[:20000])
                                             or ('"meeting_number"' in text[:20000] and '"participants"' in text[:20000])) \
            and '"call_path"' not in text[:20000] and '"call_logs"' not in text[:20000]:
        return Guess("zoom-meetings-json", "its records have Zoom Meetings (dashboard list or participants)")
    if text.lstrip()[:1] in ("{", "[") and ('"call_path"' in text[:20000] or '"call_history"' in text[:20000]
                                             or '"call_elements"' in text[:20000] or '"call_logs"' in text[:20000]):
        return Guess("zoom-phone-json", "its records have Zoom Phone call history (list or detail)")
    if text.lstrip()[:1] in ("{", "[") and '"Correlation ID"' in text[:20000] and '"Start time"' in text[:20000]:
        return Guess("webex-json", "its records have Webex Calling detailed call history fields")
    if text.lstrip()[:1] in ("{", "[") and '"conversationId"' in text[:20000] and '"participants"' in text[:20000]:
        return Guess("genesys-json", "its records have Genesys conversations with participants and sessions")
    if text.lstrip()[:1] in ("{", "[") and '"sessions"' in text[:20000] and '"segments"' in text[:20000]:
        return Guess("teams-json", "its records have Microsoft Graph call sessions and segments")
    if text.lstrip()[:1] in ("{", "[") and '"variables"' in text[:20000] and '"caller' in text[:20000]:
        return Guess("freeswitch-json", "its records have FreeSWITCH's variables and caller profile (mod_cdr_json)")
    if text.lstrip()[:1] == "<" and "<cdr" in text[:2000] and "<variables>" in text:
        return Guess("freeswitch-xml", "its records have FreeSWITCH's variables section (mod_cdr_xml)")
    if text.lstrip()[:1] in ("{", "["):
        return Guess(None, "this looks like JSON, and CallMagpie reads text tables (CSV) only", True)
    if avaya_like(text):
        return Guess("avaya-cdr", "its lines are fixed-width Avaya Aura call records (unformatted layout)")
    rows = first_rows(text, delimiter)
    header = rows[0] if rows else []
    if ASTERISK_DB <= {c.lower() for c in header}:
        return Guess("asterisk-db", "its header has calldate, disposition and uniqueid")
    if CUCM <= set(header):
        return Guess("cucm", "its header has the Cisco globalCallID and dateTime columns")
    if "varVQMetrics" in header or {"callIdentifier", "numberPacketsLost"} <= set(header):
        return Guess(None, "this is a Cisco call-quality (CMR) file: give the CDR file, and add this one with --cmr", True)
    faults = [asterisk_row(r) for r in rows]
    if rows and not any(faults):
        return Guess("asterisk", "every row checked has Asterisk's default fields")
    if rows and all(freeswitch_row(r) for r in rows):
        return Guess("freeswitch", "every row checked has FreeSWITCH's default fields")
    # Not a full match. Say what it resembles, but leave the choice to the reader.
    if rows and set(faults) <= {None, "uniqueid"}:
        return Guess(None, "it resembles Asterisk's Master.csv, but some rows have no uniqueid, so the rows of one "
                           "call cannot be joined. Use --format asterisk to read it anyway", True)
    some_asterisk = None in faults
    some_freeswitch = any(freeswitch_row(r) for r in rows)
    if some_asterisk or some_freeswitch:
        like = "Asterisk's Master.csv" if some_asterisk else "FreeSWITCH's mod_cdr_csv"
        bad = next(i for i, r in enumerate(rows, 1) if (asterisk_row(r) if some_asterisk else not freeswitch_row(r)))
        return Guess(None, f"some rows look like {like}, but row {bad} does not")
    if header and any(UUID.fullmatch(c) for c in header) and any(CAUSE.fullmatch(c) for c in header):
        return Guess(None, "it resembles FreeSWITCH with a custom template. Give its field order with --columns", True)
    return Guess(None, "it does not match a format CallMagpie knows")
