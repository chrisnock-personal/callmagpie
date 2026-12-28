"""The report for many calls: answered, missed and abandoned calls, busy hours,
waiting and talk time, top callers, worst-sounding calls."""
import re
from collections import Counter, defaultdict
from datetime import timedelta

from .readers import parse_time

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def stats(values):
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    mid = len(v) // 2
    median = v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2
    p90 = v[max(0, -(-len(v) * 9 // 10) - 1)]  # nearest rank
    return {"count": len(v), "mean": round(sum(v) / len(v), 1), "median": round(median, 1),
            "p90": round(p90, 1), "max": round(v[-1], 1), "total": round(sum(v), 1)}


def outcome(rec):
    """answered | system | missed | abandoned | ongoing."""
    state = rec.get("callState")
    if state != "ended":
        return state if state in ("missed", "abandoned", "ongoing") else "missed"
    by = next((v for k, v in (rec.get("vendorSpecificFields") or {}).items()
               if k.endswith(".answeredBy")), "person")
    return "system" if by == "system" else "answered"


def party(rec, roles):
    return next((p for p in rec.get("participants") or [] if p.get("role") in roles), {})


def masker(enabled, internal):
    def mask(number):
        number = number or "unknown"
        if not enabled or internal.fullmatch(number) or len(number) <= 4:
            return number
        return "*" * (len(number) - 3) + number[-3:]
    return mask


def party_masker(enabled, internal, inside):
    """Like masker(), but a party inside the phone system keeps its name (agent-07)."""
    return (lambda v: mask_text(v or "unknown", enabled, internal)) if inside else masker(enabled, internal)


def mask_text(value, hide, internal):
    """Mask number-like tokens in free text (names/extensions kept)."""
    if not hide:
        return value
    text = str(value or "")
    def repl(m):
        token = m.group(0)
        if internal.fullmatch(token):
            return token
        digits = re.sub(r"\D", "", token)
        if len(digits) < 5:
            return token
        # keep last 3 digits visible, preserve punctuation shape
        seen = 0
        keep_from = len(digits) - 3
        out = []
        for ch in token:
            if ch.isdigit():
                out.append(ch if seen >= keep_from else "*")
                seen += 1
            else:
                out.append(ch)
        return "".join(out)
    return re.sub(r"\+?\d[\d\s().-]{3,}\d", repl, text)


WITHHELD = {"", "unknown", "anonymous", "private", "withheld", "restricted", "unavailable"}
RECENT_DAYS = 7


def number_key(number):
    """One number, however it is written: +44 7700 900123, 07700 900123 and 9-07700900123 are the same."""
    text = str(number or "").strip().lower()
    if text in WITHHELD:
        return None
    digits = re.sub(r"\D", "", text)
    if not digits or re.search(r"[a-z]", text):
        return text
    return digits[-9:]


def not_called_back(records, tz, hide):
    """Callers who went unanswered and then neither got through nor were phoned, newest first.

    Any outgoing call to the number counts as a call back, answered or not. "recent" covers only the
    unanswered calls of the last 7 days of the file."""
    timed = sorted(((parse_time(r.get("interactionStartTime") or r["callStartTime"]), r) for r in records),
                   key=lambda x: x[0])
    open_calls, numbers, withheld = defaultdict(list), {}, []
    for t, r in timed:
        direction = r.get("callDirection")
        if direction == "outbound":
            open_calls.pop(number_key(party(r, ("callee", "transfer_target")).get("extension")), None)
        elif direction == "inbound":
            number = party(r, ("caller",)).get("extension")
            key, res = number_key(number), outcome(r)
            if res == "answered":
                open_calls.pop(key, None)
            elif res in ("missed", "abandoned"):
                if key is None:
                    withheld.append(t)
                else:
                    open_calls[key].append(t)
                    numbers[key] = number
    if not timed:
        return {"callers": [], "recent": [], "withheld": 0, "recentWithheld": 0, "longerThanRecent": False}
    since = timed[-1][0] - timedelta(days=RECENT_DAYS)

    def rows(after):
        found = [(numbers[k], [t for t in times if after is None or t > after]) for k, times in open_calls.items()]
        return [{"caller": hide(n), "missed": len(ts), "first": ts[0].astimezone(tz).isoformat(timespec="minutes"),
                 "last": ts[-1].astimezone(tz).isoformat(timespec="minutes")}
                for n, ts in sorted((x for x in found if x[1]), key=lambda x: x[1][-1], reverse=True)]
    return {"callers": rows(None), "recent": rows(since), "withheld": len(withheld),
            "recentWithheld": sum(1 for t in withheld if t > since), "longerThanRecent": timed[0][0] <= since}


def analyse(records, tz, sla=20.0, mos_threshold=3.5, top=10, mask=False, internal=r"\d{2,5}"):
    internal = re.compile(internal)
    hide = masker(mask, internal)
    out = {"records": len(records), "timezone": str(tz), "notes": []}
    if not records:
        out["notes"].append("no call records")
        return out
    starts = []
    by_dir = defaultdict(Counter)
    hours, days = defaultdict(Counter), Counter()
    answer_times, talk, handle = [], [], []
    wait = {"answered": [], "abandoned": []}
    estimated_wait = no_wait = dialled_only = 0
    callers = defaultdict(Counter)
    agents = defaultdict(lambda: {"calls": 0, "talkSeconds": 0.0})
    quality, no_mos = [], 0
    for r in records:
        t0 = parse_time(r.get("interactionStartTime") or r["callStartTime"])
        t_conn = parse_time(r["callStartTime"]) if r.get("callStartTime") else t0
        t_end = parse_time(r["callEndTime"]) if r.get("callEndTime") else None
        if t_end is None:
            # ongoing/partial record: skip duration-based stats
            t_end = t_conn
        starts.append(t0)
        direction = r.get("callDirection") or "unknown"
        res = outcome(r)
        by_dir[direction][res] += 1
        by_dir[direction]["total"] += 1
        local = t0.astimezone(tz)
        if direction == "inbound":
            hours[local.hour]["calls"] += 1
            hours[local.hour][res] += 1
            days[DAYS[local.weekday()]] += 1
            caller = party(r, ("caller",)).get("extension")
            callers[caller]["calls"] += 1
            callers[caller][res] += 1
        if res == "answered":
            vendor = r.get("vendorSpecificFields") or {}
            answer_unknown = bool(r.get("answerTimeUnknown") or any(k.endswith(".answerTimeUnknown") for k in vendor))
            talk_unknown = bool(any(k.endswith(".talkTimeUnknown") for k in vendor))
            end_known = parse_time(r.get("callEndTime")) if r.get("callEndTime") else None
            if end_known is not None:
                secs = (end_known - t_conn).total_seconds()
                if not talk_unknown and secs >= 0:
                    talk.append(secs)
                wrap = (r.get("wrapUpInfo") or {}).get("wrapUpDurationSeconds")
                if wrap is not None and not talk_unknown:
                    handle.append(secs + wrap)
            else:
                secs = None
            if direction == "inbound" and not answer_unknown:
                answer_times.append((t_conn - t0).total_seconds())
            who = party(r, ("callee", "transfer_target")) if direction != "outbound" else party(r, ("caller",))
            key = who.get("userId") or who.get("extension")
            named = any(k.endswith(".agentNamed") for k in r.get("vendorSpecificFields") or {})
            if direction == "inbound" and not named and key == (r.get("callSource") or {}).get("huntNumber"):
                dialled_only += 1
            if key:
                agents[key]["calls"] += 1
                if secs is not None and not talk_unknown and secs >= 0:
                    agents[key]["talkSeconds"] += secs
        q = (r.get("callSource") or {}).get("timeInQueueSeconds")
        if q is None and res == "answered" and (r.get("callSource") or {}).get("queueInfo"):
            no_wait += 1
        if q is not None and res in wait:
            wait[res].append(q)
            if any(k.endswith(".queueWaitEstimated") for k in r.get("vendorSpecificFields") or {}):
                estimated_wait += 1
        mos = (r.get("qos") or {}).get("mosScore")
        if mos is None:
            no_mos += 1
        else:
            quality.append((mos, r))

    out["period"] = {"first": min(starts).astimezone(tz).isoformat(timespec="minutes"),
                     "last": max(starts).astimezone(tz).isoformat(timespec="minutes")}
    out["byDirection"] = {d: dict(c) for d, c in sorted(by_dir.items())}
    inbound = by_dir.get("inbound", Counter())
    if inbound["total"]:
        out["inbound"] = {
            "total": inbound["total"], "answered": inbound["answered"], "missed": inbound["missed"],
            "abandoned": inbound["abandoned"], "systemOnly": inbound["system"],
            "answerRatePercent": round(100.0 * inbound["answered"] / inbound["total"], 1)}
    if answer_times:
        s = stats(answer_times)
        s["withinSlaPercent"] = round(100.0 * sum(1 for x in answer_times if x <= sla) / len(answer_times), 1)
        s["slaSeconds"] = sla
        out["timeToAnswer"] = s
    if wait["answered"] or wait["abandoned"]:
        out["queueWait"] = {"answered": stats(wait["answered"]), "abandoned": stats(wait["abandoned"]),
                            "estimatedFromCdr": estimated_wait}
    out["talkTime"] = stats(talk)
    if handle:
        out["handleTime"] = stats(handle)
    out["busiestHours"] = [
        {"hour": f"{h:02d}:00", "calls": c["calls"], "notAnswered": c["missed"] + c["abandoned"]}
        for h, c in sorted(hours.items(), key=lambda kv: (-kv[1]["calls"], kv[0]))]
    out["busiestDays"] = [{"day": d, "calls": n} for d, n in days.most_common()]
    out["topCallers"] = [
        {"caller": hide(c), "calls": v["calls"], "answered": v["answered"],
         "notAnswered": v["missed"] + v["abandoned"]}
        for c, v in sorted(callers.items(), key=lambda kv: (-kv[1]["calls"], kv[0] or ""))[:top]]
    out["topAnswerers"] = [
        {"who": mask_text(k, mask, internal), "calls": v["calls"], "talkSeconds": round(v["talkSeconds"], 1)}
        for k, v in sorted(agents.items(), key=lambda kv: (-kv[1]["calls"], kv[0]))[:top]]
    quality.sort(key=lambda mr: (mr[0], mr[1]["callId"]))
    out["quality"] = {
        "withMos": len(quality), "withoutMos": no_mos, "threshold": mos_threshold,
        "belowThreshold": sum(1 for m, _ in quality if m < mos_threshold),
        "worst": [{"callId": r["callId"], "mos": m, "start": r.get("interactionStartTime"),
                   **{k: v for k, v in (r.get("qos") or {}).items() if k != "mosScore"}}
                  for m, r in quality[:top]]}
    totals = []
    for r in records:
        end = parse_time(r.get("interactionEndTime") or r["callEndTime"])
        start = parse_time(r.get("interactionStartTime") or r["callStartTime"])
        if end is not None and start is not None:
            totals.append((end - start).total_seconds())
    all_wait = wait["answered"] + wait["abandoned"]
    out["averageDurations"] = {k: round(sum(v) / len(v), 1) for k, v in (
        ("queueWaitSeconds", all_wait), ("talkSeconds", talk), ("totalCallSeconds", totals)) if v}
    if not quality:
        out["notes"].append("no MOS in these records: the source did not export call quality")
    if dialled_only:
        out["notes"].append(f"{dialled_only} answered calls name only the number dialled, not who answered "
                            "(the source did not record it), so 'who handled' shows that number")
    if no_wait:
        out["notes"].append(f"{no_wait} answered queue calls have no queue wait in the source "
                            "(for Asterisk, add the queue log with --queue-log)")
    unknown_answers = sum(1 for r in records if outcome(r) == "answered" and (
        r.get("answerTimeUnknown") or any(k.endswith('.answerTimeUnknown') for k in (r.get('vendorSpecificFields') or {}))))
    if unknown_answers:
        out["notes"].append(f"{unknown_answers} answered calls have no person-answer time in the source; "
                            "they were left out of time-to-answer and SLA; any talk time shown for them may include ringing")
    unknown_talk = sum(1 for r in records if outcome(r) == "answered" and any(
        k.endswith(".talkTimeUnknown") for k in (r.get("vendorSpecificFields") or {})))
    if unknown_talk:
        out["notes"].append(f"{unknown_talk} answered calls have no person talk time in the source (for example, a menu "
                            "answered first); they were left out of talk and handle time")
    if estimated_wait:
        out["notes"].append(f"queue wait for {estimated_wait} calls is estimated from CDR leg times, "
                            "not from a queue log")
    if by_dir.get("unknown"):
        out["notes"].append(f"{by_dir['unknown']['total']} calls have an unknown direction")
    return out


def _group_row(name, g, threshold):
    waits = stats(g["waits"])
    mos = g["mos"]
    return {"name": name, "calls": g["calls"], "answered": g["answered"], "missed": g["missed"],
            "abandoned": g["abandoned"], "notAnswered": g["missed"] + g["abandoned"],
            "medianWait": waits["median"] if waits else None, "p90Wait": waits["p90"] if waits else None,
            "averageMos": round(sum(mos) / len(mos), 2) if mos else None,
            "belowThreshold": sum(1 for m in mos if m < threshold), "withoutMos": g["noMos"]}


def _merged(groups_):
    out = {"calls": 0, "answered": 0, "missed": 0, "abandoned": 0, "waits": [], "mos": [], "noMos": 0}
    for g in groups_:
        for k in ("calls", "answered", "missed", "abandoned", "noMos"):
            out[k] += g[k]
        out["waits"] += g["waits"]
        out["mos"] += g["mos"]
    return out


def groups(records, key_of, name_of, mos_threshold=3.5, top=10):
    """Inbound calls split by one key (the number dialled, or the queue): calls, answered, not answered,
    median and 90th percentile queue wait, average MOS. Worst first (not answered, then calls); the rest
    is one "others" row. Calls with no key are left out; a value that is not in the export shows as "-"."""
    rows = defaultdict(lambda: {"calls": 0, "answered": 0, "missed": 0, "abandoned": 0,
                                "waits": [], "mos": [], "noMos": 0})
    for r in records:
        if r.get("callDirection") != "inbound":
            continue
        key = key_of(r)
        if key is None:
            continue
        g = rows[key]
        res = outcome(r)
        g["calls"] += 1
        if res in ("answered", "missed", "abandoned"):
            g[res] += 1
        q = (r.get("callSource") or {}).get("timeInQueueSeconds")
        if q is not None:
            g["waits"].append(q)
        mos = (r.get("qos") or {}).get("mosScore")
        if mos is None:
            g["noMos"] += 1
        else:
            g["mos"].append(mos)
    ordered = sorted(rows.items(), key=lambda kv: (-(kv[1]["missed"] + kv[1]["abandoned"]), -kv[1]["calls"], kv[0]))
    out = [_group_row(name_of(k), g, mos_threshold) for k, g in ordered[:top]]
    if len(ordered) > top:
        out.append(_group_row("others", _merged([g for _, g in ordered[top:]]), mos_threshold))
    return out


def trunk_of(rec):
    """The trunk name the export gave (vendor field ending in .trunk), or None."""
    return next((v for k, v in (rec.get("vendorSpecificFields") or {}).items() if k.endswith(".trunk") and v), None)


def by_number_and_queue(records, mask=False, internal=r"\d{2,5}", mos_threshold=3.5, top=10):
    """The inbound breakdown for --by-group and the web page: by number dialled, and by queue where the
    export names one. Numbers are masked like the other lists; queue names only when they are numbers."""
    internal = re.compile(internal)
    hide = masker(mask, internal)
    dialled = lambda r: (r.get("callSource") or {}).get("huntNumber") or "unknown"  # noqa: E731
    queued = lambda r: (r.get("callSource") or {}).get("queueInfo") or None  # noqa: E731
    out = {"destinations": groups(records, dialled, hide, mos_threshold, top)}
    queues = groups(records, queued, lambda q: mask_text(q, mask, internal), mos_threshold, top)
    if queues:
        out["queues"] = queues
    # Trunk names are not numbers, so --mask would not hide them: show them as "trunk 1", "trunk 2".
    names = sorted({t for t in (trunk_of(r) for r in records if r.get("callDirection") == "inbound") if t})
    alias = {t: f"trunk {i}" for i, t in enumerate(names, 1)}
    trunks = groups(records, trunk_of, (lambda t: alias[t]) if mask else (lambda t: t), mos_threshold, top)
    if trunks:
        out["trunks"] = trunks
    return out


def _group_line(row):
    mos = "-" if row["averageMos"] is None else f"{row['averageMos']:.2f}"
    poor = f", {row['belowThreshold']} below threshold" if row["averageMos"] is not None else ""
    return (f"  {row['name']}: {row['calls']} calls, {row['notAnswered']} not answered, "
            f"median wait {dur(row['medianWait'])}, sound {mos}{poor}")

def dur(seconds):
    if seconds is None:
        return "-"
    s = int(round(seconds))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}h{m:02d}m" if h else (f"{m}m{s:02d}s" if m else f"{s}s")


def line_stats(label, s):
    if not s:
        return f"{label}: no data"
    return (f"{label} ({s['count']} calls): median {dur(s['median'])}, mean {dur(s['mean'])}, "
            f"p90 {dur(s['p90'])}, max {dur(s['max'])}")


def render(rep):
    lines = []
    if "period" not in rep:
        return "No call records.\n"
    p = rep["period"]
    lines.append(f"{rep['records']} calls, {p['first']} to {p['last']} ({rep['timezone']})")
    for d, c in rep["byDirection"].items():
        parts = [f"{k} {c[k]}" for k in ("answered", "system", "missed", "abandoned", "ongoing") if c.get(k)]
        lines.append(f"  {d}: {c['total']} ({', '.join(parts)})")
    if "inbound" in rep:
        i = rep["inbound"]
        lines.append(f"Inbound answer rate: {i['answerRatePercent']}% "
                     f"({i['answered']} of {i['total']}; not answered {i['missed'] + i['abandoned']}: "
                     f"missed {i['missed']}, abandoned {i['abandoned']}; "
                     f"IVR/announcement only {i['systemOnly']})")
    if "timeToAnswer" in rep:
        t = rep["timeToAnswer"]
        lines.append(line_stats("Time to answer, inbound", t) +
                     f"; {t['withinSlaPercent']}% within {dur(t['slaSeconds'])}")
    if "queueWait" in rep:
        q = rep["queueWait"]
        tag = " (estimated)" if q["estimatedFromCdr"] else ""
        lines.append(line_stats(f"Queue wait{tag}, answered", q["answered"]))
        lines.append(line_stats(f"Queue wait{tag}, abandoned", q["abandoned"]))
    lines.append(line_stats("Talk time", rep["talkTime"]) +
                 (f"; total {dur(rep['talkTime']['total'])}" if rep["talkTime"] else ""))
    if "handleTime" in rep:
        lines.append(line_stats("Handle time (talk + wrap-up)", rep["handleTime"]))
    if rep["busiestHours"]:
        lines.append("Busiest hours, inbound: " + " | ".join(
            f"{h['hour']} {h['calls']} ({h['notAnswered']} not answered)" for h in rep["busiestHours"][:5]))
        worst = sorted((h for h in rep["busiestHours"] if h["notAnswered"]),
                       key=lambda h: (-h["notAnswered"] / h["calls"], -h["notAnswered"], h["hour"]))[:3]
        if worst:
            lines.append("Hours with most calls not answered, inbound: " + " | ".join(
                f"{h['hour']} {h['notAnswered']} of {h['calls']} ({round(100.0 * h['notAnswered'] / h['calls'])}%)"
                for h in worst))
        lines.append("Busiest days, inbound: " + " | ".join(f"{d['day']} {d['calls']}"
                                                            for d in rep["busiestDays"]))
    if rep["topCallers"]:
        lines.append("Top inbound callers:")
        lines += [f"  {c['caller']}: {c['calls']} calls, {c['notAnswered']} not answered"
                  for c in rep["topCallers"]]
    if rep["topAnswerers"]:
        lines.append("Who handled most answered calls:")
        lines += [f"  {a['who']}: {a['calls']} calls, {dur(a['talkSeconds'])} talk" for a in rep["topAnswerers"]]
    if "groups" in rep:
        for label, rows in (("By number dialled, inbound", rep["groups"].get("destinations")),
                            ("By queue, inbound", rep["groups"].get("queues")),
                            ("By trunk, inbound", rep["groups"].get("trunks"))):
            if rows:
                lines.append(label + ":")
                lines += [_group_line(row) for row in rows]
    q = rep["quality"]
    if q["withMos"]:
        lines.append(f"Call quality: {q['belowThreshold']} of {q['withMos']} calls with MOS below "
                     f"{q['threshold']}; worst:")
        for w in q["worst"]:
            extra = ", ".join(f"{k} {v}" for k, v in w.items() if k not in ("callId", "mos", "start"))
            lines.append(f"  MOS {w['mos']}  {w['callId']}  {w['start']}" + (f"  ({extra})" if extra else ""))
    for n in rep["notes"]:
        lines.append(f"Note: {n}")
    return "\n".join(lines) + "\n"
