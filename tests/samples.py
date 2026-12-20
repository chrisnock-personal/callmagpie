"""Every sample, with the options for CallMagpie and for the skill. @name is a file in examples/.

CallMagpie is never told the format. The skill always is, as it cannot recognise one.
"""
import json
import pathlib

from callmagpie import cli
from callmagpie.readers import parse_tz
from callmagpie.report import analyse

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
RICH = ("caller_id_name,caller_id_number,destination_number,context,start_epoch,answer_epoch,end_epoch,duration,"
        "billsec,hangup_cause,uuid,bleg_uuid,last_app,callee_id_number,rtp_audio_in_mos,cc_queue,"
        "cc_queue_joined_epoch,cc_queue_answered_epoch,cc_queue_canceled_epoch,sip_hangup_disposition,"
        "cc_member_session_uuid")


def case(fmt, *args):
    tz = ["--tz=-05:00"] if fmt == "csv" else ["--tz=UTC"] if fmt == "cucm" else ["--tz=+01:00"]
    if "asterisk-live" in args[0]:
        tz = ["--tz=-05:00"]
    return {"format": fmt, "args": [*args, *tz], "skill": [*args, "--format", fmt, *tz]}


CASES = {
    "asterisk": case("asterisk", "@Master.csv"),
    "asterisk-live": case("asterisk", "@asterisk-live-Master.csv"),
    "asterisk-live-with-queue-log": case("asterisk", "@asterisk-live-Master.csv",
                                         "--queue-log", "@asterisk-live-queue_log.txt"),
    "freepbx-live": case("asterisk-db", "@freepbx-live-cdr.txt"),
    "freepbx-live-with-queue-log": case("asterisk-db", "@freepbx-live-cdr.txt",
                                        "--queue-log", "@freepbx-live-queue_log.txt"),
    "freeswitch": case("freeswitch", "@freeswitch-Master.csv"),
    "freeswitch-live": case("freeswitch", "@freeswitch-live-Master.csv"),
    "freeswitch-live-rich": case("freeswitch", "@freeswitch-live-rich-Master.csv", "--columns", RICH),
    "cucm": case("cucm", "@cucm-cdr.csv", "--voicemail", "8000|CiscoUM.*"),
    "cucm-with-cmr": case("cucm", "@cucm-cdr.csv", "--cmr", "@cucm-cmr.csv", "--voicemail", "8000|CiscoUM.*"),
    "generic": case("csv", "@generic-export.csv", "--map", "@generic-map.json"),
}


def argv(name):
    return [str(EXAMPLES / a[1:]) if a.startswith("@") else a for a in CASES[name]["args"]]


def read(name):
    """(Calls, report) for a sample, read the way the command line reads it."""
    a = cli.build_parser().parse_args(argv(name))
    calls, fmt, *_ = cli.read_calls(a)
    assert fmt == CASES[name]["format"]
    return calls, json.loads(json.dumps(analyse(calls.records, parse_tz(a.tz))))


def leaves(value, path=""):
    """{path: figure} for every single value in a report."""
    if isinstance(value, dict) and value:
        return {k: v for key, x in value.items() for k, v in leaves(x, f"{path}.{key}").items()}
    if isinstance(value, list) and value:
        return {k: v for i, x in enumerate(value) for k, v in leaves(x, f"{path}[{i}]").items()}
    return {path: value}
