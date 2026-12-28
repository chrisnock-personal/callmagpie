"""Opening hours, and the missed calls inside and outside them.

Hours are written as "Mon-Fri 08:00-18:00; Sat 09:00-12:00", in the time of the zone
the report uses. A day that is not named is closed. An end before the start runs past
midnight.
"""
import re
from collections import Counter

from .readers import parse_time
from .report import DAYS, outcome

EXAMPLE = "Mon-Fri 08:00-18:00; Sat 09:00-12:00"
PART = re.compile(r"(?P<first>[a-z]{3})(?:\s*[-–]\s*(?P<last>[a-z]{3}))?\s+"
                  r"(?P<h1>\d{1,2})[:.](?P<m1>\d\d)\s*[-–]\s*(?P<h2>\d{1,2})[:.](?P<m2>\d\d)", re.I)


def parse(text):
    """{weekday: [(from, to) in minutes]} as written, or None when nothing was given."""
    parts = [p.strip() for p in re.split(r"[;,\n]", text or "") if p.strip()]
    if not parts:
        return None
    week, names = {}, [d.lower() for d in DAYS]
    for part in parts:
        bad = ValueError(f"cannot read the opening hours “{part[:60]}”: write them like {EXAMPLE}")
        m = PART.fullmatch(part)
        if not m or m["first"].lower() not in names or (m["last"] or m["first"]).lower() not in names:
            raise bad
        h1, m1, h2, m2 = (int(m[k]) for k in ("h1", "m1", "h2", "m2"))
        start, end = h1 * 60 + m1, h2 * 60 + m2
        if m1 > 59 or m2 > 59 or start >= 24 * 60 or end > 24 * 60 or start == end:
            raise bad
        first, last = names.index(m["first"].lower()), names.index((m["last"] or m["first"]).lower())
        for n in range((last - first) % 7 + 1):
            week.setdefault((first + n) % 7, []).append((start, end))
    return {d: sorted(v) for d, v in week.items()}


def is_open(week, local):
    now, day = local.hour * 60 + local.minute, local.weekday()
    today = any(a <= now and (now < b or b < a) for a, b in week.get(day, ()))
    return today or any(b < a and now < b for a, b in week.get((day - 1) % 7, ()))


def words(week):
    """["Mon–Fri 08:00–18:00", "Sat–Sun closed"]: days in a row with the same hours go together."""
    def times(day):
        return " and ".join(f"{a // 60:02d}:{a % 60:02d}–{b // 60:02d}:{b % 60:02d}" for a, b in week.get(day, ())) or "closed"
    runs = []
    for day in range(7):
        if runs and runs[-1][2] == times(day):
            runs[-1][1] = day
        else:
            runs.append([day, day, times(day)])
    return [f"{DAYS[a]}{'' if a == b else '–' + DAYS[b]} {t}" for a, b, t in runs]


def split(records, tz, week):
    """Incoming calls that rang out or gave up, inside and outside the opening hours."""
    inside, outside = Counter(), Counter()
    for r in records:
        if r.get("callDirection") != "inbound" or outcome(r) not in ("missed", "abandoned"):
            continue
        local = parse_time(r.get("interactionStartTime") or r["callStartTime"]).astimezone(tz)
        (inside if is_open(week, local) else outside)[local.weekday()] += 1
    a, b = sum(inside.values()), sum(outside.values())
    # A day with no opening time of its own still has some when the night before runs past midnight.
    open_days = set(week) | {(d + 1) % 7 for d, v in week.items() if any(end < start and end for start, end in v)}
    return {"hours": words(week), "timezone": str(tz), "inHours": a, "outOfHours": b,
            "outOfHoursPercent": round(100.0 * b / (a + b)) if a + b else 0,
            "byDay": [{"day": DAYS[d], "inHours": inside[d] if d in open_days else None, "outOfHours": outside[d]}
                      for d in range(7) if inside[d] or outside[d]]}


def render(s):
    lines = [f"Opening hours: {', '.join(s['hours'])} ({s['timezone']})",
             f"Missed incoming calls: {s['inHours']} in hours, {s['outOfHours']} out of hours "
             f"({s['outOfHoursPercent']}% out of hours)"]
    lines += [f"  {d['day']}: {'-' if d['inHours'] is None else d['inHours']} in hours, {d['outOfHours']} out of hours"
              for d in s["byDay"]]
    return "\n".join(lines) + "\n"
