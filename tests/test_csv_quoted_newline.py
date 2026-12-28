"""A quoted CSV field may hold a line break; it must stay one field, and later rows must still line up (#33 follow-up).
Made-up data only."""
import io

from callmagpie.readers import read_rows


def test_quoted_line_break_stays_in_its_field():
    text = 'a,b,c\n1,"line one\nline two",3\n4,5,6\n'
    rows = list(read_rows(io.StringIO(text), "generic"))
    assert rows[0][1] == {"a": "1", "b": "line one\nline two", "c": "3"}
    assert rows[1][1] == {"a": "4", "b": "5", "c": "6"}

