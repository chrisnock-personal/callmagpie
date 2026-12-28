"""An unreadable duration in a mapped CSV is left out with a warning that names the value (#19)."""
import io
from datetime import timezone

from callmagpie.convert import convert

CMAP = {"start": "Start", "caller": "From", "callee": "To", "state": "Outcome",
        "duration": "Length", "talk": "Length"}


def _convert(text, cmap=CMAP):
    return convert(io.StringIO(text), fmt="csv", cmap=cmap, states={"Picked": "ended"}, tz=timezone.utc)


def test_unreadable_length_is_named_in_a_warning():
    c = _convert("Start,From,To,Outcome,Length\n"
                 "2026-12-01 09:00:00,07000000001,201,Picked,05:30\n"
                 "2026-12-01 09:05:00,07000000002,201,Picked,1m 30s\n")
    assert c.warnings == ["row 2: cannot read Length '05:30', left out",
                          "row 3: cannot read Length '1m 30s', left out"]
    assert len(c.records) == 2


def test_readable_and_empty_durations_give_no_warning():
    c = _convert("Start,From,To,Outcome,Length\n"
                 "2026-12-01 09:00:00,07000000001,201,Picked,0:05:30\n"
                 "2026-12-01 09:05:00,07000000002,201,Picked,\n"
                 "2026-12-01 09:10:00,07000000003,201,Picked,90\n")
    assert c.warnings == []
    assert len(c.records) == 3


def test_unreadable_queue_wait_is_warned_too():
    cmap = {"start": "Start", "caller": "From", "callee": "To", "state": "Outcome", "queueWait": "Waited"}
    c = _convert("Start,From,To,Outcome,Waited\n2026-12-01 09:00:00,07000000001,201,Picked,a while\n", cmap)
    assert c.warnings == ["row 2: cannot read Waited 'a while', left out"]


def test_one_column_feeding_two_fields_warns_once_per_row():
    c = _convert("Start,From,To,Outcome,Length\n2026-12-01 09:00:00,07000000001,201,Picked,05:30\n")
    assert len(c.warnings) == 1
