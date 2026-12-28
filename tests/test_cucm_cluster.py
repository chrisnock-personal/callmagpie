"""Two CUCM clusters can reuse a callManagerId and callId. Their calls must stay apart (#33).
Made-up numbers and names only."""
import io
from datetime import timezone
from pathlib import Path

from callmagpie.convert import convert

HEADER = Path(__file__).resolve().parent.parent / "examples" / "cucm-cdr.csv"


def _csv(cluster_rows):
    lines = HEADER.read_text(encoding="utf-8").splitlines()
    head, types = lines[0] + ",globalCallID_ClusterID", lines[1] + ",INTEGER"
    rows = []
    for cluster, row in cluster_rows:
        rows.append(row + f",{cluster}")
    return "\n".join([head, types] + rows) + "\n"


# Same globalCallID_callManagerId (1) and globalCallID_callId (1001) in both rows; only the cluster differs.
ROW = ("1,1,1001,101,1784016300,01632960011,4000,2001,4000,102,1784016315,1784016675,360,1,0,"
       "SEPAAAAAAAAAAAA,SEPBBBBBBBBBBBB,,{pkid}")


def test_same_call_id_in_two_clusters_stays_two_calls():
    text = _csv([(1, ROW.format(pkid="11111111-0000-0000-0000-000000000001")),
                 (2, ROW.format(pkid="22222222-0000-0000-0000-000000000002"))])
    calls = convert(io.StringIO(text), fmt="cucm", tz=timezone.utc)
    assert len(calls.records) == 2


def test_same_call_id_in_one_cluster_is_still_one_call():
    text = _csv([(1, ROW.format(pkid="11111111-0000-0000-0000-000000000001")),
                 (1, ROW.format(pkid="22222222-0000-0000-0000-000000000002"))])
    calls = convert(io.StringIO(text), fmt="cucm", tz=timezone.utc)
    assert len(calls.records) == 1
