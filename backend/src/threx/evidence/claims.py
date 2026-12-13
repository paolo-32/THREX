"""A claim to record as an assertion, and its early validation.

The database checks the same rules (domain-model.md invariants 1 to 3 and the
predicate registry). Checking them here first gives clear errors, and the database
stays the last guard. Entity types and entity status are checked only by the
database, because `evidence` must not read the entity tables.
"""

import math
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from threx.core.errors import InvalidInput
from threx.evidence.canonical import ensure_storable
from threx.evidence.models import Predicate

OriginType = Literal["import_rule", "analyst", "automated_inference", "ai_service"]
Precision = Literal["day", "month", "year"]

_DATE_TEXT = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")


@dataclass(frozen=True, slots=True)
class NewAssertion:
    """What to record. A relationship has an object entity, an attribute has a value."""

    subject_entity_id: UUID
    predicate: str
    status: Literal["proposed", "accepted"]
    confidence: float | Decimal
    origin_type: OriginType
    method: str
    object_entity_id: UUID | None = None
    object_value: Any = None
    valid_from: date | None = None
    valid_to: date | None = None
    valid_precision: Precision | None = None


def _check_json(value: object) -> None:
    if isinstance(value, str):
        ensure_storable(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidInput("number is not finite")
    elif isinstance(value, list):
        for item in value:
            _check_json(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise InvalidInput("value has a key that is not text")
            ensure_storable(key)
            _check_json(item)
    elif value is not None and not isinstance(value, bool | int):
        raise InvalidInput(f"unsupported value type: {type(value).__name__}")


def _matches_type(value: object, value_type: str) -> bool:
    if value_type == "string":
        return isinstance(value, str)
    if value_type == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if value_type == "boolean":
        return isinstance(value, bool)
    if value_type == "date":
        if not isinstance(value, str) or not _DATE_TEXT.match(value):
            return False
        try:
            date.fromisoformat(value)
        except ValueError:
            return False
        return True
    return value_type == "json"


def _confidence(value: object) -> Decimal:
    """Between 0 and 1 with at most three decimals, as the database stores it."""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise InvalidInput("confidence is not a number") from None
    if (
        not number.is_finite()
        or not 0 <= number <= 1
        or number != number.quantize(Decimal("0.001"))
    ):
        raise InvalidInput("confidence must be between 0 and 1 with at most 3 decimals")
    return number


def _aligned(bound: date, precision: str) -> bool:
    if precision == "day":
        return True
    return bound.day == 1 and (precision == "month" or bound.month == 1)


def _check_validity(new: NewAssertion) -> None:
    if new.valid_from is not None and new.valid_to is not None and new.valid_from >= new.valid_to:
        raise InvalidInput("valid_from must be before valid_to")
    if new.valid_precision is None:
        return
    if new.valid_from is None and new.valid_to is None:
        raise InvalidInput("a precision needs at least one validity bound")
    for bound in (new.valid_from, new.valid_to):
        if bound is not None and not _aligned(bound, new.valid_precision):
            raise InvalidInput("a bound must be the first day of its period")


def validate(new: NewAssertion, predicate: Predicate | None) -> tuple[Decimal, str | None]:
    """Check a new assertion against its predicate; return (confidence, value_type)."""
    if new.status not in ("proposed", "accepted"):
        raise InvalidInput("an assertion is created proposed or accepted")
    if not new.method.strip():
        raise InvalidInput("method is empty")
    confidence = _confidence(new.confidence)
    if predicate is None:
        raise InvalidInput("unknown predicate")
    if (new.object_entity_id is None) == (new.object_value is None):
        raise InvalidInput("give either an object entity or a value")

    value_type: str | None = None
    if predicate.kind == "relationship":
        if new.object_entity_id is None:
            raise InvalidInput("a relationship needs an object entity")
    else:
        if new.object_value is None:
            raise InvalidInput("an attribute needs a value")
        value_type = predicate.value_type
        if value_type is None or not _matches_type(new.object_value, value_type):
            raise InvalidInput(f"the value is not of type {value_type}")
        _check_json(new.object_value)
    _check_validity(new)
    return confidence, value_type
