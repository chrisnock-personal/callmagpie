"""Guess which column of an unknown CSV holds which field, and say which guesses
to check. Nothing here decides: the person confirms every match."""
import re
from datetime import datetime

from .detect import is_time
from .readers import map_state, num, seconds

# Field, words for it on the page, headings that name it. Order is the order shown.
FIELDS = (
    ("start", "Call started", "start|started|start time|start date|call started|call start|call start time|date time|"
     "datetime|call date|call time|date|begin|begin time|setup time|time|timestamp"),
    ("answer", "Picked up", "answer|answered|answer time|answered at|answered time|picked up|pickup|pickup time|"
     "connect time|connected|connected at"),
    ("end", "Call ended", "end|ended|end time|call ended|call end|hangup|hangup time|disconnect time|finished|"
     "finish time|stop|stop time"),
    ("duration", "Length of the call (seconds)", "duration|call duration|total duration|length|call length|total time"),
    ("talk", "Talking time (seconds)", "talk|talk time|talking|talk duration|billsec|billable|conversation time"),
    ("caller", "Who called", "from|caller|caller id|caller number|calling|calling number|calling party|source|src|cli|"
     "ani|from number|originator"),
    ("callerName", "Caller's name", "caller name|from name|cnam|caller id name|contact name"),
    ("callee", "Number or phone rung", "to|callee|called|called number|called party|dialled|dialed|dialled number|"
     "dialed number|destination|destination number|dst|dnis|to number"),
    ("agent", "Staff member", "agent|agent name|staff|staff member|answered by|handled by|operator|employee|user"),
    ("state", "Outcome", "result|outcome|status|state|disposition|call result|call status|call outcome"),
    ("direction", "In or out", "direction|call direction|way|in out|inbound outbound"),
    ("queue", "Queue or team", "queue|queue name|team|department|hunt group|call queue"),
    ("callId", "Call ID", "call id|id|ref|reference|call ref|uuid|uniqueid|unique id|record id"),
    ("group", "Rows that belong to one call", "part of|linkedid|linked id|conversation id|interaction id|session id|"
     "parent call id|master call id|correlation id"),
    ("queueWait", "Wait in queue (seconds)", "queue|queue time|queue wait|wait|wait time|waited|waiting time|held|"
     "hold|hold time|time in queue"),
    ("wrapUp", "Notes time after call (seconds)", "wrap|wrap up|wrapup|wrap up time|wrap time|acw|after call work|notes"),
    ("mos", "Sound quality score (1 to 5)", "mos|mos score|score|quality|call quality|quality score"),
    ("jitter", "Delay variation (jitter, ms)", "jitter|jit"),
    ("latency", "Delay (latency, ms)", "latency|delay|round trip|rtt"),
    ("loss", "Lost audio (%)", "loss|lost|packet loss|packets lost|lost packets"),
)
LABELS = {key: label for key, label, _ in FIELDS}
TIMES = ("start", "answer", "end")
SECONDS = ("duration", "talk", "queueWait", "wrapUp")
NUMBERS = ("mos", "jitter", "latency", "loss")
UNITS = {"ms", "sec", "secs", "second", "seconds", "s", "percent", "pct"}
CHECK = {"held": "“Held” could also mean time on hold during the call.",
         "hold": "This could also mean time on hold during the call.",
         "hold time": "This could also mean time on hold during the call.",
         "score": "The values look like a sound score, but the heading does not say.",
         "quality": "The values look like a sound score, but the heading does not say.",
         "rtt": "Round trip time is about twice the delay one way.",
         "round trip": "Round trip time is about twice the delay one way."}
DATES = ("%d/%m/%Y", "%m/%d/%Y", "%d/%m/%y", "%m/%d/%y", "%d-%m-%Y", "%m-%d-%Y", "%d.%m.%Y", "%Y/%m/%d",
         "%d %b %Y", "%d %B %Y", "%b %d, %Y")
CLOCKS = ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p")
TIME_FORMATS = tuple(f"{d}{sep}{c}" for d in DATES for sep in (" ", ", ") for c in CLOCKS)


def words(heading):
    """'Queue secs' -> 'queue', 'StartTime' -> 'start time', 'Loss %' -> 'loss'."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", heading)
    tokens = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    return " ".join(t for t in tokens if t not in UNITS) or " ".join(tokens)


def has_unit(heading):
    return any(t in UNITS for t in re.sub(r"[^a-z0-9]+", " ", heading.lower()).split())


def reads(value, fmt):
    try:
        return datetime.strptime(value, fmt)
    except ValueError:
        return None


def time_formats(values):
    """The ways to read these times that fit every value, best first. "" is ISO or epoch."""
    values = values[:: max(1, len(values) // 2000)]
    if not values:
        return []
    if all(is_time(v) for v in values):
        return [""]
    found = []
    for fmt in TIME_FORMATS:
        if reads(values[0], fmt) and all(reads(v, fmt) for v in values):
            times = [reads(v, fmt) for v in values]
            found.append((max(times) - min(times), fmt))
    # 07/12 and 11/12 fit both day first and month first: the shorter period is more likely.
    return [fmt for _, fmt in sorted(found, key=lambda x: x[0])]


def column_values(rows, column):
    return [v for v in ((r.get(column) or "").strip() for r in rows) if v]


def fits(field, values):
    """Can these values be this field?"""
    some = values[:200]
    if field in TIMES:
        return bool(some) and bool(time_formats(some))
    if field in SECONDS:
        return bool(some) and all(seconds(v) is not None for v in some)
    if field in NUMBERS:
        found = [num(v) for v in some]
        return bool(found) and None not in found and (field != "mos" or all(1 <= n <= 5 for n in found))
    if field == "queue":
        return not some or not all(num(v) is not None for v in some) or len(set(some)) <= 20
    return True


def guess_map(header, rows):
    """({field: column}, {field: why to check it})."""
    cmap, check, used = {}, {}, set()
    names = [(h, words(h)) for h in header if h and header.count(h) == 1]
    for exact in (True, False):
        for field, _, headings in FIELDS:
            if field in cmap:
                continue
            for wanted in headings.split("|"):
                for column, name in names:
                    if column in used or (field == "queue" and has_unit(column)):
                        continue
                    if exact and name != wanted:
                        continue
                    # A looser match needs a whole word of the heading, and a word that says enough.
                    if not exact and (len(wanted) < 4 or wanted in ("time", "date", "call time")
                                      or f" {wanted} " not in f" {name} " or {"min", "mins", "minutes"} & set(name.split())):
                        continue
                    values = column_values(rows, column)
                    if not fits(field, values):
                        continue
                    cmap[field] = column
                    used.add(column)
                    why = CHECK.get(name)
                    if not exact:
                        why = f"The heading “{column}” is not one we know for this."
                    if field == "group":
                        why = "Rows with the same value will count as one call. Is that right?"
                    if why:
                        check[field] = why
                    break
                if field in cmap:
                    break
    return {f: cmap[f] for f in LABELS if f in cmap}, check


def guess_outcome(word):
    """(state, sure) for an outcome word."""
    known = map_state(word, {})
    if known:
        return known, True
    w = " " + words(word) + " "
    if re.search(r"abandon|gave up|hung up|hang up|caller left", w):
        return "abandoned", False
    if re.search(r" (no|not|un\w+|never|non)\b|miss|reject|busy|fail|voicemail|rang out|declin|cancel", w):
        return "missed", False
    if re.search(r"answer|talk| connect|complete|handled|success", w):
        return "ended", False
    return "missed", False
