"""Zoom Meetings: the dashboard list of meetings (`/metrics/meetings`) and the participants pages of each meeting
(`/metrics/meetings/{meetingId}/participants`), read from JSON as documented in Zoom's API reference (read
2026-12-29). Made-up samples only so far.

A meeting is not a call. It is never answered or missed, and it does not go into the call report. This module
gives its own summary: how many meetings, their total length, and people per meeting. Topics and names are
not shown. Only the documented fields are read; anything else is ignored.
"""
import json
from datetime import datetime

from .readers import json_records

FORMAT = "zoom-meetings-json"


def _minutes(value):
    """Zoom gives duration in minutes, as a string in the list response. None when it is not a whole number."""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _day(value):
    """The date part of an ISO time, or None when it does not read as one."""
    text = str(value or "")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def read(text):
    """(meetings, warnings). Each meeting is a dict. Participants pages attach to a meeting by meeting_number,
    which is the meeting's numeric id. A meeting seen on two pages counts once; a participant entry seen on
    two pages of the same meeting counts once."""
    warnings, meetings, people = [], [], {}
    saw_meetings_page = saw_participants_page = more_meetings = more_people = False
    for obj in json_records(text):
        if not isinstance(obj, dict):
            continue
        if isinstance(obj.get("meetings"), list):
            saw_meetings_page = True
            if obj.get("next_page_token"):
                more_meetings = True
            meetings.extend(m for m in obj["meetings"] if isinstance(m, dict))
        if isinstance(obj.get("participants"), list):
            saw_participants_page = True
            if obj.get("next_page_token"):
                more_people = True
            key = str(obj.get("meeting_number") or "")
            if not key:
                warnings.append("a participants page has no meeting_number, so its people are not linked to a meeting")
                continue
            bucket = people.setdefault(key, {})
            for p in obj["participants"]:
                if isinstance(p, dict):
                    bucket.setdefault(json.dumps(p, sort_keys=True), p)
    if more_meetings:
        warnings.append("a meetings page has a next_page_token, so more meetings exist; this summary covers only the pages in the input")
    if more_people:
        warnings.append("a participants page has a next_page_token, so more participants exist; this summary covers only the pages in the input")
    if saw_participants_page and not saw_meetings_page:
        warnings.append("only participants pages were found, with no meetings list, so there are no meetings to summarise")
    out, seen = [], set()
    for m in meetings:
        key = str(m.get("uuid") or m.get("id") or "")
        if not key:
            warnings.append("a meeting has no uuid or id, so it is left out")
            continue
        if key in seen:
            continue
        seen.add(key)
        linked = people.get(str(m.get("id")), {})
        out.append({
            "start": m.get("start_time") or "",
            "end": m.get("end_time") or "",
            "minutes": _minutes(m.get("duration")),
            "listedParticipants": m.get("participants") if isinstance(m.get("participants"), int) else None,
            "linkedParticipants": len(linked) if linked else None,
            "recording": m.get("has_recording") is True,
            "video": m.get("has_video") is True,
        })
    return out, warnings


def summarise(text):
    """The summary dict: counts, total minutes, people per meeting, date range, and warnings."""
    meetings, warnings = read(text)
    minutes = [m["minutes"] for m in meetings if m["minutes"] is not None]
    counts = [m["linkedParticipants"] if m["linkedParticipants"] is not None else m["listedParticipants"]
              for m in meetings]
    counts = [c for c in counts if c is not None]
    days = sorted(d for d in (_day(m["start"]) for m in meetings) if d)
    if any(m["minutes"] is None for m in meetings):
        warnings.append(f"{sum(m['minutes'] is None for m in meetings)} meeting(s) have no usable duration; "
                        "they are left out of the total")
    if any(not m["start"] for m in meetings):
        warnings.append(f"{sum(not m['start'] for m in meetings)} meeting(s) have no start time")
    return {
        "meetings": len(meetings),
        "totalMinutes": sum(minutes),
        "meetingsWithDuration": len(minutes),
        "averageParticipants": round(sum(counts) / len(counts), 1) if counts else None,
        "mostParticipants": max(counts) if counts else None,
        "meetingsWithParticipants": len(counts),
        "withRecording": sum(m["recording"] for m in meetings),
        "withVideo": sum(m["video"] for m in meetings),
        "firstDay": days[0] if days else None,
        "lastDay": days[-1] if days else None,
        "warnings": warnings,
    }


def render(s):
    """Plain text for the command line. Meetings are not calls, so nothing here is answered or missed."""
    if s["meetings"] == 0:
        return "Zoom Meetings: no meetings found in the input.\n"
    hours, mins = divmod(s["totalMinutes"], 60)
    lines = [f"Zoom Meetings: {s['meetings']} meetings"
             + (f", {s['firstDay']} to {s['lastDay']}" if s["firstDay"] else "") + "."]
    lines.append(f"- Total meeting time: {hours} h {mins:02d} min"
                 + ("" if s["meetingsWithDuration"] == s["meetings"] else
                    f" ({s['meetings'] - s['meetingsWithDuration']} meeting(s) without a duration left out)"))
    if s["averageParticipants"] is not None:
        lines.append(f"- People per meeting: average {s['averageParticipants']}, most {s['mostParticipants']} "
                     f"(from {s['meetingsWithParticipants']} meetings with a participant count)")
    else:
        lines.append("- People per meeting: no participant counts in the input")
    lines.append(f"- With a recording: {s['withRecording']}; with video: {s['withVideo']}")
    lines.append("- Meetings are not calls: none is counted as answered or missed.")
    return "\n".join(lines) + "\n"
