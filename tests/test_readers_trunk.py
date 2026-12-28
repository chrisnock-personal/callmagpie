"""The trunk a call came in on, read from the export (#17)."""
from datetime import timezone

from callmagpie.readers import cucm_leg


def row(**kw):
    base = {"cdrRecordType": "1", "dateTimeOrigination": "1767000000", "origDeviceName": "", "destDeviceName": "",
            "globalCallID_callManagerId": "1", "globalCallID_callId": "9", "duration": "0"}
    base.update(kw)
    return base


def test_cucm_inbound_trunk_is_the_gateway_device():
    r = row(dateTimeOrigination="1767000000", dateTimeConnect="1767000005", dateTimeDisconnect="1767000060",
            origDeviceName="ITSP-GW1", destDeviceName="SEP0011223344AA", finalCalledPartyNumber="201", duration="55")
    leg = cucm_leg(1, r, timezone.utc, None, lambda *a: None)
    assert leg["trunk"] == "ITSP-GW1"


def test_cucm_phone_to_phone_names_no_trunk():
    r = row(dateTimeOrigination="1767000000", dateTimeConnect="1767000005", dateTimeDisconnect="1767000060",
            origDeviceName="SEP0011223344AA", destDeviceName="SEP0011223355BB", finalCalledPartyNumber="202", duration="55")
    leg = cucm_leg(1, r, timezone.utc, None, lambda *a: None)
    assert leg["trunk"] == ""
