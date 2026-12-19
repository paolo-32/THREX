"""CSV parsing for the MVP connector (ingestion-contract.md section 3).

Pure: bytes in, records and row failures out, no database. A problem with the file as a
whole raises `CsvFileError` and nothing is read from it. A problem with one row is returned
in `failures` and never blocks the other rows. The whole file is parsed before the caller
writes anything, so a bad file writes no observation.

Cell values are returned as read. Normalizing them is the job of `evidence`, which owns the
canonical form (ADR-018); this module only normalizes header names and the id cell, with
the same function, to find the id column and compare ids.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final

from threx.evidence.canonical import canonical_string
from threx.ingestion.runs import FailureCode

_ISO_DATE: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SHOWN: Final = 40


class CsvFileError(Exception):
    """The file as a whole cannot be read. The message says why; it goes to `stats.note`."""


@dataclass(frozen=True, slots=True)
class CsvRecord:
    row: int  # 1-based ordinal of the data row, header and empty lines not counted
    external_id: str  # the id cell, canonical
    payload: dict[str, str]  # canonical header name -> cell, as read
    source_event_time: datetime | None  # midnight UTC of the event-time cell, if any


@dataclass(frozen=True, slots=True)
class RowFailure:
    row: int
    external_id: str | None  # None when the row's cells cannot be trusted
    code: FailureCode
    message: str


@dataclass(frozen=True, slots=True)
class ParsedCsv:
    records: list[CsvRecord]
    failures: list[RowFailure]

    @property
    def rows(self) -> int:
        return len(self.records) + len(self.failures)


def _shown(value: str) -> str:
    """A cell or name quoted for a message, cut so that a huge cell cannot flood the stats."""
    return repr(value[:_SHOWN] + "..." if len(value) > _SHOWN else value)


def _decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CsvFileError("the file is not valid UTF-8") from exc
    text = text.removeprefix("\ufeff")
    # UTF-16 without a byte order mark decodes as UTF-8 with a NUL between the letters.
    if "\x00" in text:
        raise CsvFileError("the file contains NUL characters, so it is not UTF-8 text")
    return text


def _read_rows(text: str) -> list[list[str]]:
    """Every non-empty line as a list of cells; strict quoting, `newline=""` keeps embedded ones."""
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows: list[list[str]] = []
    try:
        for cells in reader:
            if cells:  # a completely empty line comes back as []
                rows.append(cells)
    except csv.Error as exc:
        raise CsvFileError(f"malformed CSV near line {reader.line_num}: {exc}") from exc
    return rows


def _header(
    cells: list[str], id_column: str, event_time_column: str | None
) -> tuple[list[str], str, str | None]:
    names = [canonical_string(cell) for cell in cells]
    if "" in names:
        raise CsvFileError("a header name is empty")
    repeated = [name for name in dict.fromkeys(names) if names.count(name) > 1]
    if repeated:
        raise CsvFileError(f"duplicate header name: {_shown(repeated[0])}")
    id_name = canonical_string(id_column)
    if id_name not in names:
        raise CsvFileError(f"the id column {_shown(id_name)} is missing")
    time_name = None if event_time_column is None else canonical_string(event_time_column)
    if time_name is not None and time_name not in names:
        raise CsvFileError(f"the event time column {_shown(time_name)} is missing")
    return names, id_name, time_name


def _event_time(cell: str) -> datetime | None:
    """Midnight UTC of a `YYYY-MM-DD` cell; an empty cell is None; anything else raises."""
    value = canonical_string(cell)
    if not value:
        return None
    if not _ISO_DATE.fullmatch(value):
        raise ValueError(value)
    day = date.fromisoformat(value)
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def parse_csv(data: bytes, *, id_column: str, event_time_column: str | None = None) -> ParsedCsv:
    """Parse a CSV file into records and per-row failures (contract section 3)."""
    rows = _read_rows(_decode(data))
    if not rows:
        raise CsvFileError("the file has no header line")
    names, id_name, time_name = _header(rows[0], id_column, event_time_column)

    records: list[CsvRecord] = []
    failures: list[RowFailure] = []
    claimed: dict[str, int] = {}  # external id -> the row that claimed it first

    for number, cells in enumerate(rows[1:], start=1):
        if len(cells) != len(names):
            message = f"expected {len(names)} cells, found {len(cells)}"
            failures.append(RowFailure(number, None, "wrong_cell_count", message))
            continue
        payload = dict(zip(names, cells, strict=True))
        external_id = canonical_string(payload[id_name])
        if not external_id:
            message = f"the id column {_shown(id_name)} is empty"
            failures.append(RowFailure(number, None, "empty_external_id", message))
            continue
        if external_id in claimed:
            message = (
                f"external id {_shown(external_id)} already seen in row {claimed[external_id]}"
            )
            failures.append(RowFailure(number, external_id, "duplicate_external_id", message))
            continue
        claimed[external_id] = number  # claimed even if the row fails below: the first wins
        event_time = None
        if time_name is not None:
            try:
                event_time = _event_time(payload[time_name])
            except ValueError:
                message = f"{_shown(payload[time_name])} is not a date in YYYY-MM-DD form"
                failures.append(RowFailure(number, external_id, "bad_event_time", message))
                continue
        records.append(CsvRecord(number, external_id, payload, event_time))

    return ParsedCsv(records, failures)
