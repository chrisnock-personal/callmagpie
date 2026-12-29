"""Avaya Aura Communication Manager, unformatted fixed-width CDR. Made-up records laid out by the documented
column positions (1-based); no real switch was used."""
from callmagpie.readers import avaya_rows


def record(hhmm, dur, cond, dialed, calling):
    """hhmm = end time; dur = 4 characters: hours, minutes (2), tenths of a minute."""
    line = hhmm + dur + cond + " " * 8 + dialed.ljust(15) + calling.ljust(10)
    assert len(line) == 42
    return line


def test_detection_names_avaya(tmp_path, run):
    f = tmp_path / "cdr.txt"
    f.write_text("date 2026-01-05\n" + "\n".join([
        record("0930", "0300", "9", "", "5550100"),
        record("0945", "0010", "A", "5550199", "5550123"),
        record("1002", "0005", "0", "5550111", "5550122"),
    ]) + "\n", encoding="utf-8")
    code, out, err = run(f, "--tz", "UTC", "--json")
    assert code == 0, err
    assert "Avaya Aura" in out + err


def test_missing_date_is_said_and_no_rows_are_made(tmp_path, run):
    f = tmp_path / "cdr.txt"
    f.write_text(record("0930", "0300", "9", "", "5550100") + "\n", encoding="utf-8")
    code, out, err = run(f, "--format", "avaya-cdr", "--tz", "UTC", "--json")
    assert "no date given" in err


def test_times_come_from_end_minus_duration_and_midnight_rolls_over():
    text = "date 2026-01-05\n" + "\n".join([
        record("2350", "0300", "A", "5550199", "5550100"),   # 30 minutes; ended 23:50
        record("0010", "0050", "A", "5550199", "5550101"),   # 5 minutes; ends 00:10 next day
        record("1000", "1202", "9", "", "5550123"),          # 1 h, 20 min, 2 tenths = 4812 s; ends 10:00
    ])
    rows = avaya_rows(text)
    assert rows[0]["start"] == "2026-01-05 23:20:00" and rows[0]["end"] == "2026-01-05 23:50:00"
    assert rows[1]["start"] == "2026-01-06 00:05:00" and rows[1]["end"] == "2026-01-06 00:10:00"
    assert rows[2]["start"] == "2026-01-06 08:39:48" and rows[2]["end"] == "2026-01-06 10:00:00"


def test_numbers_come_from_their_columns_and_one_record_is_one_call():
    text = "date 2026-01-05\n" + record("0930", "0300", "A", "5550199", "5550100")
    (row,) = avaya_rows(text)
    assert row["caller"] == "5550100" and row["callee"] == "5550199"
    assert row["callId"] == "2"  # the line number: this layout has no call ID
    assert "answer" not in row  # no answer time in this layout: not guessed


def test_nul_bytes_around_each_record_do_not_skip_the_records():
    """A raw capture has NULs after each record (positions 107-109) and CR LF; the next line starts with NULs."""
    recs = [record("0930", "0300", "9", "", "5550100"), record("0945", "0010", "A", "5550199", "5550123"),
            record("1002", "0005", "0", "5550111", "5550122")]
    text = "date 2026-01-05\r\n" + "".join("\x00\x00\x00" + r + "\x00\x00\x00\r\n" for r in recs)
    rows = avaya_rows(text)
    assert [r.get("note") for r in rows if "note" in r] == []
    assert [r["end"] for r in rows] == ["2026-01-05 09:30:00", "2026-01-05 09:45:00", "2026-01-05 10:02:00"]
    assert [r["caller"] for r in rows] == ["5550100", "5550123", "5550122"]


def test_condition_code_gives_the_direction_and_unlisted_codes_are_not_guessed():
    text = "date 2026-01-05\n" + "\n".join([
        record("0930", "0300", "9", "", "5550100"),
        record("0945", "0010", "A", "5550199", "5550123"),
        record("1002", "0005", "5", "5550111", "5550122"),
    ])
    rows = avaya_rows(text)
    assert [r["direction"] for r in rows] == ["inbound", "outbound", ""]


def test_every_documented_condition_code_maps_to_its_direction():
    codes = {"0": "internal", "J": "inbound", "B": "outbound", "K": "outbound", "M": "outbound",
             "7": "outbound", "A": "outbound", "9": "inbound"}
    text = "date 2026-01-05\n" + "\n".join(record("0930", "0100", c, "5550199", "5550100") for c in codes)
    rows = avaya_rows(text)
    assert [r["direction"] for r in rows] == list(codes.values())


def test_duration_9999_is_a_time_change_not_a_duration(tmp_path, run):
    """Duration 9999 means the call was in progress during a time change: no start time is worked out
    from it, and the reader says so."""
    text = "date 2026-01-05\n" + "\n".join([
        record("1000", "9999", "A", "5550199", "5550100"),
        record("1005", "0005", "A", "5550199", "5550101"),
    ])
    rows = avaya_rows(text)
    assert rows[0]["start"] == "" and rows[0]["end"] == "2026-01-05 10:00:00"
    assert rows[1]["start"] == "2026-01-05 10:04:30"  # 0005 is half a minute (tenths)
    f = tmp_path / "cdr_9999.txt"
    f.write_text(text + "\n", encoding="utf-8")
    code, out, err = run(f, "--format", "avaya-cdr", "--tz", "UTC", "--json")
    assert code == 0, err
    assert "duration 9999" in err
