"""CSV parsing rules (ingestion-contract.md sections 3 and 8). No database."""

import unicodedata
from datetime import UTC, datetime

import pytest

from threx.ingestion.csv_reader import CsvFileError, parse_csv


def _parse(text: str | bytes, id_column="id", event_time_column=None):
    data = text.encode("utf-8") if isinstance(text, str) else text
    return parse_csv(data, id_column=id_column, event_time_column=event_time_column)


def _failures(parsed):
    return [(f.row, f.external_id, f.code) for f in parsed.failures]


# --- the file as a whole -------------------------------------------------------


def test_a_clean_file_gives_records_in_order_with_row_numbers():
    parsed = _parse("id,name\nA1,Acme\nB2,Beta\n")
    assert [(r.row, r.external_id) for r in parsed.records] == [(1, "A1"), (2, "B2")]
    assert parsed.records[0].payload == {"id": "A1", "name": "Acme"}
    assert (parsed.failures, parsed.rows) == ([], 2)


def test_a_header_only_file_is_valid_and_empty():
    parsed = _parse("id,name\n")
    assert (parsed.records, parsed.failures, parsed.rows) == ([], [], 0)


def test_a_leading_byte_order_mark_is_stripped():
    parsed = _parse(b"\xef\xbb\xbfid,name\nA1,Acme\n")
    assert parsed.records[0].payload == {"id": "A1", "name": "Acme"}


@pytest.mark.parametrize(
    "data",
    [
        b"id,name\nA1,Caf\xe9\n",  # Latin-1
        "id,name\nA1,Acme\n".encode("utf-16"),  # UTF-16 with a byte order mark
        "id,name\nA1,Acme\n".encode("utf-16-le"),  # UTF-16 without one: NUL between letters
        b"id,name\nA1,Ac\x00me\n",
    ],
)
def test_another_encoding_fails_the_file(data):
    with pytest.raises(CsvFileError):
        _parse(data)


def test_an_empty_file_or_only_empty_lines_has_no_header():
    for text in ("", "\n\n", "\r\n"):
        with pytest.raises(CsvFileError, match="no header"):
            _parse(text)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("id,id\nA1,A1\n", "duplicate header"),
        ("id, id \nA1,A1\n", "duplicate header"),  # equal after trimming
        ("id,name,\nA1,Acme,\n", "empty"),
        ("id,,name\nA1,,Acme\n", "empty"),
        ("code,name\nA1,Acme\n", "id column"),
    ],
)
def test_a_bad_header_fails_the_file(text, message):
    with pytest.raises(CsvFileError, match=message):
        _parse(text)


def test_header_names_are_trimmed_and_nfc_normalized_before_matching():
    decomposed = unicodedata.normalize("NFD", "identité")
    precomposed = unicodedata.normalize("NFC", "identité")
    parsed = _parse(f" {decomposed} ,name\nA1,Acme\n", id_column=precomposed)
    assert list(parsed.records[0].payload) == [precomposed, "name"]


def test_malformed_quoting_fails_the_file():
    for text in ('id,name\nA1,"Acme\n', 'id,name\nA1,"Acme"x\nB2,Beta\n'):
        with pytest.raises(CsvFileError, match="malformed"):
            _parse(text)


def test_a_named_event_time_column_must_exist():
    with pytest.raises(CsvFileError, match="event time column"):
        _parse("id,name\nA1,Acme\n", event_time_column="po_date")


# --- quoting and row numbers ---------------------------------------------------


def test_quoted_cells_may_hold_commas_quotes_and_line_breaks():
    parsed = _parse('id,note\r\nA1,"one, two"\r\nB2,"say ""hi"""\r\nC3,"line1\nline2"\r\nD4,x\r\n')
    assert [r.payload["note"] for r in parsed.records] == [
        "one, two",
        'say "hi"',
        "line1\nline2",
        "x",
    ]
    assert [r.row for r in parsed.records] == [1, 2, 3, 4]  # a two-line cell is one row


def test_cells_are_returned_as_read_but_the_id_is_canonical():
    parsed = _parse("id,name\n A1 , Acme \n")
    record = parsed.records[0]
    assert (record.external_id, record.payload["name"]) == ("A1", " Acme ")
    assert record.payload["id"] == " A1 "


def test_empty_lines_are_skipped_and_do_not_shift_row_numbers():
    parsed = _parse("\nid,name\n\nA1,Acme\n\n\nB2,Beta\n\n")
    assert [(r.row, r.external_id) for r in parsed.records] == [(1, "A1"), (2, "B2")]


def test_a_line_with_only_spaces_is_a_row_not_an_empty_line():
    parsed = _parse("id,name\nA1,Acme\n   \nB2,Beta\n")
    assert _failures(parsed) == [(2, None, "wrong_cell_count")]
    assert [r.row for r in parsed.records] == [1, 3]


# --- rows ----------------------------------------------------------------------


def test_a_wrong_cell_count_fails_only_that_row():
    parsed = _parse("id,name\nA1,Acme\nB2\nC3,Gamma,extra\nD4,Delta\n")
    assert _failures(parsed) == [(2, None, "wrong_cell_count"), (3, None, "wrong_cell_count")]
    assert [r.external_id for r in parsed.records] == ["A1", "D4"]
    assert parsed.failures[0].message == "expected 2 cells, found 1"


def test_an_empty_id_fails_the_row():
    parsed = _parse("id,name\n,Acme\n   ,Beta\nC3,Gamma\n")
    assert _failures(parsed) == [(1, None, "empty_external_id"), (2, None, "empty_external_id")]
    assert [r.external_id for r in parsed.records] == ["C3"]


def test_the_first_row_with_an_id_wins_and_a_later_one_fails():
    parsed = _parse("id,name\nA1,first\nB2,Beta\nA1,second\n")
    assert [(r.row, r.payload["name"]) for r in parsed.records] == [(1, "first"), (2, "Beta")]
    assert _failures(parsed) == [(3, "A1", "duplicate_external_id")]
    assert "row 1" in parsed.failures[0].message


def test_ids_are_compared_after_normalization():
    decomposed = unicodedata.normalize("NFD", "É1")
    parsed = _parse(f"id,name\nÉ1,first\n {decomposed} ,second\n")
    assert _failures(parsed) == [(2, "É1", "duplicate_external_id")]


def test_a_row_with_the_wrong_cell_count_does_not_claim_its_id():
    parsed = _parse("id,name\nA1\nA1,Acme\n")
    assert _failures(parsed) == [(1, None, "wrong_cell_count")]
    assert [r.external_id for r in parsed.records] == ["A1"]


def test_a_row_that_fails_on_its_date_still_claims_its_id():
    parsed = _parse("id,d\nA1,nope\nA1,2026-01-05\n", event_time_column="d")
    assert _failures(parsed) == [(1, "A1", "bad_event_time"), (2, "A1", "duplicate_external_id")]
    assert parsed.records == []


def test_the_failure_checked_first_is_the_one_reported():
    parsed = _parse("id,d\n,nope\nA1,2026-01-05\nA1,nope\n", event_time_column="d")
    assert [f.code for f in parsed.failures] == ["empty_external_id", "duplicate_external_id"]


def test_a_long_cell_is_cut_in_the_message():
    parsed = _parse(f"id,d\nA1,{'9' * 500}\n", event_time_column="d")
    assert len(parsed.failures[0].message) < 120


# --- event time ----------------------------------------------------------------


def test_the_event_time_is_midnight_utc_of_the_date():
    parsed = _parse("id,d\nA1,2026-01-05\nB2, 2026-12-31 \n", event_time_column="d")
    assert parsed.records[0].source_event_time == datetime(2026, 1, 5, tzinfo=UTC)
    assert parsed.records[1].source_event_time == datetime(2026, 12, 31, tzinfo=UTC)


def test_an_empty_cell_or_no_column_leaves_the_event_time_null():
    with_column = _parse("id,d\nA1,\nB2,  \n", event_time_column="d")
    assert [r.source_event_time for r in with_column.records] == [None, None]
    without = _parse("id,d\nA1,2026-01-05\n")
    assert without.records[0].source_event_time is None


@pytest.mark.parametrize(
    "cell",
    [
        "2026-13-01",
        "2026-02-30",
        "2026-1-5",
        "20260105",
        "05/01/2026",
        "2026-01-05T10:00:00Z",
        "2026-W01-1",
        "\uff12\uff10\uff12\uff16-01-05",  # full-width digits
        "soon",
    ],
)
def test_only_a_yyyy_mm_dd_date_is_accepted(cell):
    parsed = _parse(f"id,d\nA1,{cell}\nB2,2026-01-05\n", event_time_column="d")
    assert _failures(parsed) == [(1, "A1", "bad_event_time")]
    assert [r.external_id for r in parsed.records] == ["B2"]
