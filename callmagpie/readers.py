"""Readers that turn rows of a call-record export into call legs.

Each reader returns a dict ("leg") with the same keys, so the rest of the
pipeline does not care which phone system wrote the file. Standard library
only.
"""
import csv
import io
import json
import math
import re
import sqlite3
import xml.etree.ElementTree as ET
from urllib.parse import unquote
from collections import Counter
from datetime import datetime, timedelta, timezone

# Column order of Asterisk cdr_csv (Master.csv); uniqueid and userfield only
# when loguniqueid / loguserfield are on. newcdrcolumns=yes appends peeraccount, linkedid and sequence (#59).
ASTERISK_COLUMNS = ("accountcode src dst dcontext clid channel dstchannel lastapp lastdata start "
                    "answer end duration billsec disposition amaflags uniqueid userfield "
                    "peeraccount linkedid sequence").split()
# The "example" template of FreeSWITCH mod_cdr_csv (its default).
FREESWITCH_COLUMNS = ("caller_id_name caller_id_number destination_number context start_stamp "
                      "answer_stamp end_stamp duration billsec hangup_cause uuid bleg_uuid accountcode "
                      "read_codec write_codec").split()
# FreeSWITCH logs written by mod_cdr_json, mod_cdr_xml and mod_cdr_sqlite. Each record is read into the same
# variable names as mod_cdr_csv, so they reuse the FreeSWITCH reader. Not yet checked against real exports.
FS_STRUCTURED = ("freeswitch-json", "freeswitch-xml", "freeswitch-sqlite")
TEAMS_STRUCTURED = ("teams-json",)
ZOOM_STRUCTURED = ("zoom-phone-json",)
# Zoom Meetings is a summary, not calls: the CLI handles it (callmagpie/meetings.py), so it is not read as call rows.
ZOOM_MEETINGS = ("zoom-meetings-json",)
GENESYS_STRUCTURED = ("genesys-json",)
WEBEX_STRUCTURED = ("webex-json",)
AVAYA_STRUCTURED = ("avaya-cdr",)
FORMATS = ("asterisk", "asterisk-db", "freeswitch", "cucm", "csv") + FS_STRUCTURED + TEAMS_STRUCTURED + ZOOM_STRUCTURED + ZOOM_MEETINGS + GENESYS_STRUCTURED + WEBEX_STRUCTURED + AVAYA_STRUCTURED
NO_HEADER = ("asterisk", "freeswitch")
VENDOR_FIELDS = ("accountcode", "dcontext", "lastapp", "lastdata", "disposition", "amaflags",
                 "userfield", "did", "recordingfile", "peeraccount", "sequence",
                 "context", "hangup_cause", "read_codec", "write_codec", "last_app", "sip_hangup_disposition",
                 "origCause_value", "destCause_value", "origDeviceName", "destDeviceName", "huntPilotDN",
                 "lastRedirectDn", "origCallTerminationOnBehalfOf", "destCallTerminationOnBehalfOf",
                 "origCalledPartyRedirectReason", "lastRedirectRedirectReason", "joinOnBehalfOf",
                 "origCalledPartyRedirectOnBehalfOf", "lastRedirectRedirectOnBehalfOf", "totalWaitTimeInQueue",
                 "read_rate", "write_rate", "original_read_codec", "cc_agent_type", "cc_side",
                 "origMediaCap_payloadCapability", "destMediaCap_payloadCapability",
                 "hold_accum_seconds", "clientMatterCode", "authCodeDescription",
                 "outpulsedCallingPartyNumber", "outpulsedCalledPartyNumber", "callSecuredStatus",
                 "origIpv4v6Addr", "destIpv4v6Addr")
DISPOSITIONS = {"ANSWERED", "NO ANSWER", "BUSY", "FAILED", "CONGESTION"}
STATES = ("ongoing", "ended", "missed", "abandoned")
DIRECTIONS = ("inbound", "outbound", "internal", "unknown")
MAP_KEYS = ("callId group start answer end duration talk caller callerName callee agent state "
            "direction queue queueWait wrapUp mos jitter latency loss").split()
STATE_WORDS = {
    "ended": "answered completed connected ended success",
    "missed": "missed unanswered noanswer no_answer busy failed congestion rejected declined "
              "cancel cancelled canceled timeout voicemail",
    "abandoned": "abandoned abandon",
    "ongoing": "ongoing active inprogress in_progress",
}
STATE_WORDS = {w: s for s, words in STATE_WORDS.items() for w in words.split()}
# ITU-T Q.850 cause values used by CUCM CDRs (and SIP gateways).
Q850 = {"0": "", "1": "unallocated number", "3": "no route to destination", "16": "normal clearing",
        "17": "user busy", "18": "no user responding", "19": "no answer", "21": "call rejected",
        "27": "destination out of order", "28": "invalid number format", "31": "normal, unspecified",
        "34": "no circuit or channel available", "38": "network out of order", "41": "temporary failure",
        "42": "switching equipment congested", "47": "resource unavailable", "57": "bearer capability not allowed",
        "58": "bearer capability not available", "63": "service or option unavailable",
        "65": "bearer capability not implemented", "79": "service not implemented",
        "88": "incompatible destination", "102": "recovery on timer expiry", "127": "interworking, unspecified"}


# CUCM payloadCapability values (origMediaCap / destMediaCap). 0 means no media.
CUCM_CODECS = {"2": "G.711 A-law 64k", "3": "G.711 A-law 56k", "4": "G.711 u-law 64k", "5": "G.711 u-law 56k",
               "6": "G.722 64k", "7": "G.722 56k", "8": "G.722 48k", "11": "G.729", "12": "G.729 Annex A",
               "15": "G.729 Annex B", "16": "G.729 Annex A+B", "18": "GSM full rate", "19": "GSM half rate",
               "20": "GSM enhanced full rate", "82": "G.726 32k", "83": "G.726 24k", "84": "G.726 16k",
               "86": "iLBC", "89": "iSAC", "90": "Opus"}


def cucm_codec(value):
    """A CUCM payloadCapability value as a name; unknown numbers stay visible as 'codec N'."""
    v = (value or "").strip()
    if not v:
        return ""
    if v == "0":
        return "no media"
    return CUCM_CODECS.get(v, f"codec {v}")


# ---------- time and small parsers ----------

def parse_tz(text):
    """'UTC', 'Z', '+01:00', '-0500' or an IANA name such as 'Europe/London'."""
    if not text or text.upper() in ("UTC", "Z", "GMT"):
        return timezone.utc
    m = re.fullmatch(r"([+-])(\d{1,2}):?(\d{2})", text.strip())
    if m:
        d = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        return timezone(d if m.group(1) == "+" else -d)
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(text)
    except Exception:
        raise ValueError(f"unknown time zone {text!r}: use an offset such as +01:00, "
                         "or install the tzdata package for IANA names") from None


def parse_time(value, tz=timezone.utc, fmt=None):
    """A UTC datetime from ISO 8601, 'YYYY-MM-DD HH:MM:SS', epoch seconds or fmt.
    Times without an offset are read in tz. Empty, 0 and all-zero dates give None."""
    value = (value or "").strip()
    if not value or value == "0" or value.startswith("0000-"):
        return None
    if fmt:
        dt = datetime.strptime(value, fmt)
    elif re.fullmatch(r"\d{9,11}(\.\d+)?", value):
        return datetime.fromtimestamp(float(value), timezone.utc)
    elif re.fullmatch(r"\d{15,17}", value):  # microseconds since the epoch
        return datetime.fromtimestamp(int(value) / 1e6, timezone.utc)
    else:
        v = value[:-1] + "+00:00" if value.endswith("Z") else value
        v = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], v, count=1)
        dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def num(value):
    """A finite number, or None. "nan" and "inf" are not numbers JSON can hold."""
    try:
        n = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def seconds(value):
    """A number of seconds, also when written as H:MM:SS."""
    m = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)", str(value).strip())
    return float(int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])) if m else num(value)


# What the Open CDR schema allows for each quality figure.
QOS_RANGE = {"mosScore": (1.0, 5.0), "packetLossPercent": (0.0, 100.0)}


def usable_quality(n, qos, warn):
    """Leave out quality figures that cannot be right, and say so."""
    out = {}
    for k, v in qos.items():
        low, high = QOS_RANGE.get(k, (0.0, math.inf))
        if v is None:
            continue
        if low <= v <= high:
            out[k] = v
        else:
            warn(f"row {n}: {k} {v:g} is not possible, left out")
    return out


def parse_clid(clid):
    """'"Front Desk" <201>' -> ('Front Desk', '201')."""
    m = re.match(r'\s*"?([^"<]*?)"?\s*<([^>]*)>', clid or "")
    return (m.group(1).strip(), m.group(2).strip()) if m else ("", (clid or "").strip())


def device(channel):
    """'PJSIP/201-0000001a' -> 'PJSIP/201'; 'Local/201@from-queue-0000000c;1' -> 'Local/201@from-queue'."""
    return re.sub(r"-[0-9a-fA-F]{6,}(;\d)?$", "", (channel or "").strip())


def channel_ext(channel):
    m = re.match(r"[^/]+/([^@;/]+?)(-[0-9a-fA-F]{6,})?(@|;|$)", (channel or "").strip())
    return m.group(1) if m else ""


# ---------- reading rows ----------

def sniff_delimiter(sample):
    first = sample.splitlines()[0] if sample else ""
    return max(",\t;|", key=first.count) if first else ","


def base_format(fmt):
    """The reader family: the FreeSWITCH formats share one reader."""
    return "freeswitch" if fmt in FS_STRUCTURED else fmt


def flatten_record(variables, profile, decode=False):
    """One record as a flat dict of names. The channel variables win; the caller profile fills
    the caller and destination names when the variables do not have them. `decode` undoes the
    URL encoding FreeSWITCH puts on values in mod_cdr_json and mod_cdr_xml (%20 for a space)."""
    def text(v):
        v = "" if v is None else str(v)
        return unquote(v) if decode else v
    row = {k: text(v) for k, v in (profile or {}).items() if not isinstance(v, (dict, list))}
    row.update({k: text(v) for k, v in (variables or {}).items() if not isinstance(v, (dict, list))})
    return row


def json_records(text):
    """mod_cdr_json writes one JSON object per call, one after another or in a list."""
    dec, pos, out = json.JSONDecoder(), 0, []
    text = text.strip()
    while pos < len(text):
        obj, pos = dec.raw_decode(text, pos)
        out.extend(obj if isinstance(obj, list) else [obj])
        while pos < len(text) and text[pos] in " \t\r\n,":
            pos += 1
    return out


def fs_json_row(obj):
    profile = ((obj.get("callflow") or [{}])[0] or {}).get("caller_profile") or {}
    return flatten_record(obj.get("variables") or {}, profile, decode=True)


def xml_records(text):
    """mod_cdr_xml writes one <cdr> element per call; they are wrapped in one root to parse."""
    text = re.sub(r"<\?xml[^>]*\?>", "", text)
    root = ET.fromstring("<cdrs>" + text + "</cdrs>")
    out = []
    for cdr in root.iter("cdr"):
        variables = {kid.tag: kid.text or "" for box in cdr.iter("variables") for kid in box}
        # The first call flow's own caller profile, as the JSON reader does. Nested originator
        # or originatee profiles are deeper down and must not override the call's names.
        flow = cdr.find("callflow")
        box = flow.find("caller_profile") if flow is not None else None
        profile = {kid.tag: kid.text or "" for kid in box} if box is not None else {}
        out.append(flatten_record(variables, profile, decode=True))
    return out


def sqlite_records(data):
    """mod_cdr_sqlite keeps one row per call in a table named cdr; its columns are the variable names."""
    con = sqlite3.connect(":memory:")
    try:
        if not hasattr(con, "deserialize"):  # added in Python 3.11
            raise ValueError("reading an SQLite file needs Python 3.11 or newer; export the rows as CSV instead")
        con.deserialize(data)
        con.row_factory = sqlite3.Row
        names = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
        table = "cdr" if "cdr" in names else (names[0] if names else None)
        if table is None:
            return []
        rows = [{k: ("" if r[k] is None else str(r[k])) for k in r.keys()}
                for r in con.execute(f'select * from "{table}"')]
        for row in rows:  # mod_cdr_sqlite names the column account_code; the CSV and JSON readers use accountcode (#59)
            if "account_code" in row and "accountcode" not in row:
                row["accountcode"] = row["account_code"]
        return rows
    finally:
        con.close()


def sqlite_to_json(data):
    """The rows of a mod_cdr_sqlite database file as JSON text, so the readers take one path."""
    try:
        return json.dumps(sqlite_records(data))
    except sqlite3.Error as e:
        raise ValueError(str(e)) from None


TEAMS_MAP = {"callId": "callId", "group": "group", "start": "start", "answer": "answer", "end": "end",
             "caller": "caller", "callee": "callee", "state": "state"}


TEAMS_PHONE = re.compile(r"\+\d{4,15}")


def teams_phone(endpoint):
    """The phone number of a Graph endpoint, only when it is in E.164 form (+ and digits); else blank."""
    if not isinstance(endpoint, dict):
        return ""
    for ident in (endpoint.get("associatedIdentity"), endpoint.get("identity")):
        if not isinstance(ident, dict):
            continue
        phone = ident.get("phone")
        # A phone identity is {id: E.164}; the older shape nests it under "phone". A user GUID never matches.
        for num in (ident.get("id"), phone.get("id") if isinstance(phone, dict) else None):
            if isinstance(num, str) and TEAMS_PHONE.fullmatch(num.strip()):
                return num.strip()
    return ""


def teams_parties(session):
    """Caller and callee of one session: the first segment (by start) that has a number on that side,
    else the session's own endpoint. Anything not in E.164 form, or missing, stays blank."""
    segs = sorted((sg for sg in session.get("segments") or [] if isinstance(sg, dict)),
                  key=lambda sg: sg.get("startDateTime") or "")
    out = {}
    for side in ("caller", "callee"):
        out[side] = next((teams_phone(sg.get(side)) for sg in segs if teams_phone(sg.get(side))), "")
        out[side] = out[side] or teams_phone(session.get(side))
    return out


def teams_rows(text):
    """Microsoft Graph callRecord JSON: one record, a page with "value", or several pages or files pasted
    one after another. One row per session (a session is one leg of a call); a session seen in two pages
    counts once. Caller and callee are filled only where an endpoint carries a phone number in E.164 form;
    otherwise they stay blank, never guessed."""
    records = []
    for obj in json_records(text):
        if isinstance(obj, dict) and isinstance(obj.get("value"), list):
            records.extend(obj["value"])
        else:
            records.append(obj)
    seen, rows = set(), []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        rid = rec.get("id") or ""
        for s in rec.get("sessions") or []:
            key = (rid, s.get("id") or json.dumps(s, sort_keys=True))
            if key in seen:
                continue
            seen.add(key)
            segs = s.get("segments") or []
            failed = bool(s.get("failureInfo")) or any(sg.get("failureInfo") for sg in segs)
            starts = sorted(sg.get("startDateTime") for sg in segs if sg.get("startDateTime"))
            state = "missed" if failed else ("ended" if segs else "")
            party = teams_parties(s)
            rows.append({"callId": rid, "group": rid, "start": s.get("startDateTime") or "",
                         "answer": starts[0] if state == "ended" and starts else "",
                         "end": s.get("endDateTime") or "", "caller": party["caller"],
                         "callee": party["callee"], "state": state})
    return rows


def teams_leg(n, row, tz, fmt_time, warn):
    return generic_leg(n, row, TEAMS_MAP, {}, tz, fmt_time, warn)


ZOOM_MAP = {"callId": "callId", "group": "group", "start": "start", "answer": "answer", "end": "end",
            "caller": "caller", "callee": "callee", "state": "state", "direction": "direction"}


def zoom_number(obj, side):
    """The caller or callee number: the DID (E.164) when present, else the extension number. Names are
    not used as numbers."""
    return (obj.get(f"{side}_did_number") or obj.get(f"{side}_ext_number") or "").strip()


ZOOM_NUMBER_FIELDS = ("caller_did_number", "caller_ext_number", "callee_did_number", "callee_ext_number")


def zoom_rows(text):
    """Zoom Phone call history JSON, in two parts that may come in any order or several pasted files:
    the list ("call_history", one row per call) and the detail (one per call, with "call_path": the call
    legs). Each call's legs come from its detail: "call_path", or "call_elements" (which replaces it in the
    current docs). A call with only a list row gets one summary row and a warning that its legs are missing.
    A call seen twice (in the list and in a detail) counts once. The per-user list (GET
    /phone/users/{userId}/call_history) has no call id at the top; its rows are in "call_elements" and are
    read as list rows, not as one call."""
    lists, details = [], []
    for doc in json_records(text):
        if not isinstance(doc, dict):
            continue
        if isinstance(doc.get("call_history"), list):
            lists.extend(doc["call_history"])
        elif isinstance(doc.get("call_logs"), list):
            lists.extend(doc["call_logs"])
        elif isinstance(doc.get("call_elements"), list) and not (doc.get("call_history_uuid") or doc.get("id")):
            lists.extend(doc["call_elements"])
        elif "call_path" in doc or "call_elements" in doc:
            details.append(doc)
    detailed = {d.get("call_history_uuid") or d.get("id") or "" for d in details}
    seen, rows = set(), []

    def row(uuid, obj, summary):
        return {"callId": uuid, "group": uuid, "start": obj.get("start_time") or "",
                "answer": obj.get("answer_time") or "", "end": obj.get("end_time") or "",
                "caller": zoom_number(obj, "caller"), "callee": zoom_number(obj, "callee"),
                "state": "ended" if obj.get("answer_time") else "",
                "direction": (obj.get("direction") or "").lower(), "summary": summary}

    for d in details:
        uuid = d.get("call_history_uuid") or d.get("id") or ""
        legs = d.get("call_path") or d.get("call_elements") or []
        if not legs:
            key = (uuid, "")
            if key not in seen:
                seen.add(key)
                rows.append(row(uuid, d, False))
            continue
        for i, leg in enumerate(legs):
            key = (uuid, leg.get("id") or leg.get("call_element_id") or str(i))
            if key in seen:
                continue
            seen.add(key)
            # A leg may not repeat its numbers or direction: take them from the call when the leg has none.
            fields = {k: d[k] for k in ZOOM_NUMBER_FIELDS if d.get(k)}
            fields.update({k: v for k, v in leg.items() if v not in (None, "")})
            fields["direction"] = leg.get("direction") or d.get("direction") or ""
            rows.append(row(uuid, fields, False))
    for item in lists:
        uuid = item.get("call_history_uuid") or item.get("id") or ""
        # One call can have several elements (legs) in the per-user list; each is its own row.
        element = item.get("call_element_id") or ""
        if uuid in detailed or (uuid, element) in seen:
            continue
        seen.add((uuid, element))
        rows.append(row(uuid, item, True))
    return rows


def zoom_leg(n, row, tz, fmt_time, warn):
    if row.get("summary"):
        warn(f"row {n}: only the call list was given for this call; its legs (the call detail) are missing")
    cmap = ZOOM_MAP if row.get("state") else {k: v for k, v in ZOOM_MAP.items() if k != "state"}
    return generic_leg(n, row, cmap, {}, tz, fmt_time, warn)


GENESYS_MAP = {"callId": "callId", "group": "group", "start": "start", "answer": "answer", "end": "end",
               "caller": "caller", "callee": "callee", "state": "state", "direction": "direction"}


def genesys_number(value):
    """Genesys ani/dnis can be "tel:+15550100" or "sip:...". Keep only plain phone numbers."""
    v = (value or "").strip()
    for prefix in ("tel:", "sip:"):
        if v.startswith(prefix):
            v = v[len(prefix):]
    v = re.split(r"[;@]", v)[0].strip()
    return v if re.fullmatch(r"\+?\d+", v) else ""


GENESYS_PERSON_PURPOSES = ("agent", "user")


def genesys_rows(text):
    """Genesys Cloud conversation details: a query response ("conversations"), a jobs result, or one
    conversation, several pages or files pasted one after another. One row per voice session; all the
    sessions of one conversation share its callId, so the call is counted once. Chat, email and other
    digital sessions are skipped and counted in a note. A session seen in two pages counts once."""
    convs = []
    for obj in json_records(text):
        if isinstance(obj, dict) and isinstance(obj.get("conversations"), list):
            convs.extend(obj["conversations"])
        else:
            convs.append(obj)
    seen, rows, skipped = set(), [], 0
    for conv in convs:
        if not isinstance(conv, dict):
            continue
        cid = conv.get("conversationId") or ""
        for p in conv.get("participants") or []:
            pid = p.get("participantId") or ""
            purpose = (p.get("purpose") or "").lower()
            for s in p.get("sessions") or []:
                key = (cid, pid, s.get("sessionId") or "")
                if key in seen:
                    continue
                seen.add(key)
                if (s.get("mediaType") or "") != "voice":
                    skipped += 1
                    continue
                segs = s.get("segments") or []
                starts = sorted(x.get("segmentStart") for x in segs if x.get("segmentStart"))
                ends = sorted(x.get("segmentEnd") for x in segs if x.get("segmentEnd"))
                # A customer can sit in Interact for a whole interaction, and voicemail is not a person: the
                # answer comes only from an interact segment of an agent or user participant.
                answer = ""
                if purpose in GENESYS_PERSON_PURPOSES:
                    answer = min((x["segmentStart"] for x in segs
                                  if x.get("segmentType") == "interact" and x.get("segmentStart")), default="")
                # The documented direction: the session's own, else the conversation's originatingDirection.
                direction = (s.get("direction") or conv.get("originatingDirection") or "").strip().lower()
                row = {"callId": cid, "group": cid, "start": starts[0] if starts else "", "answer": answer,
                       "end": ends[-1] if ends else "", "caller": genesys_number(s.get("ani")),
                       "callee": genesys_number(s.get("dnis")), "direction": direction}
                if answer:
                    row["state"] = "ended"  # talk segment seen; other states are not guessed
                rows.append(row)
    if skipped:
        rows.append({"note": f"{skipped} non-voice session(s) skipped (chat, email or messaging)"})
    return rows


def genesys_leg(n, row, tz, fmt_time, warn):
    if "note" in row:
        warn(f"row {n}: {row['note']}")
        return None
    cmap = GENESYS_MAP if row.get("state") else {k: v for k, v in GENESYS_MAP.items() if k != "state"}
    return generic_leg(n, row, cmap, {}, tz, fmt_time, warn)


WEBEX_MAP = {"callId": "callId", "group": "group", "start": "start", "answer": "answer", "end": "end",
             "caller": "caller", "callee": "callee", "state": "state", "direction": "direction"}


WEBEX_DIRECTIONS = {"originating": "outbound", "terminating": "inbound"}


def webex_utc(value):
    """Webex's documented Release time can be "2023-10-12 21:22:32.621" with no offset. The docs say it is UTC,
    so it is read as UTC (not in the --tz zone). Values with an offset are left as they are."""
    v = (value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d+)?", v):
        return v.replace(" ", "T") + "Z"
    return v


def webex_rows(text):
    """Webex Calling detailed call history: an API page ("items", from /v1/cdr_feed or /v1/cdr_stream) or
    one record, several pages or files pasted one after another. One row per record. Records with the same
    Correlation ID are the legs of one call, so they share a call ID. A record seen twice (same Report ID,
    for example across two pages) counts once. Rows are sorted by call start, because cdr_stream returns
    records in the order they were stored."""
    records = []
    for obj in json_records(text):
        if isinstance(obj, dict) and isinstance(obj.get("items"), list):
            records.extend(obj["items"])
        else:
            records.append(obj)
    seen, recs = set(), []
    for r in records:
        if not isinstance(r, dict):
            continue
        key = r.get("Report ID") or json.dumps(r, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        recs.append(r)
    recs.sort(key=lambda r: r.get("Start time") or "")
    rows = []
    for r in recs:
        cid = r.get("Correlation ID") or r.get("Call ID") or r.get("Report ID") or ""
        raw_direction = (r.get("Direction") or "").strip().lower()
        # SIP_ENTERPRISE between two Webex numbers is an internal call (#59). This meaning is from a community
        # thread, not an official definition; the README says so.
        call_type = (r.get("Call type") or "").strip().upper()
        direction = "internal" if call_type == "SIP_ENTERPRISE" else WEBEX_DIRECTIONS.get(raw_direction, raw_direction)
        rows.append({"callId": cid, "group": cid, "start": webex_utc(r.get("Start time")),
                     "answer": webex_utc(r.get("Answer time")), "end": webex_utc(r.get("Release time")),
                     "caller": (r.get("Calling number") or "").strip(),
                     "callee": (r.get("Called number") or "").strip(),
                     "direction": direction,
                     # An automated attendant (menu) answers, not a person (#59).
                     "autoAttendant": "automatedattendant" in (r.get("User type") or "").strip().lower(),
                     # Only an answer time sets "ended"; Call outcome is not read as the answer.
                     "state": "ended" if r.get("Answer time") else ""})
    return rows


def webex_leg(n, row, tz, fmt_time, warn):
    cmap = WEBEX_MAP if row.get("state") else {k: v for k, v in WEBEX_MAP.items() if k != "state"}
    leg = generic_leg(n, row, cmap, {}, tz, fmt_time, warn)
    if leg and row.get("autoAttendant"):
        leg["person"] = False  # answered by the system: the call reached a menu, not a person
    return leg


AVAYA_MAP = {"callId": "callId", "group": "group", "start": "start", "end": "end",
             "caller": "caller", "callee": "callee", "direction": "direction"}
# Condition code (position 9) as the field descriptions give it: 9 incoming or tandem, A outgoing.
# Other codes do not say the direction, so none is guessed.
# From the field descriptions: 0 intraswitch (internal); B, K, M outgoing (outbound); J incoming trunk (inbound).
# 7 (ARS) overrides A per the same page, so it is read as outbound: an inference, not checked on a switch.
AVAYA_DIRECTIONS = {"0": "internal", "9": "inbound", "J": "inbound",
                    "A": "outbound", "B": "outbound", "K": "outbound", "M": "outbound", "7": "outbound"}


def avaya_date(text):
    m = re.search(r"^\s*date\s+(\d{4}-\d{2}-\d{2})\s*$", text, re.M | re.I)
    return datetime.strptime(m.group(1), "%Y-%m-%d") if m else None


def avaya_rows(text):
    """Avaya Aura Communication Manager call records, the unformatted fixed-width layout (CM 4.0 and later).
    Columns are 1-based: 1-4 time the call ended (hhmm), 5-8 duration (hours, minutes, tenths of a minute),
    9 condition code (direction, see AVAYA_DIRECTIONS), 18-32 dialed number, 33-42 calling number. Trailing or
    leading NUL bytes and carriage returns (positions 107-109 are NULs in a raw capture) are removed first.
    One record is one call; the layout has no
    call ID. The records carry no date, so a line `date YYYY-MM-DD` above them gives the day. The clock going
    back by more than 12 hours means midnight has passed. Start = end minus duration. The layout has no
    answer time, so no call is marked answered. Times have no offset, so --tz applies."""
    date = avaya_date(text)
    if date is None:
        return [{"note": "no date given: add a line `date YYYY-MM-DD` above the records (the day the file "
                         "covers); the records were not read"}]
    rows, day, prev = [], 0, None
    for k, line in enumerate(text.splitlines(), 1):
        line = line.strip("\x00\r")
        if not line.strip() or re.fullmatch(r"\s*date\s+\S+\s*", line, re.I):
            continue
        field = line[0:8]
        if len(line) < 42 or not field[:4].isdigit() or time_of_day_bad(field[:4]) or not field[4:8].isdigit():
            rows.append({"note": f"line {k}: not an unformatted Avaya Aura record, or a time change (9999); skipped"})
            continue
        cur = int(field[0:2]) * 60 + int(field[2:4])
        if prev is not None and prev - cur > 720:
            day += 1
        prev = cur
        end = date + timedelta(days=day, minutes=cur)
        row = {"callId": str(k), "group": str(k), "start": "",
               "end": end.strftime("%Y-%m-%d %H:%M:%S"),
               "caller": line[32:42].strip(), "callee": line[17:32].strip(),
               "direction": AVAYA_DIRECTIONS.get(line[8], "")}
        if field[4:8] == "9999":
            # In progress during a time change: the duration is not a real one, so no start is worked out.
            row["warning"] = "duration 9999 (in progress during a time change); start time left blank"
        else:
            seconds = int(field[4]) * 3600 + int(field[5:7]) * 60 + int(field[7]) * 6
            row["start"] = (end - timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")
        rows.append(row)
    return rows


def time_of_day_bad(hhmm):
    return int(hhmm[0:2]) > 23 or int(hhmm[2:4]) > 59


def avaya_leg(n, row, tz, fmt_time, warn):
    if "note" in row:
        warn(f"row {n}: {row['note']}" if not row["note"].startswith("line") else row["note"])
        return None
    if row.get("warning"):
        warn(f"row {n}: {row['warning']}")
    return generic_leg(n, row, AVAYA_MAP, {}, tz, fmt_time, warn)


def structured_rows(text, fmt):
    if fmt == "freeswitch-json":
        return [fs_json_row(o) for o in json_records(text)]
    if fmt == "freeswitch-xml":
        return xml_records(text)
    return json.loads(text)  # freeswitch-sqlite: rows already read by sqlite_to_json


def read_rows(f, fmt, columns=None, delimiter=None):
    """Yield (row number, {column: value}). Headerless formats use columns or
    the format's default order; others read the header row."""
    text = f.read()
    if fmt in ZOOM_STRUCTURED:
        for n, rec in enumerate(zoom_rows(text), 1):
            yield n, rec
        return
    if fmt in TEAMS_STRUCTURED:
        for n, rec in enumerate(teams_rows(text), 1):
            yield n, rec
        return
    if fmt in AVAYA_STRUCTURED:
        for n, rec in enumerate(avaya_rows(text), 1):
            yield n, rec
        return
    if fmt in WEBEX_STRUCTURED:
        for n, rec in enumerate(webex_rows(text), 1):
            yield n, rec
        return
    if fmt in GENESYS_STRUCTURED:
        for n, rec in enumerate(genesys_rows(text), 1):
            yield n, rec
        return
    if fmt in FS_STRUCTURED:
        for n, rec in enumerate(structured_rows(text, fmt), 1):
            if rec:
                yield n, rec
        return
    # Parse the text itself, not its lines: a quoted field may hold a line break (#33 follow-up).
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter or sniff_delimiter(text))
    header = None
    if fmt in NO_HEADER:
        header = columns or (FREESWITCH_COLUMNS if fmt == "freeswitch" else None)
    for n, row in enumerate(rows, 1):
        if not any(c.strip() for c in row):
            continue
        if header is None and fmt == "asterisk":
            cols = ASTERISK_COLUMNS[:17] if len(row) == 17 else ASTERISK_COLUMNS
            yield n, dict(zip(cols, row))
            continue
        if header is None:
            header = [c.strip() for c in row]
            if fmt == "asterisk-db":
                header = [c.lower() for c in header]
            continue
        if fmt == "cucm" and row[0].strip().upper() == "INTEGER":
            continue  # CUCM's second header row holds data types
        yield n, dict(zip(header, row))


def read_header(text, delimiter=None):
    """The column names in the first row of text that is not blank."""
    for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter or sniff_delimiter(text)):
        if any(c.strip() for c in row):
            return [c.strip() for c in row]
    return []


def new_leg(n, **kw):
    leg = {"row": n, "id": "", "group": "", "links": [], "parent": "", "start": None, "answer": None, "end": None,
           "talk": 0.0, "src": "", "srcname": "", "dst": "", "did": "", "context": "", "app": "",
           "disposition": "", "answered": False, "person": False, "voicemail": False, "bleg": False,
           "agent": "", "agentName": "", "device": "", "caller_device": "", "queue": "", "state": None,
           "end_calculated": False, "redirected": False, "split": False,
           "direction": None, "queueWait": None, "wrapUp": None, "qos": {}, "raw": {}}
    leg.update(kw)
    return leg


def raw_fields(r):
    return {k: r[k].strip() for k in VENDOR_FIELDS if (r.get(k) or "").strip()}


def times(n, start, answer, end, duration, talk, warn):
    """Fill gaps from durations; None when there is no start."""
    if start is None:
        warn(f"row {n}: no start time, skipped")
        return None
    end = end or start + timedelta(seconds=duration or 0)
    if answer is None and talk:
        answer = end - timedelta(seconds=talk)
    return start, answer, max(end, start)


# ---------- one reader per format ----------

# Applications that play a menu or announcement. A call whose last application is one of these never reached a person.
IVR_APPS = ("background", "waitexten", "playback", "read", "readexten", "authenticate", "playtones", "ivr", "answer", "announce", "perl")


def asterisk_leg(n, r, tz, fmt_time, warn, internal=None):
    """Asterisk cdr_csv Master.csv, or a CDR table export (FreePBX 'cdr')."""
    disp = (r.get("disposition") or "").strip().upper()
    if disp not in DISPOSITIONS:
        warn(f"row {n}: unknown disposition {disp!r}, treated as not answered")
    answered = disp == "ANSWERED"
    bill = num(r.get("billsec")) or 0.0
    t = times(n, parse_time(r.get("start") or r.get("calldate"), tz, fmt_time),
              parse_time(r.get("answer"), tz, fmt_time) if answered else None,
              parse_time(r.get("end"), tz, fmt_time), num(r.get("duration")), bill if answered else 0, warn)
    if t is None:
        return None
    name, number = parse_clid(r.get("clid"))
    dstch = (r.get("dstchannel") or "").strip()
    app = (r.get("lastapp") or "").strip()
    uid = (r.get("uniqueid") or "").strip()
    src_raw = (r.get("src") or "").strip()
    cnum = (r.get("cnum") or number).strip()
    chan = (r.get("channel") or "").strip()
    chan_ext = channel_ext(chan)
    context = (r.get("dcontext") or "").strip()
    # Outbound/internal calls can carry a trunk caller ID in src; prefer the
    # calling extension (cnum/channel) when it shows the call started inside.
    internal_origin = context.lower().startswith(("from-internal", "from-inside"))
    internal_re = internal or re.compile(r"\d{2,5}")
    if internal_origin:
        chan_is_local = chan.lower().startswith("local/")
        chan_is_extension = bool(chan_ext and not chan_is_local and internal_re.fullmatch(chan_ext))
        # Only use channel extension when it is a real endpoint extension (not trunk/Local).
        if chan_is_extension:
            src = chan_ext
        elif cnum and internal_re.fullmatch(cnum):
            # Local/trunk channel: cnum is the calling extension when it matches --internal.
            src = cnum
        else:
            src = src_raw or cnum
    else:
        src = src_raw or cnum
    leg = new_leg(
        n, id=uid, group=(r.get("linkedid") or "").strip() or uid,
        start=t[0], answer=(t[1] or t[0]) if answered else None, end=t[2], talk=bill if answered else 0.0,
        src=src, srcname=(r.get("cnam") or name).strip(),
        dst=(r.get("dst") or "").strip(), did=(r.get("did") or "").strip(),
        context=context, app=app, disposition=disp, answered=answered,
        # A channel can be set for a menu too: when the last application is a menu or announcement,
        # the call ended there and no person answered (#30).
        person=answered and bool(dstch) and app.lower() not in ("voicemail", *IVR_APPS),
        voicemail=app.lower() == "voicemail",
        agent=channel_ext(dstch), device=device(dstch), caller_device=device(r.get("channel")),
        queue=(r.get("lastdata") or "").split(",")[0].strip() if app.lower() == "queue" else "",
        raw=raw_fields(r))
    # The PBX's billable seconds (billsec) can differ by one from end minus answer, because the CDR's answer and
    # end times are truncated. convert.py starts the talk from the end minus billsec, so talk time matches (#31).
    leg["billable"] = answered and bill > 0
    # Keep raw channels for Local/ half-pair joining.
    leg["channel_raw"] = (r.get("channel") or "").strip()
    leg["dstchannel_raw"] = dstch
    # Connected before the phone can have rung: a menu or announcement on the same
    # channel answered first, and the row does not say when the person did.
    leg["system_first"] = bool(leg["person"] and app.lower() == "dial" and bill and leg["answer"]
                               and leg["start"] and leg["answer"] <= leg["start"])
    return leg


QUEUE_EXITS = {"ABANDON": 2, "EXITWITHTIMEOUT": 2, "EXITEMPTY": 2, "EXITWITHKEY": 3}


def asterisk_queue_log(f):
    """Asterisk queue_log (epoch|uniqueid|queue|agent|EVENT|data...) ->
    {uniqueid: {queue, agent, connect, wait, event}}. CONNECT data1 is the
    hold time and its timestamp the agent's answer; ABANDON and EXIT* carry
    the wait as their last field (EXITWITHKEY has the key first)."""
    calls = {}
    for line in f.read().splitlines():
        p = line.strip().split("|")
        if len(p) < 5 or p[1] in ("", "NONE"):
            continue
        ev, data = p[4].upper(), p[5:]
        c = calls.setdefault(p[1], {"queue": p[2], "agent": "", "connect": None, "wait": None, "event": ""})
        if ev == "CONNECT":
            c.update(event=ev, wait=num(data[0]) if data else None, connect=parse_time(p[0]),
                     agent=channel_ext(p[3]) or p[3], queue=p[2])
        elif ev in QUEUE_EXITS and not c["connect"]:
            i = QUEUE_EXITS[ev]
            c.update(event=ev, wait=num(data[i]) if len(data) > i else None, queue=p[2])
    return calls


def apply_queue_log(legs, calls, warn):
    """Give Asterisk legs the exact queue wait, agent answer time and queue
    outcome from queue_log; returns how many calls matched."""
    found = 0
    by_id = {}
    for leg in legs:
        by_id.setdefault(leg["id"], []).append(leg)
    for uid, c in calls.items():
        mine = by_id.get(uid)
        if not mine or not c["event"]:
            continue
        found += 1
        targets = [leg for leg in mine if leg["queue"]] or mine[:1]
        for leg in targets:
            leg["queue"], leg["queueWait"] = c["queue"], c["wait"]
            leg["raw"]["queueEvent"] = c["event"]
            if c["event"] == "CONNECT" and leg["answered"] and c["connect"]:
                answer = min(max(c["connect"], leg["start"]), leg["end"])
                leg.update(answer=answer, talk=(leg["end"] - answer).total_seconds(),
                           agent=leg["agent"] or c["agent"], person=True, queueLogMatched=True)
            elif c["event"] == "ABANDON":
                leg.update(state="abandoned", person=False)
            elif c["event"] != "CONNECT":
                leg.update(state="missed", person=False)
    if calls and not found:
        warn("--queue-log gave no queue calls that match these CDRs (needs the uniqueid column)")
    return found


FS_CANCEL = {"ORIGINATOR_CANCEL"}
FS_BUSY = {"USER_BUSY"}


def fs_agent(r, person, callee, dst):
    """The agent of a mod_callcenter call. cc_agent is an opaque agent name (the example is
    1000@default); the part before @ is shown. It is used only for an answered agent leg."""
    cc = (r.get("cc_agent") or "").strip()
    if cc and person:
        return cc.split("@", 1)[0].strip() or cc
    return callee if callee and callee != (r.get("caller_id_number") or "").strip() else (dst if person else "")


def freeswitch_leg(n, r, tz, fmt_time, warn):
    """FreeSWITCH mod_cdr_csv (default 'example' template, or --columns with
    the variable names of your template)."""
    def ep(name):
        return parse_time(r.get(name + "_epoch") or r.get(name + "_uepoch") or r.get(name + "_stamp"),
                          tz, fmt_time)
    bill = num(r.get("billsec")) or 0.0
    cause = (r.get("hangup_cause") or "").strip().upper()
    answer = ep("answer")
    t = times(n, ep("start"), answer, ep("end"), num(r.get("duration")), bill, warn)
    if t is None:
        return None
    answered = t[1] is not None or bill > 0
    uid, bleg = (r.get("uuid") or "").strip(), (r.get("bleg_uuid") or "").strip()
    app = (r.get("last_app") or "").strip()
    queue = (r.get("cc_queue") or "").strip()
    joined = parse_time(r.get("cc_queue_joined_epoch"))
    q_answer = parse_time(r.get("cc_queue_answered_epoch"))
    q_left = q_answer or parse_time(r.get("cc_queue_canceled_epoch")) or parse_time(
        r.get("cc_queue_terminated_epoch"))
    voicemail = app.lower() == "voicemail"
    parent = (r.get("cc_member_session_uuid") or "").strip()  # agent leg of a mod_callcenter call
    gave_up = cause in FS_CANCEL or (r.get("sip_hangup_disposition") or "").strip() == "recv_cancel"
    person = answered and not voicemail and (bool(q_answer) if queue else bool(bleg))
    mos = num(r.get("rtp_audio_in_mos"))
    callee = (r.get("callee_id_number") or "").strip()
    dst = (r.get("destination_number") or "").strip()
    cancel = (r.get("cc_cancel_reason") or "").strip().upper()  # why the queue let go of the call (mod_callcenter)
    leg = new_leg(
        n, id=uid, group=uid, links=[bleg] if bleg else [], parent=parent if parent != uid else "", start=t[0],
        answer=(t[1] or t[0]) if answered else None, end=t[2], talk=bill if answered else 0.0,
        src=(r.get("caller_id_number") or "").strip(), srcname=(r.get("caller_id_name") or "").strip(),
        dst=dst, context=(r.get("context") or "").strip(), app=app,
        disposition=cause + (" (caller hung up)" if gave_up and not answered and not parent else ""),
        answered=answered, person=person, voicemail=voicemail,
        agent=fs_agent(r, person, callee, dst),
        queue=queue, queueWait=(q_left - joined).total_seconds() if joined and q_left else None,
        qos={"mosScore": mos} if mos and 1.0 <= mos <= 5.0 else {}, raw=raw_fields(r))
    leg["cancelReason"] = cancel
    return leg


# CUCM device names. Phones use the model prefix and the MAC address (SEP + 12 hex digits for
# Cisco IP phones, the same shape for ATA, SPA, TCT, BOT and TAB clients); Jabber (CSF) names
# follow the user's login. Media resources (conference bridges, MTPs, transcoders, music on
# hold, annunciators) and CTI ports and route points are not phones and not trunks.
CUCM_PHONE = re.compile(r"(?i)^((SEP|ATA|SPA|TCT|BOT|TAB)[0-9A-F]{12}|AN[0-9A-F]{8,}|CSF[A-Za-z0-9._-]+)$")
# AN + hex is an analog port on a VG gateway (#59); it is a phone, not a trunk.
CUCM_MEDIA = re.compile(r"(?i)^((CFB|MTP|TRS|XCODE|MOH|ANN)[_-]\d+|CTI(RP|Port)[A-Za-z0-9_.-]*)$")
CUCM_VOICEMAIL = re.compile(r"(?i)^(CiscoUM|CiscoUnity|UnityConnection|CUC)")
CUCM_SPLIT = "393216"  # origCause_value / destCause_value when a transfer or conference splits the call


def cucm_device_kind(name):
    name = (name or "").strip()
    if not name:
        return ""
    if CUCM_VOICEMAIL.match(name):
        return "voicemail"
    if CUCM_MEDIA.match(name):
        return "media"
    return "phone" if CUCM_PHONE.match(name) else "trunk"


def cucm_direction(orig_kind, dest_kind):
    """From the device kinds on each side. "unknown" when a media resource is on a side
    (it is not a party); None when the rows do not say."""
    if "media" in (orig_kind, dest_kind):
        return "unknown"
    if orig_kind == "phone" and dest_kind == "phone":
        return "internal"
    if orig_kind == "phone" and dest_kind == "trunk":
        return "outbound"
    if orig_kind == "trunk" and dest_kind == "phone":
        return "inbound"
    return None


def cucm_call_key(r):
    """Calls are unique per cluster: two clusters can reuse a callManagerId and callId (#33).
    Without the cluster column (older exports) the key stays callManagerId-only."""
    cm = (r.get("globalCallID_callManagerId") or "").strip()
    cluster = (r.get("globalCallID_ClusterID") or "").strip()
    return f"{cluster}/{cm}" if cluster else cm


def cucm_leg(n, r, tz, fmt_time, warn):
    """Cisco Unified CM CDR flat file (header row, then a data-type row).
    Times are UTC epoch seconds; dateTimeConnect is 0 when nobody answered.
    Field names follow the CUCM 12.5(1) CDR administration guide."""
    rtype = (r.get("cdrRecordType") or "").strip()
    if rtype and rtype != "1":  # 0 = start record (not used), 2 = CMR (quality), read with --cmr
        warn(f"row {n}: cdrRecordType {rtype} is not a call detail record, skipped")
        return None
    duration = num(r.get("duration")) or 0.0
    connect = parse_time(r.get("dateTimeConnect"))
    orig = parse_time(r.get("dateTimeOrigination"))
    end = parse_time(r.get("dateTimeDisconnect"))
    end_calculated = False
    if end is None and (connect or orig) is not None:
        # duration counts from connect; a call that never connected ends at its start
        end = (connect or orig) + timedelta(seconds=duration)
        end_calculated = True
    t = times(n, orig, connect, end, None, None, warn)
    if t is None:
        return None
    key_cm, cid = cucm_call_key(r), (r.get("globalCallID_callId") or "").strip()
    causes = {(r.get("origCause_value") or "").strip(), (r.get("destCause_value") or "").strip()}
    answered = connect is not None
    split = CUCM_SPLIT in causes
    if split:
        disp = "moved by a transfer or conference"
    elif answered:
        disp = "answered"
    else:
        # Name the cause when CUCM gives one (unallocated number, no circuit, ...) instead of "no answer" for all.
        named = [c for c in ((r.get("destCause_value") or "").strip(), (r.get("origCause_value") or "").strip())
                 if c not in ("", "0", "16", "17") and c in Q850]
        disp = "user busy" if "17" in causes else (Q850[named[0]] if named else "no answer")
        if (r.get("origCause_value") or "").strip() == "16":
            disp += " (caller hung up)"
    orig_dn = (r.get("originalCalledPartyNumber") or "").strip()
    final = (r.get("finalCalledPartyNumber") or "").strip()
    last = (r.get("lastRedirectDn") or "").strip()
    forwarded = bool((orig_dn and final and orig_dn != final) or (last and last not in (orig_dn, final)))
    orig_kind = cucm_device_kind(r.get("origDeviceName"))
    dest_kind = cucm_device_kind(r.get("destDeviceName"))
    voicemail = answered and dest_kind == "voicemail"
    # The person who answered is the final called party, but only when that is a phone.
    # On an outbound call the final party is the outside number, which is not an agent.
    agent = final if answered and dest_kind == "phone" else ""
    queued = (r.get("wasCallQueued") or "").strip() == "1"
    return new_leg(
        n, id=(r.get("pkid") or "").strip() or f"{cid}.{n}", group=f"{key_cm}-{cid}" if cid else "",
        start=t[0], answer=t[1], end=t[2], talk=duration if answered else 0.0,
        src=(r.get("callingPartyNumber") or "").strip(),
        srcname=(r.get("callingPartyUnicodeLoginUserID") or "").strip(),
        agentName=(r.get("finalCalledPartyUnicodeLoginUserID") or "").strip() if agent else "",
        dst=(orig_dn or final), disposition=disp, answered=answered,
        person=answered and not voicemail, voicemail=voicemail, agent=agent,
        device=(r.get("destDeviceName") or "").strip(), caller_device=(r.get("origDeviceName") or "").strip(),
        # An unanswered hunt-pilot call has no huntPilotDN; the pattern usage 7 marks the pilot, which is then
        # the original called number (#59, Cisco CDR examples "Abandoned or Failed Calls").
        queue=(r.get("huntPilotDN") or "").strip() or (
            orig_dn if not answered and (r.get("calledPartyPatternUsage") or "").strip() == "7" else ""),
        queueWait=num(r.get("totalWaitTimeInQueue")) if queued else None,
        direction=cucm_direction(orig_kind, dest_kind), raw=raw_fields(r),
        codecs=cucm_codecs(r),
        end_calculated=end_calculated, redirected=forwarded, split=split,
        cucm_ids={(key_cm, (r.get(k) or "").strip()) for k in ("origLegCallIdentifier", "destLegIdentifier")})


def cucm_codecs(r):
    """{'caller': ..., 'callee': ...} from the media capability of each side, only the sides that have one."""
    out = {}
    for side, col in (("caller", "origMediaCap_payloadCapability"), ("callee", "destMediaCap_payloadCapability")):
        name = cucm_codec(r.get(col))
        if name:
            out[side] = name
    return out


def concealment(vq):
    """CMR concealment from varVQMetrics: CCR (cumulative ratio, 0 to 1), CS (concealed seconds),
    SCS (severely concealed seconds). Each key is optional and kept only when it is a sane number."""
    out = {}
    ccr = num(vq.get("CCR"))
    if ccr is not None and 0.0 <= ccr <= 1.0:
        out["concealmentRatio"] = round(ccr, 4)
    for key, name in (("CS", "concealedSeconds"), ("SCS", "severelyConcealedSeconds")):
        v = num(vq.get(key))
        if v is not None and v >= 0:
            out[name] = v
    return out


def cucm_quality(f):
    """CUCM CMR file -> {(callManagerId, callIdentifier): qos dict}. MOS comes
    from varVQMetrics (MLQKav, else MLQK); loss from packet counts."""
    out = {}
    for _, r in read_rows(f, "cucm"):
        vq = dict((k.strip(), v.strip()) for k, v in (p.split("=", 1) for p in (r.get("varVQMetrics") or "").split(";") if "=" in p))
        mos = num(vq.get("MLQKav")) or num(vq.get("MLQK"))
        lost, got = num(r.get("numberPacketsLost")) or 0, num(r.get("numberPacketsReceived")) or 0
        q = {**concealment(vq), "mosScore": mos if mos and 1.0 <= mos <= 5.0 else None, "jitterMs": num(r.get("jitter")),
             "latencyMs": num(r.get("latency")),
             "packetLossPercent": round(100.0 * lost / (lost + got), 2) if lost >= 0 and lost + got > 0 else None}
        key = (cucm_call_key(r), (r.get("callIdentifier") or "").strip())
        seg = {k: v for k, v in q.items() if v is not None}
        # SCCP phones write one CMR per hold or resume segment (#59). Keep the worst of them, not the last.
        out[key] = merge_cmr_segments(out[key], seg) if key in out else seg
    return out


def merge_cmr_segments(a, b):
    """Two CMR segments of one call leg. Worst MOS, loss, jitter and latency are kept; concealed seconds
    add up; the concealment ratio keeps the higher value. This combining rule is a design choice."""
    out = dict(a)
    if "mosScore" in b:
        out["mosScore"] = min(a["mosScore"], b["mosScore"]) if "mosScore" in a else b["mosScore"]
    for k in ("packetLossPercent", "jitterMs", "latencyMs", "concealmentRatio"):
        if k in b:
            out[k] = max(a[k], b[k]) if k in a else b[k]
    for k in ("concealedSeconds", "severelyConcealedSeconds"):
        if k in b:
            out[k] = a.get(k, 0.0) + b[k]
    return out


def map_state(value, states):
    v = (value or "").strip()
    if v in states:
        return states[v]
    key = re.sub(r"[\s-]+", "_", v.lower())
    return STATE_WORDS.get(key) or STATE_WORDS.get(key.replace("_", ""))


def generic_leg(n, r, cmap, states, tz, fmt_time, warn):
    """Any CSV with a header row, through a column map (see MAP_KEYS)."""
    def g(k):
        return (r.get(cmap[k]) or "").strip() if k in cmap else ""
    start, answer, end = (parse_time(g(k), tz, fmt_time) for k in ("start", "answer", "end"))
    timed = {k: seconds(g(k)) for k in ("duration", "talk", "queueWait", "wrapUp")}
    warned = set()  # one column can feed two fields (e.g. duration and talk)
    for k, v in timed.items():
        # A value that is there but cannot be read is left out with a warning, not silently.
        if g(k) and v is None and cmap[k] not in warned:
            warned.add(cmap[k])
            warn(f"row {n}: cannot read {cmap[k]} {g(k)!r}, left out")
    duration, talk = timed["duration"], timed["talk"]
    if end is None and answer is not None and talk is not None:
        end = answer + timedelta(seconds=talk)
    if start is None and end is not None:
        start = answer or end - timedelta(seconds=duration or 0)
    t = times(n, start or answer, answer, end, duration, None, warn)
    if t is None:
        return None
    start, answer, end = t
    state = None
    if "state" in cmap:
        state = map_state(g("state"), states)
        if state is None:
            warn(f"row {n}: unknown state {g('state')!r}, treated as missed")
            state = "missed"
    answered = state == "ended" if state else bool(answer or (talk or 0) > 0)
    answer_unknown = False
    talk_unknown = False
    if answered and answer is None:
        if talk is not None:
            answer = end - timedelta(seconds=talk)
        else:
            # No answer timestamp and no talk duration: don't invent them.
            answer = None
            answer_unknown = True
            talk_unknown = True
    if answered and talk is None and not talk_unknown:
        talk = (end - answer).total_seconds() if answer is not None else 0.0
    direction = g("direction").lower() or None
    if direction and direction not in DIRECTIONS:
        direction = {"in": "inbound", "incoming": "inbound", "out": "outbound",
                     "outgoing": "outbound"}.get(direction, "unknown")
    qos = {k: num(g(m)) for k, m in (("mosScore", "mos"), ("jitterMs", "jitter"),
                                      ("latencyMs", "latency"), ("packetLossPercent", "loss"))}
    leg = new_leg(
        n, id=g("callId"), group=g("group") or g("callId"), start=start, answer=answer if answered else None,
        end=end, talk=talk if (answered and not talk_unknown) else 0.0, src=g("caller"), srcname=g("callerName"), dst=g("callee"),
        disposition=g("state"), answered=answered, person=answered, agent=g("agent"), queue=g("queue"),
        state=state, direction=direction, queueWait=timed["queueWait"], wrapUp=timed["wrapUp"],
        qos=usable_quality(n, qos, warn))
    leg["answer_unknown"] = answer_unknown
    leg["talk_unknown"] = talk_unknown
    leg["mapped"] = True  # a row from a column map: its callee is a phone, not a queue name
    leg["agentNamed"] = bool(g("agent"))  # the export itself says who answered
    return leg


def _local_base(channel):
    # Local/201@from-queue-0000000c;1 -> Local/201@from-queue-0000000c
    m = re.match(r"^(Local/.+);([12])$", (channel or "").strip())
    return (m.group(1), m.group(2)) if m else (None, None)


def merge_asterisk_local_pairs(legs, warn):
    """Stock Asterisk Master.csv can log the two halves of a Local/ queue member
    channel as separate rows with different uniqueids. Join ;1/;2 pairs that
    clearly belong to the same queue leg so one call is not counted twice.
    When we cannot prove the match, warn and recommend a CDR table export."""
    candidates = []
    for leg in legs:
        for field in ("dstchannel_raw", "channel_raw"):
            base, side = _local_base(leg.get(field, ""))
            if base:
                candidates.append((base, side, leg))
                break
    by_base = {}
    for base, side, leg in candidates:
        by_base.setdefault(base, []).append((side, leg))
    group_sizes = Counter(leg.get("group") for leg in legs)
    used = set()
    for base, items in by_base.items():
        sides = {}
        for side, leg in items:
            sides.setdefault(side, []).append(leg)
        ones, twos = sides.get("1", []), sides.get("2", [])
        for one in ones:
            matched = False
            for two in twos:
                if id(two) in used or one is two:
                    continue
                same_target = (one.get("agent") and one.get("agent") == two.get("agent")) or \
                    (one.get("dst") and one.get("dst") == two.get("dst"))
                o_start, o_end = one.get("start"), one.get("end")
                t_start, t_end = two.get("start"), two.get("end")
                overlap = (o_start is not None and o_end is not None and t_start is not None and t_end is not None
                           and t_start <= o_end and o_start <= t_end)
                close = abs((o_start - t_start).total_seconds()) <= 10 if (o_start and t_start) else False
                if same_target and (overlap or close):
                    used.add(id(one))
                    used.add(id(two))
                    matched = True
                    # If already same group (e.g. linkedid grouped them), no action needed.
                    if one.get("group") != two.get("group"):
                        main, other = (one, two) if one.get("queue") or one.get("app") else (two, one)
                        group_sizes[other["group"]] -= 1
                        group_sizes[main["group"]] += 1
                        other["group"] = main["group"]
                        other["bleg"] = True
                        warn(f"joined Local/ queue halves for {base} (different uniqueids); "
                             f"for certainty export the Asterisk CDR table (asterisk-db) or include linkedid")
                    break
        # warn about halves left unpaired (can be double-counted)
        for side, leg in items:
            if id(leg) in used or leg.get("bleg"):
                continue
            has_local = str(leg.get("dstchannel_raw", "")).startswith("Local/") or str(leg.get("channel_raw", "")).startswith("Local/")
            if group_sizes[leg.get("group")] == 1 and has_local:
                warn("Local/ queue/channel row has no matching half joined; "
                     "call may be double-counted. Export the Asterisk CDR table (asterisk-db) or include linkedid.")


READERS = {"asterisk": asterisk_leg, "asterisk-db": asterisk_leg, "freeswitch": freeswitch_leg,
           "cucm": cucm_leg, **{f: freeswitch_leg for f in FS_STRUCTURED}, "teams-json": teams_leg,
           "zoom-phone-json": zoom_leg,
           "genesys-json": genesys_leg,
           "webex-json": webex_leg,
           "avaya-cdr": avaya_leg}
