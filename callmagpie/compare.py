"""Two periods side by side: what changed between one set of calls and another.

Only totals and averages are compared, so no number or name from either file is shown.
A figure a file cannot give is "not known", never 0.
"""
from datetime import datetime

from .report import analyse, dur

NOT_KNOWN = "not known"


def figures(records, tz, internal=r"\d{2,5}"):
    rep = analyse(records, tz, internal=internal)
    first, last = (datetime.fromisoformat(rep["period"][k]) for k in ("first", "last"))
    inbound = rep.get("inbound")
    mos = [(r.get("qos") or {}).get("mosScore") for r in records]
    mos = [m for m in mos if m is not None]
    return {"first": first.date().isoformat(), "last": last.date().isoformat(), "days": (last.date() - first.date()).days + 1,
            "calls": len(records),
            "incoming": inbound["total"] if inbound else None,
            "missed": inbound["missed"] + inbound["abandoned"] if inbound else None,
            "answerRatePercent": inbound["answerRatePercent"] if inbound else None,
            "timeToAnswerSeconds": rep.get("timeToAnswer", {}).get("mean"),
            "waitSeconds": rep["averageDurations"].get("queueWaitSeconds"),
            "mos": round(sum(mos) / len(mos), 2) if mos else None, "callsWithMos": len(mos)}


# key, words, kind. "count" also gets a per-day row when the periods differ in length.
ROWS = (("calls", "All calls", "count"), ("incoming", "Incoming calls", "count"), ("missed", "Missed calls", "count"),
        ("answerRatePercent", "Answer rate", "percent"), ("timeToAnswerSeconds", "Average time to answer", "seconds"),
        ("waitSeconds", "Average wait in queue", "seconds"), ("mos", "Average sound score (MOS)", "score"))


def shown(value, kind):
    if value is None:
        return NOT_KNOWN
    if kind == "seconds":
        return dur(value)
    if kind == "percent":
        return f"{value:.1f}%"
    if kind == "score":
        return f"{value:.1f}"
    return f"{value:,.1f}" if kind == "daily" else f"{value:,}"


def change(a, b, kind):
    """In words, from the values as they are shown, so that two equal cells never differ."""
    if a is None or b is None:
        return NOT_KNOWN
    if shown(a, kind) == shown(b, kind):
        return "no change"
    sign = "+" if b > a else "−"
    if kind == "percent":
        return f"{sign}{abs(b - a):.1f} points"
    if kind == "score":
        return f"{'up' if b > a else 'down'} {abs(round(b, 1) - round(a, 1)):.1f}"
    if not a:
        return f"{sign}{shown(abs(b - a), kind)}"
    return f"{sign}{abs(100 * (b - a) / a):.0f}%"


def compare(a, b):
    """a and b are figures() of the two periods."""
    rows = []
    for key, label, kind in ROWS:
        rows.append({"key": key, "label": label, "a": shown(a[key], kind), "b": shown(b[key], kind),
                     "change": change(a[key], b[key], kind)})
        if kind == "count" and a["days"] != b["days"]:
            x, y = (None if p[key] is None else p[key] / p["days"] for p in (a, b))
            rows.append({"key": key + "PerDay", "label": f"{label} per day", "a": shown(x, "daily"),
                         "b": shown(y, "daily"), "change": change(x, y, "daily")})
    notes = []
    if a["days"] != b["days"]:
        notes.append(f"The periods differ in length ({a['days']} and {b['days']} days, first call to last): "
                     "compare the per-day figures.")
    for name, p in (("A", a), ("B", b)):
        if p["callsWithMos"] and p["callsWithMos"] < p["calls"]:
            notes.append(f"Period {name}: the sound score was measured on {p['callsWithMos']:,} of {p['calls']:,} calls.")
    return {"a": a, "b": b, "rows": rows, "notes": notes}


def render(result):
    a, b = result["a"], result["b"]
    lines = [f"A: {a['first']} to {a['last']} ({a['calls']} calls)", f"B: {b['first']} to {b['last']} ({b['calls']} calls)",
             "What changed, A to B:"]
    lines += [f"  {r['label']}: {r['a']} -> {r['b']} ({r['change']})" for r in result["rows"]]
    lines += [f"Note: {n}" for n in result["notes"]]
    return "\n".join(lines) + "\n"
