"""The step-by-step view of one call: who called, what rang, who answered, how
long each part took, how it ended and how it sounded.

It uses the same times as the report. A time the export does not give is shown
as not known, and an estimate is labelled as one.
"""
import re

from .readers import Q850, iso, parse_time
from .report import dur, mask_text, outcome, party, party_masker

OUTCOMES = {"answered": "answered", "system": "answered by a menu or announcement only", "missed": "not answered",
            "abandoned": "abandoned in a queue", "ongoing": "still in progress when exported"}
DIRECTION = {"inbound": "Inbound", "outbound": "Outbound", "internal": "Internal"}
QUEUE_EVENTS = {"ABANDON": "the caller hung up while waiting in the queue",
                "EXITWITHTIMEOUT": "the caller waited until the queue's time limit",
                "EXITEMPTY": "the queue had no agents, so the caller was taken out of it",
                "EXITWITHKEY": "the caller pressed a key to leave the queue"}


def flag(rec, name):
    return any(k.endswith("." + name) for k in rec.get("vendorSpecificFields") or {})


def vendor(rec, name):
    return next((v for k, v in (rec.get("vendorSpecificFields") or {}).items() if k.endswith("." + name)), None)


# Named network or routing causes (Q.850 wording from readers.Q850): shown, not lumped in with "no answer".
FAILURE_CAUSES = {name for code, name in Q850.items() if code not in ("0", "16", "17", "18", "19", "21", "31")}


def result_words(leg):
    d = leg["disposition"].lower().replace("_", " ")
    if "caller hung up" in d or "originator cancel" in d:
        return "not answered, the caller hung up"
    if "busy" in d:
        return "busy"
    if d in ("failed", "congestion"):
        return "the call could not be completed"
    if d in FAILURE_CAUSES:
        return f"not answered: {d}"
    return "not answered"


def kind(leg):
    """What one row of the export stands for: phone, queue, menu, voicemail or nothing."""
    if leg["voicemail"]:
        return "voicemail"
    if leg["person"]:
        return "phone"
    if leg["app"].lower() == "hangup":
        return None
    if leg["queue"] and not leg["agent"] and not leg["device"]:
        # A column-mapped row that is not abandoned, with a callee, is a phone that rang
        # from the queue and was not answered.
        if leg.get("mapped") and leg["state"] == "missed" and leg["dst"] and leg["dst"] != leg["queue"]:
            return "phone"
        return "queue"
    if leg["answered"] and not leg["queue"]:
        return "menu"
    return "phone"


def ring_seconds(p):
    """How long a phone rang. A phone that rang from a queue and was not answered has no
    ringing time: its row also holds the queue wait, which is not ringing."""
    if p["result"] == "answered":
        return None if p["answer"] is None else (p["answer"] - p["start"]).total_seconds()
    if p.get("queued"):
        return None
    return (p["end"] - p["start"]).total_seconds()


def phones(legs, time_known):
    """One entry per phone tried. A queue can log two rows for the same phone."""
    out = {}
    # In a column-mapped call, another row that names who answered, or a queue, shows that
    # each row's callee is the phone that rang.
    per_phone = any(leg.get("agentNamed") for leg in legs)
    for leg in legs:
        if kind(leg) != "phone":
            continue
        number = leg["agent"] or leg["dst"] or "unknown"
        answer = leg["answer"] if leg["person"] and time_known else None
        new = {"number": number, "result": "answered" if leg["person"] else result_words(leg),
               "start": leg["start"], "end": leg["end"], "answer": answer,
               "queued": leg["queueWait"] is not None,
               "namedOnlyByNumberDialled": not leg["device"] and number == leg["dst"]
               and not (leg.get("mapped") and (per_phone or (leg["queue"] and not leg["person"])))}
        old = out.get(number)
        if old is None or (new["result"] == "answered" and old["result"] != "answered"):
            out[number] = new
            if old:
                new["start"] = min(old["start"], new["start"])
    return sorted(out.values(), key=lambda p: p["start"])


def how_it_ended(rec, legs, res, voicemail):
    event = QUEUE_EVENTS.get(vendor(rec, "queueEvent") or "")
    if res == "ongoing":
        return "The call was still in progress when the records were exported."
    if voicemail:
        return "Nobody answered, and the call went to voicemail."
    if res == "answered":
        return "The call was answered and then ended. This view does not show who hung up."
    if res == "system":
        return "Only a menu or announcement answered. The call did not reach a person."
    if res == "abandoned":
        return f"No person answered: {event}." if event else \
            "The caller reached a queue and no person answered."
    if event:
        return f"No person answered: {event}."
    words = [result_words(leg) for leg in legs if kind(leg) == "phone"]
    if "not answered, the caller hung up" in words:
        return "The caller hung up before anyone answered."
    if words and all(w == "busy" for w in words):
        return "The number called was busy."
    if words and all(w == "the call could not be completed" for w in words):
        return "The call could not be completed."
    return "Nobody answered. The export does not say whether the caller gave up or the ringing timed out."


def describe(rec, legs, tz, mask=False, internal=r"\d{2,5}", mos_threshold=3.5):
    """One call as plain data, ready for render_call() or JSON."""
    internal = re.compile(internal)
    direction = rec.get("callDirection")
    caller_inside, callee_inside = direction in ("outbound", "internal"), direction in ("inbound", "internal")
    hide_caller = party_masker(mask, internal, caller_inside)
    hide = party_masker(mask, internal, callee_inside)
    legs = sorted(legs, key=lambda leg: (leg["start"], leg["row"]))
    res = outcome(rec)
    voicemail = rec.get("callType") == "voicemail"
    t0 = parse_time(rec["interactionStartTime"])
    t_conn, t_end = parse_time(rec["callStartTime"]), parse_time(rec["callEndTime"])
    answer_known = not flag(rec, "answerTimeUnknown")
    talk_known = not flag(rec, "talkTimeUnknown")
    caller, callee = party(rec, ("caller",)), rec["participants"][-1]
    number = caller.get("extension") or "unknown"
    name = caller.get("displayName") or ""
    if name == number:
        name = ""
    if name and mask and not caller_inside:
        name = "(name hidden)"
    source = rec.get("callSource") or {}
    dialled = next((leg["did"] or leg["dst"] for leg in legs if leg["did"] or leg["dst"]), "")
    notes = []
    if flag(rec, "endTimeCalculated"):
        notes.append("the end time was worked out from the start and duration, not recorded")
    if flag(rec, "forwarded"):
        notes.append("the call was forwarded or redirected: the number dialled is not the one that answered")

    rang = phones(legs, answer_known)
    inbound = direction == "inbound"
    if inbound and any(p["namedOnlyByNumberDialled"] for p in rang):
        notes.append("the export names the number dialled, not the phone that rang")
    if not rang and res == "abandoned":
        notes.append("the export does not say which phones rang")

    # ---- each part of the call
    parts = []

    def part(label, seconds, note=""):
        parts.append({"part": label, "seconds": None if seconds is None else round(seconds, 3), "note": note})
    before, during = (t_conn - t0).total_seconds(), (t_end - t_conn).total_seconds()
    wait = source.get("timeInQueueSeconds")
    if res == "answered":
        part("Before a person answered", before if answer_known else None)
    elif voicemail:
        part("Before voicemail answered", before)
    elif res == "missed":
        part("Until the call ended, unanswered", (t_end - t0).total_seconds())
    if source.get("queueInfo"):
        if wait is not None:
            part("Waiting in the queue", wait, "estimated" if flag(rec, "queueWaitEstimated") else "")
        else:
            part("Waiting in the queue", None, "for Asterisk, add the queue log with --queue-log"
                 if rec.get("sourcePlatformType") == "Asterisk" else "")
    if res == "answered":
        part("Talking", during if talk_known else None,
             "may include waiting or ringing" if talk_known and not answer_known else "")
    elif res == "system":
        part("With the menu or announcement", during)
    elif voicemail:
        part("In voicemail", during)
    wrap = (rec.get("wrapUpInfo") or {}).get("wrapUpDurationSeconds")
    if wrap is not None:
        part("Wrap-up after the call", wrap)
    part("Whole call", (t_end - t0).total_seconds(), "without wrap-up" if wrap is not None else "")

    # ---- the timeline; rank settles the order of events in the same second
    steps = [(t0, 0, f"Call started: {hide_caller(number)} called {hide(dialled)}" if dialled else
              f"Call started by {hide_caller(number)}")]
    queued = next((leg for leg in legs if leg["queue"]), None)
    if queued:
        steps.append((queued["start"], 1, f"Reached queue {mask_text(queued['queue'], mask, internal)}"))
    for p in rang:
        steps.append((p["start"], 2, f"Calling {hide(p['number'])}"))
        if p["result"] != "answered":
            steps.append((p["end"], 3, f"{hide(p['number'])}: {p['result']}"))
        elif p["answer"] is not None:
            steps.append((p["answer"], 4, f"{hide(p['number'])} answered"))
        else:
            steps.append((None, 4, f"{hide(p['number'])} answered, time not known"))
    for leg in legs:
        if kind(leg) in ("menu", "voicemail") and leg["answered"]:
            steps.append((leg["answer"] or leg["start"], 4, "Voicemail answered" if leg["voicemail"]
                          else "A menu or announcement answered"))
    steps.append((t_end, 5, "Last seen in progress" if res == "ongoing" else "Call ended"))
    if wrap is not None:
        steps.append((parse_time(rec["interactionEndTime"]), 6, "Wrap-up finished"))
    timed = sorted((s for s in steps if s[0] is not None), key=lambda s: (s[0], s[1]))
    end_at = next(i for i, s in enumerate(timed) if s[1] == 5)
    timed[end_at:end_at] = [s for s in steps if s[0] is None]

    qos = rec.get("qos") or {}
    quality = None
    if qos:
        quality = dict(qos)
        if "mosScore" in qos:
            quality["belowThreshold"] = qos["mosScore"] < mos_threshold
            quality["threshold"] = mos_threshold
            if rec.get("sourcePlatformType") == "FreeSWITCH" and qos["mosScore"] == 4.5:
                notes.append("FreeSWITCH also writes MOS 4.5 when it measured nothing, so this may not mean good sound")
    if flag(rec, "menuAnsweredFirst"):
        notes.append("a menu or announcement probably answered before the person, and the export does not say "
                     "when the person did")
    elif res == "answered" and not answer_known:
        notes.append("the export does not say when the person answered")

    answered_by = None
    if res == "answered":
        answered_by = hide(callee.get("extension"))
        if inbound and not callee.get("deviceId") and callee.get("extension") == dialled and not flag(rec, "agentNamed"):
            answered_by += " (the number dialled; the export does not name the person or phone)"
    elif voicemail:
        answered_by = "nobody; voicemail took the call"
    elif res == "system":
        answered_by = "a menu or announcement, not a person"
    return {
        "callId": rec["callId"], "system": rec.get("sourcePlatformType"), "timezone": str(tz),
        "started": t0.astimezone(tz).isoformat(timespec="seconds"),
        "direction": direction, "outcome": res, "voicemail": voicemail,
        "caller": {"number": hide_caller(number), "name": name or None}, "dialled": hide(dialled) if dialled else None,
        "queue": mask_text(source["queueInfo"], mask, internal) if source.get("queueInfo") else None,
        "rang": [{"number": hide(p["number"]), "result": p["result"],
                  "seconds": ring_seconds(p)} for p in rang],
        "answeredBy": answered_by,
        "steps": [{"time": iso(t) if t else None,
                   "local": t.astimezone(tz).strftime("%H:%M:%S") if t else None,
                   "afterSeconds": (t - t0).total_seconds() if t else None, "what": what} for t, _, what in timed],
        "parts": parts, "ended": how_it_ended(rec, legs, res, voicemail), "quality": quality, "notes": notes}


def render_call(c):
    def row(label, value):
        return f"{label:<14}{value}"
    direction = DIRECTION.get(c["direction"], "Direction not known")
    outcome_words = "went to voicemail" if c["voicemail"] and c["outcome"] == "missed" else OUTCOMES[c["outcome"]]
    lines = [f"Call {c['callId']}" + (f" ({c['system']})" if c["system"] else ""),
             f"{direction}, {outcome_words}. Started {c['started'][:19].replace('T', ' ')} ({c['timezone']})", ""]
    who = c["caller"]["number"]
    if who == "unknown":
        who = "number withheld, or not in the export"
    lines.append(row("Who called", who + (f", {c['caller']['name']}" if c["caller"]["name"] else "")))
    lines.append(row("Dialled", c["dialled"] or "not in the export"))
    if c["queue"]:
        lines.append(row("Queue", c["queue"]))
    for i, p in enumerate(c["rang"]):
        time = "" if p["seconds"] is None else (f" after {dur(p['seconds'])}" if p["result"] == "answered"
                                                else f" ({dur(p['seconds'])})")
        lines.append(row("" if i else "What rang", f"{p['number']}: {p['result']}{time}"))
    if not c["rang"]:
        lines.append(row("What rang", "no phone, according to the export" if c["outcome"] == "system"
                         else "not in the export"))
    lines.append(row("Who answered", c["answeredBy"] or "nobody"))
    lines += ["", "Step by step"]
    for s in c["steps"]:
        lines.append(f"  {s['local']}  +{dur(s['afterSeconds']):<7}{s['what']}" if s["local"]
                     else f"  {'?':<8}  {'':<8}{s['what']}")
    lines += ["", "Time for each part"]
    for p in c["parts"]:
        value = "not known" if p["seconds"] is None else dur(p["seconds"])
        lines.append(f"  {p['part']:<34}{value}" + (f" ({p['note']})" if p["note"] else ""))
    lines += ["", row("How it ended", c["ended"])]
    q = c["quality"]
    if not q:
        lines.append(row("Sound", "not in the export"))
    else:
        bits = []
        if "mosScore" in q:
            verdict = f"below {q['threshold']:g}, poor" if q["belowThreshold"] else f"{q['threshold']:g} or better"
            bits.append(f"MOS {q['mosScore']:g} of 5 ({verdict})")
        bits += [f"{label} {q[k]:g}{unit}" for k, label, unit in (
            ("jitterMs", "jitter", " ms"), ("latencyMs", "delay", " ms"), ("packetLossPercent", "lost", "%")) if k in q]
        lines.append(row("Sound", ", ".join(bits)))
    lines += [f"Note: {n}" for n in c["notes"]]
    return "\n".join(lines) + "\n"
