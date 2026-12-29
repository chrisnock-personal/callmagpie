"""Turn call legs into one record per call, in the Open CDR layout."""
import hashlib
import io
import re
from datetime import timedelta, timezone
from typing import NamedTuple

from .readers import (DIRECTIONS, FORMATS, FS_STRUCTURED, MAP_KEYS, READERS, STATES, apply_queue_log, base_format,
                      asterisk_queue_log, cucm_quality, generic_leg, iso, merge_asterisk_local_pairs,
                      parse_time, read_header, read_rows)

ROLES = ("caller callee conference_participant transfer_source transfer_target transfer_consultation "
         "barge_agent monitor_supervisor ivr queue voicemail unknown").split()
INBOUND_CONTEXT = re.compile(r"(?i)(from-(trunk|pstn|did|external)|inbound|incoming|^public$)")


class Calls(NamedTuple):
    """The result of reading one export. steps: callId -> the rows behind that call."""
    records: list
    warnings: list
    steps: dict


RANK = {"ongoing": 3, "ended": 2, "abandoned": 1, "missed": 0}


# ---------- legs into call records ----------

def guess_direction(src, dst, context, internal):
    ctx = (context or "").lower()
    src_in, dst_in = bool(internal.fullmatch(src or "")), bool(internal.fullmatch(dst or ""))
    # FreePBX also uses from-did-direct for an extension dialled from a menu,
    # so a colleague who calls the menu gets there too.
    if INBOUND_CONTEXT.search(context or "") and not (src_in and ctx.startswith("from-did-direct")):
        return "inbound"
    if ctx.startswith(("from-internal", "from-inside")):
        if src_in and dst_in:
            return "internal"
        if dst_in and not src_in:
            return "inbound"
        return "outbound" if src or dst else "unknown"
    if src_in and dst_in:
        return "internal"
    if src_in:
        return "outbound"
    return "inbound" if src else "unknown"


def caller_leg(legs, internal):
    """The leg that names the caller: the first one, or a later one when the first
    has no number (Asterisk logs such a row when a Local/ channel starts the call).
    On an inbound call an extension in a later leg is a colleague, not the caller."""
    first = legs[0]
    if first["src"]:
        return first
    inbound = first["direction"] == "inbound" or INBOUND_CONTEXT.search(first["context"] or "")
    return next((leg for leg in legs if leg["src"] and not (inbound and internal.fullmatch(leg["src"]))), first)


# FreeSWITCH mod_callcenter cancel reasons that mean the queue ended the call, not the caller.
QUEUE_SELF_END = {"TIMEOUT", "NO_AGENT_TIMEOUT"}


def build_record(legs, opt):
    legs.sort(key=lambda leg: (leg["bleg"], leg["start"] is None, leg["start"], leg["row"]))
    first = legs[0]
    origin = caller_leg(legs, opt["internal"])
    legs.sort(key=lambda leg: (leg["start"] is None, leg["start"], leg["row"]))
    t0 = first["start"]
    t_end = max((leg["end"] for leg in legs if leg.get("end") is not None), default=t0)
    answered = sorted((leg for leg in legs if leg["answered"]), key=lambda leg: (leg["answer"] is None, leg["answer"] or leg["start"]))
    person = next((leg for leg in answered if leg["person"]), None)
    system = next((leg for leg in answered if not leg["person"]), None)
    queue_legs = [leg for leg in legs if leg["queue"]]
    system_first = bool(person and person.get("system_first") and not queue_legs)
    voicemail = any(leg["voicemail"] for leg in legs)
    explicit = [leg["state"] for leg in legs if leg["state"]] + (["ended"] if person else [])
    if explicit:
        state = max(explicit, key=RANK.get)
    elif person:
        state = "ended"
    elif queue_legs and opt["pbx"] and not any(leg.get("cancelReason") in QUEUE_SELF_END for leg in queue_legs):
        # CDR only: a queue call nobody answered. A queue that gave up on it (its own timeout) is not an abandon.
        state = "abandoned"
    elif system and not voicemail:
        state = "ended"
    else:
        state = "missed"
    by = "person" if person else ("system" if system else "none")
    connected = person or system
    if connected and connected.get("answer") is not None:
        call_start = min(connected["answer"], t_end)
        # With the PBX's billable seconds, talk time is those seconds (#31): start from the end of that leg.
        if connected.get("billable") and connected.get("end") is not None and not system_first:
            exact = connected["end"] - timedelta(seconds=connected["talk"])
            if connected["start"] is None or exact >= connected["start"]:
                call_start = min(exact, t_end)
    elif connected and connected.get("answer_unknown"):
        # Answered but answer time unknown (e.g. generic CSV without answer/talk):
        # keep the call's own start/length; don't collapse to end.
        call_start = first["start"]
    else:
        call_start = t_end
    internal = opt["internal"]
    direction = first["direction"] or guess_direction(
        origin["src"], first["did"] or first["dst"], first["context"], internal)
    # Asterisk logs "s", "i" or "t" (start, invalid, timeout) instead of a number when the
    # call ended inside a menu. With no channel dialled, it never left the phone system.
    if direction == "outbound" and first["dst"] in ("s", "i", "t") and first.get("dstchannel_raw") == "":
        direction = "internal"

    caller = {"participantId": "p1", "role": "caller", "extension": origin["src"] or "unknown",
              "userId": origin["src"] if direction in ("outbound", "internal") and origin["src"] else None}
    if origin["srcname"]:
        caller["displayName"] = origin["srcname"]
    if first["caller_device"]:
        caller["deviceId"] = first["caller_device"]
    target = person or system or first
    ext = (target["dst"] if direction == "outbound" else target["agent"] or target["dst"]) or "unknown"
    role = "callee"
    if not person:
        role = "voicemail" if voicemail else ("queue" if queue_legs else ("ivr" if system else "callee"))
        ext = (queue_legs[0]["queue"] if queue_legs and not voicemail else target["dst"]) or ext
    callee = {"participantId": "p2", "role": role, "extension": ext,
              "userId": ext if person and (target["agent"] or internal.fullmatch(ext)) and
              direction != "outbound" else None}
    if person and person.get("agentName"):
        callee["displayName"] = person["agentName"]
    if person and person["device"]:
        callee["deviceId"] = person["device"]
    if person and queue_legs:
        callee["group"] = queue_legs[0]["queue"]
    # CUCM names each side's codec from its media capability. Open CDR keeps it per participant, on
    # device.audioCodec. "no media" is not a codec, so that side gets no audioCodec.
    codecs = next((leg["codecs"] for leg in legs if leg.get("codecs")), {})
    for part, side in ((caller, "caller"), (callee, "callee")):
        if codecs.get(side) and codecs[side] != "no media":
            part["device"] = {"audioCodec": codecs[side]}

    events = []
    for leg in legs:
        dest = leg["device"] or leg["dst"] or "unknown"
        # A voicemail or menu answered, not a phone: say so instead of its extension.
        who = "voicemail" if leg["voicemail"] else (
            "menu" if not leg["person"] and not leg["queue"] and leg["answered"] else dest)
        events.append({"eventTime": iso(leg["start"]), "eventType": "ringing", "participantId": "p1",
                       "detail": f"to {dest}" + (f" via {leg['app']}" if leg["app"] else "") +
                       (f" (queue {leg['queue']})" if leg["queue"] else "")})
        if leg["answered"] and leg.get("answer") is not None and not (system_first and leg is person):
            events.append({"eventTime": iso(leg["answer"]), "eventType": "connected",
                           "detail": f"answered by {who}"})
        elif leg["answered"]:
            events.append({"eventTime": iso(leg["start"]), "eventType": "connected",
                           "detail": f"answered by {who} (answer time unknown)"})
        elif leg["disposition"] or not leg["state"]:
            events.append({"eventTime": iso(leg["end"]), "eventType": "missed",
                           "detail": f"{dest}: {leg['disposition'] or 'not answered'}"})
    events.append({"eventTime": iso(t_end), "eventType": "disconnected"})
    events.sort(key=lambda e: e["eventTime"])

    uid = first["group"]
    if uid.startswith("row-"):  # no call id in the source: a stable hash of the row
        uid = "row-" + hashlib.sha1(repr(sorted(
            (k, str(v)) for k, v in first.items() if k not in ("row", "group"))).encode()).hexdigest()[:16]
    rec = {
        "callId": (opt["source_id"] + ":" if opt["source_id"] else "") + uid,
        "parentCallId": None,
        "relatedCallIds": sorted({leg["id"] for leg in legs if leg["id"] and leg["id"] != uid}),
        "interactionStartTime": iso(t0), "callStartTime": iso(call_start), "callEndTime": iso(t_end),
        "durationSeconds": round((t_end - call_start).total_seconds(), 3),
        "callState": state, "callDirection": direction,
        "callType": "voicemail" if voicemail and not person else ("peer_to_peer" if person else "unknown"),
        "mediaType": "voice", "participants": [caller, callee], "events": events,
    }
    if opt["platform"]:
        rec["sourcePlatformType"] = opt["platform"]
    if opt["source_id"]:
        rec["sourcePlatformId"] = opt["source_id"]
    src = {}
    if direction == "inbound" and (first["did"] or first["dst"]):
        src["huntNumber"] = first["did"] or first["dst"]
    if queue_legs:
        src["queueInfo"] = queue_legs[0]["queue"]
    wait = next((leg["queueWait"] for leg in legs if leg["queueWait"] is not None), None)
    exact = wait is not None
    # Decide per call: queue-log match means this call has a real answer/wait.
    has_queue_log_match = any(leg.get("queueLogMatched") for leg in legs)
    # Estimate only where the record's answer time is the agent's: an Asterisk
    # queue row is answered by the queue itself, so its wait needs queue_log.
    queue_wait_unknown_agent = bool(queue_legs and person and opt["pbx"] and not exact and not has_queue_log_match)
    if not exact and queue_legs and opt["pbx"] and not (person and (opt["queue_answers"] or has_queue_log_match)):
        wait = ((person["answer"] if person else t_end) - queue_legs[0]["start"]).total_seconds()
    if wait is not None:
        src["timeInQueueSeconds"] = round(max(wait, 0.0), 3)
    rec["callSource"] = src or None
    # When the source cannot tell when a person answered, don't invent it.
    # Asterisk-specific: queue CDR row is answered by queue before agent.
    # Use format capability (queue_answers), not the user-chosen vendor prefix.
    is_asterisk = bool(opt.get("queue_answers"))
    answer_unknown = bool(first.get("answer_unknown")) or (queue_wait_unknown_agent and is_asterisk)
    talk_unknown = bool(first.get("talk_unknown"))
    if system_first:
        answer_unknown = talk_unknown = True
    wrap = next((leg["wrapUp"] for leg in legs if leg["wrapUp"] is not None), None)
    if wrap is not None:
        rec["wrapUpInfo"] = {"wrapUpDurationSeconds": wrap}
        rec["interactionEndTime"] = iso(t_end + timedelta(seconds=wrap))
    qos = next((leg["qos"] for leg in legs if leg["qos"]), None)
    if qos:
        rec["qos"] = qos
    p = opt["prefix"]
    vendor = {f"{p}.{k}": v for k, v in (target["raw"] or first["raw"]).items()}
    vendor.update({f"{p}.legs": len(legs), f"{p}.answeredBy": by})
    if wait is not None and not exact:
        vendor[f"{p}.queueWaitEstimated"] = True
    # The column map names the agent who answered. Without this mark a record cannot tell that
    # apart from a callee that only shows the number dialled.
    if person and person.get("agentNamed"):
        vendor[f"{p}.agentNamed"] = True
    # Open CDR has no field for "answer time unknown", so the mark goes here. callStartTime
    # stays the best known time, for ordering; reports must not read it as a person's answer.
    if answer_unknown:
        vendor[f"{p}.answerTimeUnknown"] = True
    if system_first:
        vendor[f"{p}.menuAnsweredFirst"] = True
    # CUCM: no end time in the row, so it was worked out from the start and duration.
    if any(leg.get("end_calculated") for leg in legs):
        vendor[f"{p}.endTimeCalculated"] = True
    # CUCM: the call was forwarded or redirected, so the number dialled is not the one that answered.
    if any(leg.get("redirected") for leg in legs):
        vendor[f"{p}.forwarded"] = True
    if talk_unknown:
        vendor[f"{p}.talkTimeUnknown"] = True
    rec["vendorSpecificFields"] = vendor
    return rec


def link_groups(legs):
    """Merge groups whose legs point at each other: a leg's links (FreeSWITCH
    bleg_uuid) are its B legs; a leg with a parent (cc_member_session_uuid) is one."""
    parent = {}

    def find(k):
        while parent.get(k, k) != k:
            k = parent[k]
        return k
    by_id = {leg["id"]: leg for leg in legs if leg["id"]}
    for leg in legs:
        for other in (by_id.get(i) for i in leg["links"]):
            if other is not None and other is not leg:
                other["bleg"] = True
                parent[find(other["group"])] = find(leg["group"])
        up = by_id.get(leg["parent"])
        if up is not None and up is not leg:
            leg["bleg"] = True
            parent[find(leg["group"])] = find(up["group"])
    for leg in legs:
        leg["group"] = find(leg["group"])


def check_clock(legs, warn):
    """An Asterisk uniqueid starts with the UTC epoch of the channel; if the
    start times disagree by whole hours, --tz is probably wrong."""
    diffs = sorted(leg["start"].timestamp() - float(leg["id"].split(".")[0]) for leg in legs
                   if re.fullmatch(r"\d{9,11}\.\d+", leg["id"]))
    if diffs:
        hours = diffs[len(diffs) // 2] / 3600
        if abs(hours) >= 0.5:
            warn(f"--tz looks wrong: start times are {hours:+.1f} h from the uniqueid clock (UTC); "
                 f"the PBX zone is probably {hours:+.1f} h from the --tz given")


def check_columns(cmap, header):
    """Stop when the map names a column that the file does not have: the field
    would be blank in every record, and the report would look fine."""
    missing = [f"{k} -> {col!r}" for k, col in cmap.items() if col not in header]
    if missing:
        raise ValueError(f"the map names columns that are not in this file: {', '.join(missing)}. "
                         f"Columns in the file: {', '.join(header) or '(none)'}")
    twice = sorted({c for c in cmap.values() if c and header.count(c) > 1})
    if twice:
        raise ValueError(f"the file has more than one column named {', '.join(twice)}: rename one in a copy")


def convert(f, fmt="asterisk", cmap=None, states=None, tz=timezone.utc, time_format=None,
            internal=r"\d{2,5}", source_id="", platform=None, prefix=None, columns=None, delimiter=None,
            voicemail=None, quality=None, queue_log=None, queue_numbers=()):
    """Read CDR rows from file object f; return Calls(records, warnings, steps).
    voicemail: regex for numbers/devices that are voicemail; quality: CUCM CMR
    file object; queue_log: Asterisk queue_log file object; queue_numbers: numbers in
    the callee column of a mapped CSV that are the queue itself, not a phone."""
    warnings = []
    warn = warnings.append
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}; known: {' '.join(FORMATS)}")
    pbx = fmt != "csv"
    if not pbx and not cmap:
        raise ValueError("a CSV file needs a column map (--map)")
    if cmap:
        unknown = sorted(set(cmap) - set(MAP_KEYS))
        if unknown:
            raise ValueError(f"unknown map keys {unknown}; known: {' '.join(MAP_KEYS)}")
    if not pbx:
        text = f.read()
        check_columns(cmap, read_header(text, delimiter))
        f = io.StringIO(text)
    vm = re.compile(voicemail) if voicemail else None
    qos = cucm_quality(quality) if quality else {}
    legs = []
    no_bleg_column = 0  # answered FreeSWITCH calls whose template does not log bleg_uuid
    internal_re = re.compile(internal)
    for n, row in read_rows(f, fmt, columns, delimiter):
        try:
            if pbx:
                if fmt.startswith("asterisk"):
                    leg = READERS[fmt](n, row, tz, time_format, warn, internal_re)
                else:
                    leg = READERS[fmt](n, row, tz, time_format, warn)
            else:
                leg = generic_leg(n, row, cmap, states or {}, tz, time_format, warn)
                if leg and leg["dst"] in queue_numbers:
                    leg["mapped"] = False  # the callee is the queue, so no phone is known to have rung
        except (ValueError, OverflowError) as e:
            raise ValueError(f"row {n}: {e}. Is --format {fmt} right for this file? "
                             "(or set --columns / --time-format)") from None
        if leg is None:
            continue
        leg["group"] = leg["group"] or f"row-{n}"
        if vm and leg["answered"] and any(vm.fullmatch(leg[k] or "") for k in ("agent", "dst", "device")):
            leg.update(voicemail=True, person=False)
        if (base_format(fmt) == "freeswitch" and "bleg_uuid" not in row and leg["answered"]
                and not (leg["person"] or leg["voicemail"] or leg["queue"])):
            no_bleg_column += 1
        found = [qos[k] for k in leg.pop("cucm_ids", ()) if k in qos]
        if found:
            leg["qos"] = min(found, key=lambda q: q.get("mosScore", 5.0))
        legs.append(leg)
    if no_bleg_column:
        warn(f"no bleg_uuid column: {no_bleg_column} answered call(s) counted as system only, but a person may "
             "have answered. Do not quote the answer rate; add bleg_uuid to the mod_cdr_csv template (and --columns)")
    if queue_log:
        if not fmt.startswith("asterisk"):
            raise ValueError("--queue-log works with the asterisk formats only")
        apply_queue_log(legs, asterisk_queue_log(queue_log), warn)
    if fmt.startswith("asterisk"):
        check_clock(legs, warn)
    link_groups(legs)
    if fmt == "asterisk":
        merge_asterisk_local_pairs(legs, warn)
    groups = {}
    for leg in legs:
        groups.setdefault(leg["group"], []).append(leg)
    names = {"asterisk": "Asterisk", "asterisk-db": "Asterisk", "freeswitch": "FreeSWITCH", "cucm": "Cisco UCM"}
    vendor = {"asterisk": "org.asterisk", "asterisk-db": "org.asterisk", "freeswitch": "org.freeswitch",
              "cucm": "com.cisco.ucm"}
    names.update({f: "FreeSWITCH" for f in FS_STRUCTURED})
    names["teams-json"] = "Microsoft Teams"
    vendor["teams-json"] = "com.microsoft.teams"
    names["zoom-phone-json"] = "Zoom Phone"
    vendor["zoom-phone-json"] = "us.zoom.phone"
    names["genesys-json"] = "Genesys Cloud CX"
    vendor["genesys-json"] = "com.genesys.cloud"
    names["webex-json"] = "Webex Calling"
    vendor["webex-json"] = "com.cisco.webex"
    names["avaya-cdr"] = "Avaya Aura Communication Manager"
    vendor["avaya-cdr"] = "com.avaya.cm"
    vendor.update({f: "org.freeswitch" for f in FS_STRUCTURED})
    opt = {"pbx": pbx, "internal": internal_re, "source_id": source_id,
           "queue_answers": fmt.startswith("asterisk"),
           "queue_answers_from_log": bool(queue_log),
           "platform": platform if platform is not None else names.get(fmt, ""),
           "prefix": prefix or vendor.get(fmt, "local.import")}
    records, steps = [], {}
    repeated = 0
    for g in groups.values():
        rec = build_record(g, opt)
        if rec["callId"] in steps:  # identical rows without an id: each call still needs its own
            repeated += 1
            n, base = 2, rec["callId"]
            while f"{base}-{n}" in steps:
                n += 1
            rec["callId"] = f"{base}-{n}"
        records.append(rec)
        steps[rec["callId"]] = g
    if repeated:
        warn(f"{repeated} row(s) without a call id are exact copies of another row; each is counted as a call")
    records.sort(key=lambda r: (r["interactionStartTime"], r["callId"]))
    no_caller = sum(1 for r in records if r["participants"][0]["extension"] == "unknown")
    if pbx and no_caller:
        warn(f"{no_caller} call(s) have no caller number in any row (withheld, or not exported); "
             "shown as 'unknown'")
    menu_first = sum(1 for r in records if any(k.endswith(".menuAnsweredFirst") for k in r["vendorSpecificFields"]))
    if menu_first:
        warn(f"{menu_first} answered call(s) were connected in the second they started: a menu (IVR) or announcement "
             "probably answered before the person. The export does not say when the person answered, so these calls "
             "are left out of time to answer and talk time")
    if qos and not any("qos" in r for r in records):
        warn("--cmr gave no quality rows that match these CDRs")
    return Calls(records, warnings, steps)


def open_cdr(records):
    """All calls in the shape of one page of the Open CDR API."""
    return {"data": records, "pagination": {"page": 1, "pageSize": len(records), "totalPages": 1,
                                            "totalRecords": len(records)}}


# ---------- checking records ----------

def validate(rec):
    """Problems with one record against the fields the report relies on."""
    out, cid = [], rec.get("callId", "?")
    for k in ("callId", "callStartTime", "callEndTime", "callState", "mediaType", "participants"):
        if k not in rec:
            out.append(f"{cid}: missing {k}")
    if rec.get("callState") not in STATES:
        out.append(f"{cid}: callState {rec.get('callState')!r} not in {STATES}")
    if "callDirection" in rec and rec["callDirection"] not in DIRECTIONS:
        out.append(f"{cid}: bad callDirection {rec['callDirection']!r}")
    times = {}
    for k in ("interactionStartTime", "callStartTime", "callEndTime", "interactionEndTime"):
        if rec.get(k) is not None:
            try:
                times[k] = parse_time(rec[k])
            except ValueError:
                out.append(f"{cid}: {k} is not an ISO 8601 time")
    order = [times.get(k) for k in ("interactionStartTime", "callStartTime", "callEndTime")]
    order = [t for t in order if t]
    if order != sorted(order):
        out.append(f"{cid}: times out of order (interactionStart <= callStart <= callEnd)")
    parts = rec.get("participants") or []
    if not parts:
        out.append(f"{cid}: participants is empty")
    for p in parts:
        for k in ("participantId", "role", "extension"):
            if not isinstance(p.get(k), str):
                out.append(f"{cid}: participant missing {k}")
        if p.get("role") not in ROLES:
            out.append(f"{cid}: participant role {p.get('role')!r} unknown")
    mos = (rec.get("qos") or {}).get("mosScore")
    if mos is not None and not 1.0 <= mos <= 5.0:
        out.append(f"{cid}: mosScore {mos} outside 1-5")
    return out
