"""FreeSWITCH queue calls: a queue that gave up on the call (its own timeout) is not an abandoned call (#33).
Made-up numbers and ids only."""
import io
from datetime import timezone

from callmagpie.callview import describe
from callmagpie.convert import convert

COLUMNS = ("uuid,caller_id_number,destination_number,context,start_epoch,answer_epoch,end_epoch,duration,billsec,"
           "hangup_cause,last_app,cc_queue,cc_queue_joined_epoch,cc_cancel_reason").split(",")


def queue_convert(cancel):
    row = ["u-1", "01632960011", "600", "public", "1797431000", "", "1797431060", "60", "0", "NO_ANSWER",
           "callcenter", "support", "1797431000", cancel]
    return convert(io.StringIO(",".join(row) + "\n"), fmt="freeswitch", columns=COLUMNS, tz=timezone.utc)


def queue_call(cancel):
    return queue_convert(cancel).records[0]


def test_queue_timeout_is_missed_not_abandoned():
    rec = queue_call("TIMEOUT")
    assert rec["callState"] == "missed"


def test_no_agent_timeout_is_missed_too():
    assert queue_call("NO_AGENT_TIMEOUT")["callState"] == "missed"


def test_caller_leaving_the_queue_is_still_abandoned():
    assert queue_call("CANCEL")["callState"] == "abandoned"


def test_queue_timeout_view_does_not_say_the_caller_gave_up():
    calls = queue_convert("TIMEOUT")
    shown = describe(calls.records[0], calls.steps[calls.records[0]["callId"]], timezone.utc)
    assert "caller hung up" not in shown["ended"]
