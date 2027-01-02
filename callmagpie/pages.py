"""The words and layout of the web page, and of the report to download.

Everything goes through h(), which escapes each value put into a template, so
text from a file is always shown and never becomes part of the page's code.
"""
import html
import re
from datetime import datetime
from importlib.resources import files

from . import hours
from .match import LABELS
from .readers import parse_time
from .report import analyse, by_number_and_queue, mask_text, masker, not_called_back, outcome, party, party_masker

OUTCOME = {"answered": ("good", "Answered"), "system": ("muted", "Menu only"), "missed": ("warn", "Rang out"),
           "abandoned": ("bad", "Gave up waiting"), "ongoing": ("muted", "Still in progress")}
STATE_CHOICES = (("ended", "Answered"), ("missed", "Rang out"), ("abandoned", "Gave up waiting"),
                 ("ongoing", "Still in progress"))
EXTENSIONS = {"2-5": "2 to 5 digits", "2-3": "2 or 3 digits", "2-4": "2 to 4 digits", "3-6": "3 to 6 digits",
              "2-7": "2 to 7 digits"}
WAY = {"inbound": "Incoming", "outbound": "Outgoing", "internal": "Internal"}
STEPS = ("Add records", "Match columns", "Check", "Result")
KEPT = ("Nothing is kept. Your records stay in memory on this computer, are never sent anywhere, and are gone when "
        "you close or start again.")


class Safe(str):
    """Markup made by h(). Any other string is text."""


def h(template, **values):
    def show(v):
        if isinstance(v, (list, tuple)):
            return "".join(show(x) for x in v)
        return v if isinstance(v, Safe) else html.escape("" if v is None else str(v))
    return Safe(template.format(**{k: show(v) for k, v in values.items()}))


LOGO = Safe('<svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="16" fill="#111418"/>'
            '<path d="M7 20c2-8 8-12 13-10 2 .8 3 2 3.500 3.500L28 15l-5 1.500C22 22 17 24 12 22l-6 5z" fill="#fff"/>'
            '<path d="M9 20c3-5 7-7 11-6-1 5-6 8-11 6z" fill="#1fb6a6"/><circle cx="21" cy="13" r="1.400" fill="#111418"/></svg>')

# The analysis speaks to people at a command line. On the page, the same thing in page words.
PLAIN = [(re.compile(a), b) for a, b in (
    (r"^--tz looks wrong: start times are (\S+) h from .*", r"the time zone looks wrong: the times in the file are \1 "
     r"hours from the phone system's own clock. Go back and choose the zone the phone system uses"),
    (r"^no --tz given: .*", ""),
    (r"^--cmr gave no quality rows that match these CDRs", "the call quality file has no calls that match this file"),
    (r"^--queue-log gave no queue calls that match these CDRs.*", "the queue log has no calls that match this file"),
    (r"^--columns names.*", "the field order you gave"),
    (r"^--columns does not show.*", "the field order does not show which phone system wrote the file: it needs "
     "disposition (Asterisk) or hangup_cause (FreeSWITCH)"),
    (r" \(for Asterisk, add the queue log with --queue-log\)", " (for Asterisk, add the queue log)"),
    (r"^for Asterisk, add the queue log with --queue-log", "add the queue log to see it"),
    (r"add bleg_uuid to the mod_cdr_csv template \(and --columns\)", "add bleg_uuid to the FreeSWITCH log template"),
    (r": give the CDR file, and add this one with --cmr", ". Choose the call records (CDR) file first, and add this one "
     "on the next screen"),
    (r"\. Use --format asterisk to read it anyway", ". Turn on unique ids in Asterisk (loguniqueid) and export again"),
    (r"\. Give its field order with --columns", ". Give its field order below"),
    (r"\. Is --format \S+ right for this file\? \(or set --columns / --time-format\)", ". Is this the right column, "
     "and is the date written as you chose?"),
    (r"time data ('.*?') does not match format '.*?'", r"\1 is not a date written like the others"),
    (r"^no MOS in these records.*", ""),
    (r"^(\d+) answered calls have no person-answer time in the source; they were left out of time-to-answer and SLA; any",
     r"the file does not say when a person answered \1 of the calls: they are left out of the time to answer, and any"),
    (r"^(\d+) answered calls have no person talk time in the source \((.*?)\); .*",
     r"the file does not say how long \1 of the answered calls were with a person (\2): they are left out of the talk time"),
    (r"^(\d+) answered queue calls have no queue wait in the source", r"the file does not say how long \1 of the answered "
     "calls waited in the queue"),
    (r"^queue wait for (\d+) calls is estimated from CDR leg times, not from a queue log",
     r"the queue wait of \1 of the calls is an estimate, worked out from call times"),
    (r"^(\d+) answered calls name only the number dialled, not who answered \(.*?\), so .*",
     r"the file names only the number dialled, not who answered, for \1 of the calls"),
    (r"^(\d+) calls have an unknown direction", r"the file does not say if \1 of the calls came in or went out: they are "
     "not in the figures for incoming calls"),
    (r"^FreeSWITCH also writes MOS 4.5 when it measured nothing", "FreeSWITCH also writes a score of 4.5 when it measured nothing"),
    (r"\bthe source did not\b", "the file did not"), (r"\bthe export\b", "the file"),
    (r"^the map names columns", "the column map names columns"),
)]


def plain(text):
    for pattern, words in PLAIN:
        text = pattern.sub(words, text)
    return text


def sentence(text):
    text = plain(text)
    return text[:1].upper() + text[1:] + ("" if text[-1:] in ".?!" else ".") if text else ""


def dur(s):
    if s is None:
        return "Not known"
    s = int(round(s))
    m, s = divmod(s, 60)
    hours, m = divmod(m, 60)
    # No-break spaces, so that a time never splits over two lines.
    return (f"{hours} h {m:02d} min" if hours else f"{m} min {s:02d} s" if m else f"{s} s").replace(" ", "\u00a0")


def cell_dur(s):
    return h('<span class="nw">{d}</span>', d=dur(s))


def day(t, month="%B %Y"):
    return f"{t:%a} {t.day} {t.strftime(month)}".strip()


def pill(kind):
    colour, words = OUTCOME[kind]
    return h('<span class="pill {c}">{w}</span>', c=colour, w=words)


def sound(mos):
    if mos is None:
        return h('<span class="muted">Not measured</span>')
    colour, words = sound_words(mos)
    return h('<span class="{c}"><span class="dot"></span>{w}</span> <span class="muted">{n}</span>', c=colour, w=words, n=f"{mos:.1f}")


def sound_words(mos):
    return ("bad", "Poor") if mos < 3.5 else ("warn", "Fair") if mos < 3.9 else ("good", "Good")


def options(choices, chosen):
    return [h('<option value="{v}"{s}>{w}</option>', v=v, w=w, s=Safe(" selected") if v == chosen else "") for v, w in choices]


def notes_box(warnings, title="Good to know"):
    items = [h("<li>{w}</li>", w=sentence(w)) for w in dict.fromkeys(warnings) if plain(w)]
    if not items:
        return ""
    more = h('<details><summary>{n} more</summary><ul>{i}</ul></details>', n=len(items) - 5, i=items[5:105]) if len(items) > 5 else ""
    return h('<div class="note warn"><b>{t}</b><ul>{i}</ul>{m}</div>', t=title, i=items[:5], m=more)


# ---------- one line for each call ----------

def call_row(r, tz, mask=False, internal=r"\d{2,5}"):
    """What the lists show of one call, as plain strings."""
    internal = re.compile(internal)
    direction, res = r.get("callDirection"), outcome(r)
    caller, callee = party(r, ("caller",)), party(r, ("callee", "transfer_target"))
    out = direction == "outbound"
    other, inside = (callee, caller) if out else (caller, callee)
    number = other.get("extension") or "unknown"
    name = "" if out else caller.get("displayName") or ""
    if name == number or (mask and direction != "internal"):
        name = ""
    hide = party_masker(mask, internal, direction == "internal")
    vendor, source = r.get("vendorSpecificFields") or {}, r.get("callSource") or {}
    unknown = any(k.endswith(".talkTimeUnknown") for k in vendor)
    by = ""
    if res == "answered":
        by = inside.get("userId") or inside.get("extension") or ""
        named = any(k.endswith(".agentNamed") for k in vendor)
        by = "Not known" if direction == "inbound" and not named and by == source.get("huntNumber") else \
            mask_text(by, mask, internal)
    t = parse_time(r["interactionStartTime"]).astimezone(tz)
    talk = None if unknown else (parse_time(r["callEndTime"]) - parse_time(r["callStartTime"])).total_seconds()
    mos = (r.get("qos") or {}).get("mosScore")
    wait = source.get("timeInQueueSeconds")
    return {"id": r["callId"], "when": f"{day(t, '%b')}, {t:%H:%M:%S}", "way": WAY.get(direction, "Not known"),
            "number": "Number not known" if number == "unknown" else hide(number), "name": name, "outcome": res,
            "voicemail": r.get("callType") == "voicemail", "by": by or "-",
            "waited": "-" if wait is None else dur(wait), "talked": dur(talk) if res == "answered" else "-", "mos": mos}


def who(c):
    return h('{n} <span class="muted">{m}</span>', n=c["number"], m=c["name"]) if c["name"] else h("{n}", n=c["number"])


def result_pill(c):
    return h('<span class="pill warn">Voicemail</span>') if c["voicemail"] else pill(c["outcome"])


# ---------- the screens ----------

def match_screen(header, cmap, check, examples, unused, dates, words, message=""):
    """dates: [(format, example read that way)]; words: [(word, state, sure)]."""
    rows = []
    for field, label in LABELS.items():
        column = cmap.get(field, "")
        if field not in cmap and field not in ("start", "caller", "callee", "state", "answer", "end"):
            continue
        rows.append(match_row(field, label, header, column, check.get(field), examples.get(column, [])))
        if field == "start" and len(dates) > 1:
            rows.append(h('<tr class="unsure"><td><b>How dates are written</b><div class="warn small">⚠ Please check. '
                          'The dates can be read in more than one way.</div></td><td data-l="Read as">'
                          '<select name="timeFormat" aria-label="How dates are written">{o}</select></td>'
                          '<td data-l="Examples" class="muted">{x}</td></tr>',
                          o=options(dates, dates[0][0]), x=" · ".join(examples.get(column, []))))
    others = [(f, label) for f, label in LABELS.items()
              if f not in cmap and f not in ("start", "caller", "callee", "state", "answer", "end")]
    more = h('<details class="gap"><summary>Add another field</summary><table class="stack"><tbody>{r}</tbody></table></details>',
             r=[match_row(f, label, header, "", None, []) for f, label in others]) if others else ""
    count = len(check) + (len(dates) > 1) + sum(not sure for *_, sure in words)
    eye = h(' <b class="warn">{n} need{s} your eye.</b>', n=count, s="s" if count == 1 else "") if count else ""
    outcomes = h('<div class="card"><h2>What the outcome words mean</h2><table class="stack"><thead><tr><th scope="col">In your file</th>'
                 '<th scope="col">Counts as</th></tr></thead><tbody>{r}</tbody></table></div>', r=[
                     h('<tr class="{u}"><td>“{w}”{c}</td><td data-l="Counts as"><select data-state="{w}" aria-label="What {w} counts as">{o}'
                       '</select></td></tr>', u="" if sure else "unsure", w=word, o=options(STATE_CHOICES, state),
                       c="" if sure else Safe('<div class="warn small">⚠ Please check.</div>'))
                     for word, state, sure in words]) if words else ""
    return h("""<h1 tabindex="-1">Match your columns</h1><p>We don't know this file format yet. We filled in our best guesses.{eye}</p>{msg}
<div class="card"><table class="stack"><thead><tr><th scope="col">We need</th><th scope="col">Your column</th><th scope="col">Examples from your file</th></tr></thead><tbody>{rows}</tbody></table>{more}
<p class="muted small gap">{unused}Only “Call started” is required.</p></div>{outcomes}
<div class="row gap"><button class="btn" data-go="confirm">Show me the first calls</button><button class="btn ghost" data-go="restart">Back</button></div>""",
             eye=eye, msg=error_box(message) if message else "", rows=rows, more=more, outcomes=outcomes,
             unused=f"Not used: {', '.join(unused)}. " if unused else "")


def match_row(field, label, header, column, why, values):
    warn = h('<div class="warn small">⚠ Please check. {w}</div>', w=why) if why else ""
    return h('<tr class="{u}"><td><b>{l}</b>{w}</td><td data-l="Your column"><select data-field="{f}" aria-label="Column for: {l}">{o}</select></td>'
             '<td data-l="Examples" class="muted">{x}</td></tr>', u="unsure" if why else "", l=label, w=warn, f=field,
             o=options([("", "(none)")] + [(c, c) for c in dict.fromkeys(header) if c and header.count(c) == 1], column),
             x=" · ".join(values) or "-")


def error_box(text, title=None):
    return h('<div class="note bad" role="alert">{t}<div class="lines">{x}</div></div>', x=text,
             t=h("<b>{t}</b>", t=title) if title else "")


def columns_box():
    return h("""<div class="card"><h2>Field order</h2><p class="small muted">Only for an Asterisk or FreeSWITCH file with no heading row: the names of its fields, in order, with commas between them. They are in the log template of the phone system.</p>
<p class="gap"><input type="text" name="columns" aria-label="Field order" placeholder="caller_id_name,caller_id_number,destination_number,…"></p>
<p class="gap"><button class="btn ghost" data-go="start">Read with this field order</button></p></div>""")


def confirm_screen(calls, rows, how, fmt, zones, tz, extensions, voicemail, queue_like, chosen_queues, has, dates, opening):
    table = [h('<tr><td>{when}</td><td data-l="{l}">{who}</td><td data-l="Way">{way}</td><td>{o}</td><td data-l="Answered by">{by}</td>'
               '<td data-l="Talked for">{talked}</td></tr>', l="Called" if c["way"] == "Outgoing" else "From", who=who(c),
               o=result_pill(c), **{k: c[k] for k in ("when", "way", "by", "talked")}) for c in rows]
    queues = h('<div class="card"><h2>Phone or queue?</h2><p class="small muted">These numbers are on queue calls that nobody answered, '
               'and never answer a call themselves. Tick the ones that are the number of the queue, not a phone.</p>'
               '<div class="row wide gap">{q}</div></div>', q=[
                   h('<label><input type="checkbox" data-queue="{n}"{c}> {n} is a queue</label>', n=n,
                     c=Safe(" checked") if n in chosen_queues else "") for n in queue_like]) if queue_like else ""
    order = h('<p class="note gap"><b>⚠ Please check the dates.</b> They can be read in more than one way. The first one is '
              '<select name="timeFormat" aria-label="How dates are written">{o}</select></p>',
              o=options(dates, dates[0][0])) if len(dates) > 1 else ""
    extra = ""
    if fmt.startswith("asterisk"):
        extra = add_file("queueLog", "Add queue log", has, "Asterisk's queue_log file gives exact waits.")
    elif fmt == "cucm":
        extra = add_file("cmr", "Add quality file (CMR)", has, "Cisco's CMR file gives the sound quality.")
    vm = h('<label>Voicemail numbers or devices<br><input type="text" name="voicemail" value="{v}" placeholder="8000, VoiceMail*">'
           '</label>', v=voicemail) if fmt != "csv" else ""
    zone = "Show times in" if fmt == "cucm" else "Times in the file are"
    return h("""<h1 tabindex="-1">{title}</h1><p>{first} Compare one with what you remember, especially the time.</p><p class="small muted">{how}</p>{order}
<div class="card"><table class="stack"><thead><tr><th scope="col">When</th><th scope="col">Number</th><th scope="col">Way</th><th scope="col">Outcome</th><th scope="col">Answered by</th><th scope="col">Talked for</th></tr></thead><tbody>{table}</tbody></table></div>
{queues}<div class="card"><h2>Things that change the numbers</h2><div class="row wide">
<label>{zone}<br><select name="tz">{zones}</select></label>
<label>Your internal extensions have<br><select name="extensions">{ext}</select></label>{vm}
<label>Opening hours (optional)<br><input type="text" name="hours" value="{opening}" placeholder="{example}" size="36"></label></div>{extra}</div>{notes}
<div class="row gap"><button class="btn" data-go="result">Yes, show the result</button>{back}</div>""",
             title="Does this look right?" if len(calls.records) == 1 else "Do these look right?",
             first="One call." if len(calls.records) == 1 else f"The first {len(rows)} of {len(calls.records):,} calls.",
             how=how, order=order, table=table, queues=queues, zone=zone, zones=options([(z, z.replace("_", " ")) for z in zones], tz),
             ext=options(EXTENSIONS.items(), extensions), opening=opening, example=hours.EXAMPLE, vm=vm, extra=extra, notes=notes_box(calls.warnings),
             back=h('<button class="btn ghost" data-go="match">No, fix the columns</button>') if fmt == "csv" else
             h('<button class="btn ghost" data-go="restart">No, use another file</button>'))


def add_file(key, words, has, why):
    if key in has:
        return h('<p class="gap small"><b class="good">✓ Added.</b> {w}</p>', w=why)
    return h('<p class="gap"><label><input class="sr" type="file" data-extra="{k}"><span class="btn ghost">{w}</span></label> '
             '<span class="small muted">{y}</span></p>', k=key, w=words, y=why)


def tile(label, value, note="", colour="", hero=False, tag=""):
    return h('<div class="tile{h}">{l} {t}<strong class="{c}">{v}</strong><span class="small muted">{n}</span></div>',
             h=" hero" if hero else "", l=label, t=tag, c=colour, v=value, n=note)


ESTIMATE = Safe('<span class="pill warn">Estimate</span>')


def headline(rep):
    i = rep.get("inbound")
    if not i:
        return f"{rep['records']:,} calls, none of them known to be incoming."
    lost = i["missed"] + i["abandoned"]
    if not lost:
        return f"None of the {i['total']:,} incoming calls went unanswered." if i["total"] > 1 else "The incoming call did not go unanswered."
    text = f"{lost:,} of {i['total']:,} incoming calls went unanswered."
    worst = sorted((x for x in rep["busiestHours"] if x["notAnswered"]), key=lambda x: (-x["notAnswered"], x["hour"]))[:2]
    if lost >= 10 and len(worst) == 2 and len(rep["busiestHours"]) > 2:
        a, b = sorted(x["hour"] for x in worst)
        text += f" {a} and {b} lost the most."
    return text


def period(rep):
    a, b = (datetime.fromisoformat(rep["period"][k]) for k in ("first", "last"))
    if a.date() == b.date():
        return day(a)
    return f"{day(a, '' if (a.year, a.month) == (b.year, b.month) else '%B' if a.year == b.year else '%B %Y')} to {day(b)}"


def tiles(rep):
    out = []
    i = rep.get("inbound")
    if i:
        menu = f"; {i['systemOnly']:,} reached only a menu" if i["systemOnly"] else ""
        out += [tile("Incoming calls answered", f"{i['answerRatePercent']:.0f}%", f"{i['answered']:,} of {i['total']:,} calls{menu}", hero=True),
                tile("Gave up waiting", f"{i['abandoned']:,}", "left the queue (“abandoned”)", "bad" if i["abandoned"] else ""),
                tile("Rang out", f"{i['missed']:,}", "nobody picked up (“missed”)", "warn" if i["missed"] else "")]
    else:
        n = {k: sum(c.get(k, 0) for c in rep["byDirection"].values()) for k in OUTCOME}
        out += [tile("Calls", f"{rep['records']:,}", "none known to be incoming", hero=True),
                tile("Answered", f"{n['answered']:,}", "all directions"),
                tile("Not answered", f"{n['missed'] + n['abandoned']:,}", "rang out or gave up, all directions")]
    waits = rep.get("queueWait") or {}
    if waits.get("answered"):
        out.append(tile("Typical wait", dur(waits["answered"]["median"]), "in queue, answered calls",
                        tag=ESTIMATE if waits["estimatedFromCdr"] else ""))
    elif rep.get("timeToAnswer"):
        out.append(tile("Typical time to answer", dur(rep["timeToAnswer"]["median"]), "from the start of the call, incoming"))
    else:
        out.append(tile("Typical wait", "Not known", "not in this file", "muted"))
    t = rep["talkTime"]
    out.append(tile("Typical talk", dur(t["median"]), f"{dur(t['total'])} in total, all directions") if t else
               tile("Typical talk", "Not known", "not in this file", "muted"))
    return h('<div class="tiles">{t}</div>', t=out)


def busy_hours(rep):
    hours = {int(x["hour"][:2]): x for x in rep["busiestHours"]}
    if not hours:
        return ""
    top = max(x["calls"] for x in hours.values())
    bars = []
    for n in range(min(hours), max(hours) + 1):
        x = hours.get(n, {"calls": 0, "notAnswered": 0})
        no, yes = x["notAnswered"], x["calls"] - x["notAnswered"]
        a, b = 100 * yes / top, 100 * no / top
        bars.append(h('<div title="{l}"><span class="sr">{l}</span><span aria-hidden="true">{no}</span><svg viewBox="0 0 10 100" preserveAspectRatio="none" aria-hidden="true">'
                      '<rect class="fill-no" width="10" y="{y0}" height="{b}"/><rect class="fill-yes" width="10" y="{y1}" height="{a}"/></svg>'
                      '<span aria-hidden="true">{n}</span></div>', l=f"{n:02d}:00: {x['calls']} calls, {no} not answered", no=no,
                      y0=f"{100 - a - b:.2f}", b=f"{b:.2f}", y1=f"{100 - a:.2f}", a=f"{a:.2f}", n=f"{n:02d}"))
    i = rep["inbound"]
    other = "Answered" if i["answered"] + i["missed"] + i["abandoned"] == i["total"] else "Answered, or only a menu"
    key = h('<svg class="key" viewBox="0 0 1 1"><rect class="fill-yes" width="1" height="1"/></svg>{o}'
            '<svg class="key" viewBox="0 0 1 1"><rect class="fill-no" width="1" height="1"/></svg>Not answered (number above each bar)', o=other)
    return h('<div class="card"><h2>Busy hours</h2><p class="small muted">Incoming calls by the hour they started, all days together.{k}</p>'
             '<div class="bars">{b}</div></div>', k=key, b=bars)


def table_card(title, heads, rows, note="", hot=None):
    if not rows:
        return ""
    return h('<div class="card"><h2>{t}</h2><table><thead><tr>{hd}</tr></thead><tbody>{r}</tbody></table>{n}</div>', t=title,
             hd=[h('<th scope="col">{x}</th>', x=x) for x in heads],
             r=[(h('<tr class="hot">{c}</tr>', c=[h("<td>{x}</td>", x=x) for x in row]) if i == hot
                 else h("<tr>{c}</tr>", c=[h("<td>{x}</td>", x=x) for x in row])) for i, row in enumerate(rows)],
             n=h('<p class="small muted gap">{n}</p>', n=note) if note else "")


def group_card(title, rows, first):
    """One table of the calls split by number dialled or queue (#17). The line with most calls not
    answered is marked. Empty when there is nothing to show."""
    if not rows:
        return ""
    hot = max(range(len(rows)), key=lambda i: (rows[i]["notAnswered"], -i)) if any(g["notAnswered"] for g in rows) else None
    body = [(g["name"], g["calls"], h('<span class="{k}">{n}</span>', k="bad" if g["notAnswered"] else "muted", n=g["notAnswered"]),
             cell_dur(g["medianWait"]), "-" if g["averageMos"] is None else f"{g['averageMos']:.2f}") for g in rows]
    return table_card(title, (first, "Calls", "Not answered", "Median wait", "Average sound"), body,
                      "Inbound calls only. “-” means the export does not hold that figure. Not stored.", hot=hot)


def hours_cards(records, rep, tz, week):
    """Missed calls inside and outside the opening hours. Nothing without them."""
    if not week:
        return ""
    s = hours.split(records, tz, week)
    lost = s["inHours"] + s["outOfHours"]
    top = max(s["inHours"], s["outOfHours"], 1)
    bars = [h('<div class="gap"><span class="small muted">{l} · {n}</span><svg class="hbar" viewBox="0 0 100 10" '
              'preserveAspectRatio="none" aria-hidden="true"><rect class="{c}" width="{w}" height="10"/></svg></div>',
              l=label, n=f"{n:,}", c=colour, w=f"{100 * n / top:.1f}")
            for label, n, colour in (("In hours", s["inHours"], "fill-yes"), ("Out of hours", s["outOfHours"], "fill-no"))]
    words = f"{s['outOfHoursPercent']}% of missed incoming calls came out of hours." if lost else "No incoming calls were missed."
    card = h('<div class="card"><h2>Missed calls: in hours vs out of hours</h2><p class="row"><span class="small muted">Opening hours</span>{c}</p>'
             '{b}<p class="small muted gap">{w} Times are in {z}.</p></div>', c=[h('<span class="chip">{x}</span>', x=x) for x in s["hours"]],
             b=bars, w=words, z=s["timezone"].replace("_", " "))
    days = table_card("Missed calls by day", ("Day", "In hours", "Out of hours"),
                      [(d["day"], "–" if d["inHours"] is None else d["inHours"], d["outOfHours"]) for d in s["byDay"]])
    return h("{a}{b}", a=card, b=days)


SHOWN = 10  # rows on screen: more would bury the cards below, above all on a phone


def when(iso):
    t = datetime.fromisoformat(iso)
    return h('<span class="nw">{d}</span>', d=f"{t.day} {t:%b %H:%M}")


def back_table(callers, withheld, links, key, hidden=False):
    """One period of "not called back". In the downloaded report (no links) every row is listed."""
    shown = callers[:SHOWN] if links else callers
    rows = [h('<tr><td>{n}</td><td data-l="Missed">{m}</td><td data-l="First missed">{f}</td><td data-l="Last missed">{l}</td></tr>',
              n="Number not known" if c["caller"] == "unknown" else c["caller"], m=c["missed"], f=when(c["first"]),
              l=when(c["last"])) for c in shown]
    notes = []
    if len(shown) < len(callers):
        notes.append(f"The newest {len(shown):,} of {len(callers):,} callers. Export CSV lists them all.")
    if withheld:
        notes.append(f"Calls with no number cannot be matched: {withheld:,}.")
    table = h('<table class="stack"><thead><tr><th scope="col">Caller</th><th scope="col">Missed</th><th scope="col">First missed</th>'
              '<th scope="col">Last missed</th></tr></thead><tbody>{r}</tbody></table>', r=rows) if rows else \
        h('<p>Every missed caller with a number got through later or was phoned.</p>')
    return h('<div data-period="{k}"{off}>{t}{n}</div>', k=key, off=Safe(" hidden") if hidden else "",
             t=table, n=[h('<p class="small muted gap">{n}</p>', n=n) for n in notes])


def not_called_back_card(records, rep, tz, mask, internal, links):
    lost = rep.get("inbound", {})
    if not lost.get("missed", 0) + lost.get("abandoned", 0):
        return ""
    back = not_called_back(records, tz, masker(mask, re.compile(internal)))
    toggle = links and back["longerThanRecent"]
    if toggle:
        tables = [back_table(back["recent"], back["recentWithheld"], links, "recent"),
                  back_table(back["callers"], back["withheld"], links, "all", hidden=True)]
    else:
        tables = [back_table(back["callers"], back["withheld"], links, "all")]
    buttons = ""
    if links:
        buttons = h('<div class="row chips">{t}<button class="btn ghost" data-download="callbacks">Export CSV</button></div>',
                    t=h('<button class="toggle" data-recent aria-pressed="true">Last 7 days</button>') if toggle else "")
    return h('<div class="card"><h2>Missed, no later call</h2>{b}{t}<p class="small muted gap">A call back is any answered or '
             'outgoing call to the same number after the last missed call.{w}</p></div>', b=buttons, t=tables,
             w=" “Last 7 days” counts back from the last call in the file." if toggle else "")


def result_cards(records, rep, tz, mask, internal, links, week=None):
    groups = by_number_and_queue(records, mask, internal, rep["quality"]["threshold"], 10)
    by_id = {r["callId"]: r for r in records}
    names = {} if mask else {party(r, ("caller",)).get("extension"): party(r, ("caller",)).get("displayName")
                             for r in records if r.get("callDirection") == "inbound"}
    waits = rep.get("queueWait") or {}
    rows = [(label, cell_dur(s["median"]), cell_dur(s["p90"]), cell_dur(s["max"])) for label, s in (
        ("Got through", waits.get("answered")), ("Gave up", waits.get("abandoned")),
        ("Time to answer", rep.get("timeToAnswer"))) if s]
    estimated = waits.get("estimatedFromCdr")
    waiting = table_card("Waiting", ("", "Typical", "9 in 10 under", "Longest"), rows,
                         (f"Estimate: the queue wait of {estimated:,} of the calls is worked out from call times and may include menu time. " if estimated
                          else "Waits are read from your file, not estimated. " if waits else "The file holds no queue waits. ")
                         + "“Typical” is the middle value.")
    def caller(number):
        known = number != "unknown"
        name = names.get(number)
        return h('{n} <span class="muted">{m}</span>', n=number if known else "Number not known",
                 m=name if known and name and name != number else "")
    q = rep["quality"]
    worst = []
    for w in q["worst"]:
        c = call_row(by_id[w["callId"]], tz, mask, internal)
        when = h('<button class="link" data-call="{i}">{w}</button>', i=c["id"], w=c["when"]) if links else c["when"]
        worst.append((when, who(c), sound(w["mos"])))
    quality = table_card("Worst-sounding calls", ("When", "Number", "Sound"), worst,
                         f"Score 1 to 5; under {q['threshold']:g} is poor: {q['belowThreshold']:,} calls. Measured on {q['withMos']:,} of "
                         f"{rep['records']:,} calls. The rest are not included.") or h(
        '<div class="card"><h2>Sound quality</h2><p class="big muted">Not measured</p><p class="small muted">This file does not include it.</p></div>')
    return h('{b}{o}{m}<div class="two">{c}</div>', b=busy_hours(rep), o=hours_cards(records, rep, tz, week),
             m=not_called_back_card(records, rep, tz, mask, internal, links), c=[
        group_card("By number dialled", groups["destinations"], "Number dialled"),
        group_card("By queue", groups.get("queues", []), "Queue"),
        waiting,
        table_card("Who answered", ("Person or phone", "Calls", "Talk time"),
                   [(a["who"], a["calls"], cell_dur(a["talkSeconds"])) for a in rep["topAnswerers"]]),
        table_card("Top callers", ("Caller", "Calls", "Unanswered"),
                   [(caller(c["caller"]), c["calls"], h('<span class="{k}">{n}</span>', k="bad" if c["notAnswered"] else "muted",
                                                        n=c["notAnswered"])) for c in rep["topCallers"]]),
        quality])


def summary(records, rep, tz):
    return h('<p class="muted small">{n} calls · {p} · {z}</p><h1 tabindex="-1">{t}</h1>', n=f"{rep['records']:,}", p=period(rep),
             z=rep["timezone"].replace("_", " "), t=headline(rep))


def _meeting_time(minutes):
    h_, m_ = divmod(int(minutes), 60)
    return f"{h_} h {m_:02d} min" if h_ else f"{m_} min"


def meetings_screen(s):
    """Zoom Meetings: a summary of meetings, never calls. No call outcomes, no missed calls."""
    note = h('<div class="note"><b>Meetings are not calls.</b> None is counted as answered or missed, and no call outcome is shown.</div>')
    warnings = notes_box(s["warnings"])
    restart = h('<p class="gap"><button class="btn ghost" data-go="restart">Start again</button></p>')
    if not s["meetings"]:
        return h('''<h1 tabindex="-1">Zoom Meetings summary</h1><p class="muted small">Zoom Meetings</p>{note}
<div class="card"><p>No meetings found in this file.</p></div>{w}{r}''', note=note, w=warnings, r=restart)
    span = "" if not s["firstDay"] else (f" · {s['firstDay']}" if s["firstDay"] == s["lastDay"] else f" · {s['firstDay']} to {s['lastDay']}")
    counts = (h("average {a}, most {m} (from {n} meetings with a participant count)",
                a=s["averageParticipants"], m=s["mostParticipants"], n=s["meetingsWithParticipants"])
              if s["averageParticipants"] is not None else "no participant counts in the input")
    duration_note = ("" if s["meetingsWithDuration"] == s["meetings"] else
                     f"; {s['meetings'] - s['meetingsWithDuration']} meeting(s) without a usable duration left out")
    tiles_ = h('<div class="tiles even">{t}</div>', t=[
        tile("Meetings", f"{s['meetings']:,}", (f"{s['firstDay']} to {s['lastDay']}" if s["firstDay"] else "dates not known"), hero=True),
        tile("Total meeting time", _meeting_time(s["totalMinutes"]), f"from {s['meetingsWithDuration']} meeting(s) with a duration{duration_note}"),
        tile("People per meeting", "Not known" if s["averageParticipants"] is None else f"avg {s['averageParticipants']}", counts,
             "muted" if s["averageParticipants"] is None else ""),
        tile("With a recording", f"{s['withRecording']:,}", f"of {s['meetings']:,} meetings"),
        tile("With video", f"{s['withVideo']:,}", f"of {s['meetings']:,} meetings"),
    ])
    table = h("""<div class="card"><h2>What the pages say</h2><table><tbody>
<tr><td class="muted nw">Meetings</td><td>{n}{span}</td></tr>
<tr><td class="muted nw">Total meeting time</td><td>{total}</td></tr>
<tr><td class="muted nw">People per meeting</td><td>{people}</td></tr>
<tr><td class="muted nw">With a recording</td><td>{rec}</td></tr>
<tr><td class="muted nw">With video</td><td>{vid}</td></tr>
</tbody></table></div>""", n=f"{s['meetings']:,}", span=span, total=_meeting_time(s["totalMinutes"]),
        people=counts, rec=f"{s['withRecording']:,} of {s['meetings']:,}", vid=f"{s['withVideo']:,} of {s['meetings']:,}")
    about = h("""<div class="card"><h2>What to know</h2><p class="small muted">Zoom's dashboard meetings API needs a Business plan or higher; each request covers one month, within the last six months. Both the meetings list and each participants list are paged with a next_page_token: if a page says there are more pages, add the remaining pages, as this summary covers the pages in the file. Participants link to a meeting by its numeric id.</p></div>""")
    return h('''<h1 tabindex="-1">Zoom Meetings summary</h1><p class="muted small">{n} meetings{span}</p>{note}{t}{table}{about}{w}{r}''',
             n=f"{s['meetings']:,}", span=span, note=note, t=tiles_, table=table, about=about, w=warnings, r=restart)


def downloads(fmt):
    return h("""<div class="row gap"><button class="btn" data-download="report">Download report</button><button class="btn ghost" data-download="open-cdr">Open CDR JSON</button>{m}<button class="link" data-go="confirm">Change time zone or settings</button><button class="link" data-go="restart">Start again</button></div>
<p class="small gap"><label><input type="checkbox" name="mask"> Hide outside numbers and callers' names in the report.</label> <span class="muted">Open CDR JSON always holds full numbers.</span></p>""",
             m=h('<button class="btn ghost" data-download="map">Column map</button>') if fmt == "csv" else "")


def result_screen(calls, fmt, tz, internal, has, week):
    rep = analyse(calls.records, tz, internal=internal)
    waits = rep.get("queueWait") or {}
    gap = any(outcome(r) in ("answered", "abandoned") and (r.get("callSource") or {}).get("queueInfo") for r in calls.records) \
        and (waits.get("estimatedFromCdr") or not waits.get("answered"))
    add = h('<div class="note"><b>Add more to fill the gaps.</b>{a}</div>', a=add_file(
        "queueLog", "Add queue log", has, "Asterisk's queue_log file gives exact waits.")) \
        if fmt.startswith("asterisk") and gap and "queueLog" not in has else ""
    return h("""{s}{d}{t}{c}{a}{n}<div class="card" id="calls"><h2>All calls</h2><div class="row chips" id="chips"></div>
<table class="stack"><thead><tr><th scope="col">When</th><th scope="col">Number</th><th scope="col">Outcome</th><th scope="col">Waited</th><th scope="col">Answered by</th><th scope="col">Talked</th><th scope="col">Sound</th></tr></thead><tbody id="rows"></tbody></table>
<p class="small gap"><button class="link" id="more">Show more</button> <span class="muted">Choose a call to see it step by step.</span></p></div>""",
             s=summary(calls.records, rep, tz), d=downloads(fmt), t=tiles(rep),
             c=result_cards(calls.records, rep, tz, False, internal, True, week), a=add, n=notes_box([*calls.warnings, *rep["notes"]]))


def ordinal(n):
    return {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth"}.get(n, f"number {n}")


def call_title(c):
    parts = {p["part"]: p["seconds"] for p in c["parts"]}
    if c["outcome"] == "answered":
        at = next((i for i, p in enumerate(c["rang"], 1) if p["result"] == "answered"), 1)
        where = f", on the {ordinal(at)} phone" if at > 1 else ""
        before = parts.get("Before a person answered")
        return f"Answered{'' if before is None else ' after ' + dur(before)}{where}"
    if c["voicemail"]:
        return "Nobody answered, so it went to voicemail"
    whole = dur(parts["Whole call"])
    return {"abandoned": f"The caller gave up waiting after {whole}", "missed": f"Nobody answered, for {whole}",
            "system": "Only a menu or announcement answered"}.get(c["outcome"], "Still in progress when exported")


def call_body(c):
    """One call, from callview.describe()."""
    t = datetime.fromisoformat(c["started"])
    items = []
    for s in c["steps"]:
        w = s["what"]
        colour = "warn" if "not answered" in w or w.endswith((": busy", "could not be completed")) else "good" if " answered" in w else ""
        items.append(h('<li><span class="t">{l}</span><span class="n {c}"></span><div>{w}</div><span class="d small muted">{a}</span></li>',
                       l=s["local"] or "Not known", c=colour, w=w,
                       a="" if not s["afterSeconds"] else f"{dur(s['afterSeconds'])} in"))
    number = c["caller"]["number"]
    facts = [("Who called", ("Number not known (withheld, or not in the file)" if number == "unknown" else number)
              + (f", {c['caller']['name']}" if c["caller"]["name"] else "")),
             ("Dialled", c["dialled"] or "Not in this file"), ("Queue", c["queue"]),
             ("Who answered", c["answeredBy"] or "Nobody"), ("How it ended", c["ended"]), ("Call ID", c["callId"])]
    q = c["quality"]
    quality = h('<p class="big">{s}</p><table><tbody>{r}</tbody></table>', s=sound(q.get("mosScore")), r=[
        h('<tr><td>{l}</td><td>{v}</td></tr>', l=label, v=f"{q[k]:g}{unit}" if k in q else "Not in this file") for k, label, unit in (
            ("packetLossPercent", "Lost audio", "%"), ("jitterMs", "Delay variation (jitter)", " ms"), ("latencyMs", "Delay (latency)", " ms"))]) \
        if q else h('<p class="big muted">Not measured</p><p class="small muted">This file does not include it.</p>')
    return h("""<h1 tabindex="-1">{title}</h1><p class="muted">{when} · {way} · {zone}</p>
<div class="tiles even">{tiles}</div>
<div class="card"><h2>Step by step</h2><ol class="line">{items}</ol></div>
<div class="card"><h2>The call</h2><table><tbody>{facts}</tbody></table></div>
<div class="card"><h2>Sound quality</h2>{quality}</div>{notes}""", title=call_title(c), when=f"{day(t)}, {t:%H:%M:%S}",
             way=WAY.get(c["direction"], "Direction not known").lower(), zone=c["timezone"].replace("_", " "),
             tiles=[tile(p["part"], dur(p["seconds"]), "" if p["note"] == "estimated" else plain(p["note"]),
                         "muted" if p["seconds"] is None else "", tag=ESTIMATE if p["note"] == "estimated" else "") for p in c["parts"]],
             items=items, facts=[h("<tr><td class=\"muted nw\">{k}</td><td>{v}</td></tr>", k=k, v=v) for k, v in facts if v],
             quality=quality, notes=notes_box(c["notes"]))


def call_screen(c, fmt, only):
    return h('{b}{x}{d}', x=call_body(c), d=downloads(fmt),
             b="" if only else h('<p><button class="link" data-go="result">← All calls</button></p>'))


def side_box(key, name):
    return h('<div class="card"><h2>{n}</h2><div class="drop" data-side-box="{k}"><p data-name="{k}">No file yet</p>'
             '<p class="muted small">Drop a file or choose one</p><p class="gap"><label><input class="sr" type="file" data-side="{k}" '
             'aria-label="File for {n}"><span class="btn ghost">Choose</span></label></p></div></div>', k=key, n=name)


def compare_screen(result=None, mb=10):
    """result: compare.compare() of the two files, once both are there."""
    changed = ""
    if result:
        rows = {r["key"]: r for r in result["rows"]}
        tiles_ = [tile(label, h('{a} → {b}', a=rows[k]["a"], b=rows[k]["b"]), rows[k]["change"]) for k, label in (
            ("missed", "Missed calls"), ("waitSeconds", "Average wait"), ("mos", "Average sound score (MOS)"))]
        table = [h('<tr><td><b>{l}</b></td><td data-l="Period A">{a}</td><td data-l="Period B">{b}</td><td data-l="Change">{c}</td></tr>',
                   l=r["label"], a=r["a"], b=r["b"], c=r["change"]) for r in result["rows"]]
        span = " ".join(f"Period {n.upper()}: {p['first']} to {p['last']}, {p['calls']:,} calls."
                        for n, p in (("a", result["a"]), ("b", result["b"])))
        changed = h('<div class="card" id="changed"><h2>What changed</h2><p class="small muted">{s}</p><div class="tiles cmp">{t}</div>'
                    '<table class="stack gap"><thead><tr><th scope="col">Figure</th><th scope="col">Period A</th><th scope="col">Period B</th>'
                    '<th scope="col">Change</th></tr></thead><tbody>{r}</tbody></table>{n}</div>', s=span, t=tiles_, r=table,
                    n=[h('<p class="small muted gap">{n}</p>', n=n) for n in result["notes"]])
    return h("""<h1 tabindex="-1">Compare two periods</h1><p>Add two exports and see what changed from A to B. <b>Nothing is kept.</b></p>
<div id="message"></div><div class="two">{a}{b}</div>
<p class="small gap">Up to {mb} MB together. Your own CSV format? Match its columns once on the first screen, then
<label><input class="sr" type="file" id="map" accept=".json,application/json"><span class="link">load its column map</span></label> <span id="mapname" class="good"></span></p>
{c}<p class="small muted gap">Nothing is saved. Closing this page removes both files from memory.</p>
<p class="gap"><button class="btn ghost" data-go="restart">Back</button></p>""",
             a=side_box("calls", "Period A"), b=side_box("callsB", "Period B"), mb=mb, c=changed)


# ---------- whole pages ----------

def css():
    return Safe(files("callmagpie").joinpath("static", "app.css").read_text(encoding="utf-8"))


def index(limit_mb):
    start = h("""<h1 tabindex="-1">See what happened on your phones</h1>
<p>Add your call records and read the result. No account needed.</p><div id="message"></div>
<div class="card"><div class="drop" id="drop"><p class="big">Drop a call records file here</p><p class="muted small">CSV or text export, up to {n} MB</p>
<p class="gap"><label><input class="sr" type="file" id="file"><span class="btn">Choose a file</span></label></p></div>
<p class="gap"><label for="paste"><b>Or paste records</b></label></p>
<textarea id="paste" placeholder="Paste rows here, with the heading row if there is one"></textarea>
<div class="row between gap"><button class="btn ghost" id="read">Read pasted records</button>
<span class="small">Have a column map from last time? <label><input class="sr" type="file" id="map" accept=".json,application/json"><span class="link">Load it</span></label> <span id="mapname" class="good"></span></span></div></div>
<p class="gap"><button class="link" data-go="compare">Compare two periods</button></p>
<p class="muted small gap">Recognised without setup: Asterisk, FreePBX, FreeSWITCH and Cisco Unified CM. For any other CSV file you match its columns once.</p>""", n=limit_mb)
    steps = [h('<li{on}><b>{i}</b><span class="dot">. </span>{w}</li>', on=Safe(' aria-current="step"') if i == 1 else "", i=i, w=w) for i, w in enumerate(STEPS, 1)]
    return h("""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>CallMagpie</title>
<link rel="icon" href="data:,"><link rel="stylesheet" href="app.css"><script src="app.js" defer></script></head>
<body data-limit="{n}"><header>{logo}<b>CallMagpie</b><ol class="steps" id="steps">{steps}</ol><p class="stepnow" id="stepnow" aria-hidden="true">Step 1 of {count}: {first}</p></header>
<div class="sr" role="status" id="status"></div><main id="main" class="narrow">{start}</main><footer>{kept}</footer>
<noscript><p class="card">This page needs JavaScript, which runs only on this computer.</p></noscript></body></html>""",
             n=limit_mb, logo=LOGO, steps=steps, start=start, kept=KEPT, count=len(STEPS), first=STEPS[0])


def standalone(title, body, hidden):
    return h("""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><title>{t}</title><style>{c}</style></head>
<body><header>{l}<b>CallMagpie</b></header><main>{b}</main><footer>{f}</footer></body></html>""", t=title, c=css(), l=LOGO, b=body,
             f="Made with CallMagpie. " + ("Outside numbers and callers' names are hidden." if hidden else
                                           "This report holds full phone numbers: share it with care."))


def report_page(calls, tz, mask, internal, week=None):
    """The report as one file: everything is inside it and it asks for nothing."""
    rep = analyse(calls.records, tz, mask=mask, internal=internal)
    pattern = re.compile(internal)
    notes = [mask_text(w, mask, pattern) for w in [*calls.warnings, *rep["notes"]]]
    return standalone("Call report", h("{s}{t}{c}{n}", s=summary(calls.records, rep, tz), t=tiles(rep),
                                       c=result_cards(calls.records, rep, tz, mask, internal, False, week), n=notes_box(notes)), mask)


def call_report_page(c, mask):
    return standalone("One call", call_body(c), mask)
