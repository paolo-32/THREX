"""Canonical form and hash (ingestion-contract.md sections 4 and 8)."""

import hashlib

import pytest

from threx.core.errors import InvalidInput
from threx.evidence.canonical import canonical_payload, content_hash


def _hash(payload: dict) -> str:
    return content_hash(canonical_payload(payload))


def test_hash_is_sha256_of_compact_sorted_unescaped_json():
    expected = hashlib.sha256('{"a":1,"b":"é","c":null}'.encode()).hexdigest()

    assert _hash({"c": "", "b": "é", "a": 1}) == expected


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ({"a": "1", "b": "2"}, {"b": "2", "a": "1"}),
        ({"name": " Acme "}, {"name": "Acme"}),
        ({" name ": "Acme"}, {"name": "Acme"}),
        ({"name": ""}, {"name": None}),
        ({"name": "   "}, {"name": None}),
        ({"name": "Café"}, {"name": "Café"}),
    ],
    ids=["key order", "value spaces", "key spaces", "empty", "blank", "NFC"],
)
def test_equivalent_records_hash_the_same(one: dict, other: dict):
    assert _hash(one) == _hash(other)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ({"name": "Acme"}, {"name": "ACME"}),
        ({"n": 1}, {"n": 1.0}),
        ({"n": 1}, {"n": "1"}),
        ({"n": 1}, {"n": True}),
        ({"a": "x"}, {"a": "x", "b": None}),
    ],
    ids=["case", "int/float", "number/string", "number/bool", "added column"],
)
def test_real_differences_change_the_hash(one: dict, other: dict):
    assert _hash(one) != _hash(other)


@pytest.mark.parametrize(
    "payload",
    [
        {"": "x"},
        {"a": 1, " a ": 2},
        {"a": {"nested": 1}},
        {"a": [1]},
        {"a": float("nan")},
        {"a": float("inf")},
        {"a": 1e20},
        {"a": -0.0},
        {"a": "nul\x00"},
        {"a": "\ud800"},
    ],
)
def test_unsupported_input_is_rejected(payload: dict):
    with pytest.raises(InvalidInput):
        canonical_payload(payload)
