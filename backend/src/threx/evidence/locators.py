"""Typed evidence locators (domain-model.md section 6).

These rules mirror `threx_valid_locator` in 001_baseline.sql, so a bad locator is
rejected early with a clear error. The database stays the last guard, and a test
checks that both agree. A new locator type is added in the domain model first.
"""

from collections.abc import Mapping
from typing import Any

from threx.core.errors import InvalidInput
from threx.evidence.canonical import ensure_storable

_MAX_INT = 2**63 - 1

# type -> (required fields, optional fields)
_FIELDS: dict[str, tuple[set[str], set[str]]] = {
    "record": (set(), set()),
    "csv_row": ({"row"}, {"column"}),
    "json_path": ({"path"}, set()),
    "text_span": ({"start", "end"}, {"page"}),
}


def _int(value: object, name: str, minimum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidInput(f"locator {name} must be a whole number")
    if not minimum <= value <= _MAX_INT:
        raise InvalidInput(f"locator {name} is out of range")
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise InvalidInput(f"locator {name} must be text")
    ensure_storable(value)
    return value


def validate_locator(locator: Mapping[str, Any]) -> dict[str, Any]:
    """Return a clean copy of a valid locator, or raise `InvalidInput`."""
    if not isinstance(locator, Mapping) or not all(isinstance(key, str) for key in locator):
        raise InvalidInput("locator must be an object")
    kind = locator.get("type")
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise InvalidInput("unknown locator type")
    required, optional = _FIELDS[kind]
    fields = set(locator) - {"type"}
    if not required <= fields or fields - required - optional:
        raise InvalidInput(f"locator fields do not fit type {kind}")

    result: dict[str, Any] = {"type": kind}
    if kind == "csv_row":
        result["row"] = _int(locator["row"], "row", 1)
        if "column" in locator:
            result["column"] = _text(locator["column"], "column")
    elif kind == "json_path":
        result["path"] = _text(locator["path"], "path")
        if not result["path"].startswith("$"):
            raise InvalidInput("locator path must start with $")
    elif kind == "text_span":
        result["start"] = _int(locator["start"], "start", 0)
        result["end"] = _int(locator["end"], "end", 0)
        if result["start"] >= result["end"]:
            raise InvalidInput("locator start must be before end")
        if "page" in locator:
            result["page"] = _int(locator["page"], "page", 1)
    return result
