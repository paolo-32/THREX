"""Typed locators (domain-model.md section 6)."""

import pytest

from locator_cases import CASES
from threx.core.errors import InvalidInput
from threx.evidence.locators import validate_locator


@pytest.mark.parametrize(("locator", "valid"), CASES, ids=[str(c[0]) for c in CASES])
def test_validate_locator(locator: object, valid: bool):
    if valid:
        assert validate_locator(locator) == locator  # type: ignore[arg-type]
    else:
        with pytest.raises(InvalidInput):
            validate_locator(locator)  # type: ignore[arg-type]


def test_a_valid_locator_comes_back_as_a_copy():
    original = {"type": "csv_row", "row": 2}

    copy = validate_locator(original)
    copy["row"] = 99

    assert original == {"type": "csv_row", "row": 2}


@pytest.mark.parametrize(
    "locator",
    [
        {"type": "csv_row", "row": 2**63},
        {"type": "text_span", "start": 0, "end": 2**63},
        {"type": "csv_row", "row": 1, "column": "a\x00b"},
        {"type": "json_path", "path": "$.\ud800"},
    ],
    ids=["huge row", "huge end", "NUL", "surrogate"],
)
def test_values_the_database_cannot_store_are_rejected(locator: dict):
    with pytest.raises(InvalidInput):
        validate_locator(locator)


def test_non_text_keys_are_rejected():
    with pytest.raises(InvalidInput):
        validate_locator({"type": "record", 1: "x"})  # type: ignore[dict-item]
