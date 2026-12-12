"""Canonical form and content hash of a record (ingestion-contract.md section 4).

Today a record is flat: its values are strings, numbers, booleans or null. Nested
values (objects and lists) are rejected while `ALLOW_NESTED` is False. The recursive
rules below are already in place and tested, so accepting them later means turning
the switch on after settling the open points in `docs/open-questions.md`.
"""

import hashlib
import json
import math
import unicodedata
from collections.abc import Mapping

from threx.core.errors import InvalidInput

type Value = str | int | float | bool | dict[str, Value] | list[Value] | None

# Switch for nested values. Flat records hash the same either way (a test pins this).
ALLOW_NESTED = False


def ensure_storable(value: str) -> None:
    """PostgreSQL cannot store NUL or lone surrogates."""
    if any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in value):
        raise InvalidInput("text contains a character that cannot be stored")


def canonical_string(value: str) -> str:
    """NFC-normalize and trim."""
    ensure_storable(value)
    return unicodedata.normalize("NFC", value).strip()


def _canonical_value(value: object) -> Value:
    """Strings are normalized, numbers checked, containers handled recursively."""
    if isinstance(value, str):
        return canonical_string(value) or None
    if value is None or isinstance(value, int):  # bool is an int
        return value
    if isinstance(value, float):
        # PostgreSQL rewrites these, so the stored row would no longer match its hash.
        rewritten = abs(value) >= 1e16 or (value == 0 and math.copysign(1, value) < 0)
        if not math.isfinite(value) or rewritten:
            raise InvalidInput("number cannot be stored exactly")
        return value
    if isinstance(value, Mapping | list):
        if not ALLOW_NESTED:
            raise InvalidInput("nested values are not supported yet")
        if isinstance(value, list):
            return [_canonical_value(item) for item in value]
        return canonical_payload(value)
    raise InvalidInput(f"unsupported value type: {type(value).__name__}")


def canonical_payload(payload: Mapping[str, object]) -> dict[str, Value]:
    result: dict[str, Value] = {}
    for key, value in payload.items():
        name = canonical_string(key)
        if not name:
            raise InvalidInput("a key is empty")
        if name in result:
            raise InvalidInput("two keys are equal after normalization")
        result[name] = _canonical_value(value)
    return result


def content_hash(canonical: Mapping[str, Value]) -> str:
    """SHA-256 of the compact JSON form of an already canonical payload."""
    serialized = json.dumps(
        canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
