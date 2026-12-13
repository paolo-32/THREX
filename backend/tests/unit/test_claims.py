"""Early validation of a claim (domain-model.md invariants 1 to 3)."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from threx.core.errors import InvalidInput
from threx.evidence.claims import NewAssertion, validate
from threx.evidence.models import Predicate


def _predicate(kind: str, value_type: str | None = None) -> Predicate:
    return Predicate(
        name="p",
        kind=kind,
        subject_types=["company"],
        object_types=["company"] if kind == "relationship" else None,
        value_type=value_type,
        cardinality="single",
        is_identifier=False,
        description="t",
    )


def _new(**changes) -> NewAssertion:
    fields = {
        "subject_entity_id": uuid4(),
        "predicate": "p",
        "status": "accepted",
        "confidence": 0.95,
        "origin_type": "import_rule",
        "method": "test@1",
        "object_value": "Malta",
    }
    return NewAssertion(**{**fields, **changes})


STRING = _predicate("attribute", "string")
OWNS = _predicate("relationship")


def test_a_valid_attribute_returns_confidence_and_value_type():
    assert validate(_new(), STRING) == (Decimal("0.95"), "string")


def test_a_valid_relationship_has_no_value_type():
    assert validate(_new(object_value=None, object_entity_id=uuid4()), OWNS) == (
        Decimal("0.95"),
        None,
    )


@pytest.mark.parametrize("confidence", [0, 1, 0.001, 0.5, Decimal("0.950")])
def test_confidence_within_range_is_accepted(confidence):
    validate(_new(confidence=confidence), STRING)


@pytest.mark.parametrize("confidence", [-0.1, 1.1, 0.0001, 0.12345, float("nan"), "x", True])
def test_confidence_outside_what_the_database_stores_is_rejected(confidence):
    with pytest.raises(InvalidInput):
        validate(_new(confidence=confidence), STRING)


@pytest.mark.parametrize(
    ("changes", "predicate"),
    [
        ({"status": "rejected"}, STRING),
        ({"status": "disputed"}, STRING),
        ({"method": "  "}, STRING),
        ({}, None),  # unknown predicate
        ({"object_value": None}, STRING),  # attribute without a value
        ({"object_entity_id": uuid4()}, STRING),  # both an entity and a value
        ({"object_value": None, "object_entity_id": uuid4()}, STRING),  # entity for an attribute
        ({}, OWNS),  # value for a relationship
        ({"object_value": None}, OWNS),  # relationship without an object
    ],
)
def test_shape_errors_are_rejected(changes: dict, predicate):
    with pytest.raises(InvalidInput):
        validate(_new(**changes), predicate)


@pytest.mark.parametrize(
    ("value_type", "good", "bad"),
    [
        ("string", "x", 5),
        ("number", 1.5, "1.5"),
        ("number", 3, True),
        ("boolean", False, "false"),
        ("date", "2014-06-30", "30/06/2014"),
        ("date", "2014-02-28", "2014-02-31"),
        ("date", "2014-02-28", "20140228"),
        ("json", {"a": [1, None, "x"]}, {1: "x"}),
    ],
)
def test_the_value_must_match_the_predicate_type(value_type: str, good, bad):
    predicate = _predicate("attribute", value_type)

    validate(_new(object_value=good), predicate)
    with pytest.raises(InvalidInput):
        validate(_new(object_value=bad), predicate)


@pytest.mark.parametrize("value", ["a\x00b", float("inf")])
def test_values_the_database_cannot_store_are_rejected(value):
    for value_type in ("json", "number", "string"):
        predicate = _predicate("attribute", value_type)
        if value_type == "json" or (value_type == "string") == isinstance(value, str):
            with pytest.raises(InvalidInput):
                validate(_new(object_value=value), predicate)


@pytest.mark.parametrize(
    "changes",
    [
        {"valid_from": date(2015, 7, 1), "valid_to": date(2015, 7, 1)},
        {"valid_from": date(2016, 1, 1), "valid_to": date(2015, 1, 1)},
        {"valid_precision": "day"},  # a precision needs a bound
        {"valid_from": date(2014, 1, 15), "valid_precision": "month"},
        {"valid_from": date(2014, 2, 1), "valid_precision": "year"},
        {"valid_to": date(2014, 2, 1), "valid_precision": "year"},
    ],
)
def test_validity_errors_are_rejected(changes: dict):
    with pytest.raises(InvalidInput):
        validate(_new(**changes), STRING)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"valid_from": date(2014, 1, 15), "valid_precision": "day"},
        {"valid_from": date(2014, 3, 1), "valid_precision": "month"},
        {"valid_from": date(2014, 1, 1), "valid_precision": "year"},
        {"valid_from": date(2012, 9, 1), "valid_to": date(2015, 7, 1), "valid_precision": "month"},
        {"valid_to": date(2015, 7, 1)},
    ],
)
def test_valid_validity_is_accepted(changes: dict):
    validate(_new(**changes), STRING)
