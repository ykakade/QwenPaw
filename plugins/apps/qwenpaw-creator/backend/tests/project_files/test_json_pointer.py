# -*- coding: utf-8 -*-
"""RFC 6901 array-index handling across the Project pointer resolvers."""

from __future__ import annotations

import copy

import pytest

from services.project_files.edit_impact import _pointer_value
from services.project_files.json_pointer import (
    MISSING,
    JsonChange,
    JsonPointerError,
    apply_changes,
    parse_array_index,
    split_pointer,
    value_at,
)
from services.project_files.patch_ops import PatchOpError, apply_patch_ops
from services.run_review.text_review import _resolve_pointer

pytestmark = pytest.mark.unit

# Every spelling except "x", "" and "-" is accepted by int() or isdigit().
INVALID_INDEXES = (
    "-1",
    "-0",
    "+1",
    "01",
    "00",
    " 1",
    "1 ",
    "1\n",
    "1_0",
    "\uff11",  # fullwidth digit one
    "\u0661",  # Arabic-Indic digit one
    "\u00b2",  # superscript two: isdigit() is true, int() raises
    "-",
    "",
    "x",
)


def _document() -> dict:
    return {
        "items": [{"name": f"item-{index}"} for index in range(12)],
        "by_id": {"-1": "negative", "01": "padded"},
    }


@pytest.mark.parametrize(
    ("token", "expected"),
    [("0", 0), ("1", 1), ("10", 10), ("907", 907)],
)
def test_parse_array_index_accepts_canonical_indexes(token, expected) -> None:
    assert parse_array_index(token) == expected


@pytest.mark.parametrize("token", [*INVALID_INDEXES, "9" * 5000])
def test_parse_array_index_rejects_other_spellings(token) -> None:
    assert parse_array_index(token) is None


@pytest.mark.parametrize("token", INVALID_INDEXES)
def test_readers_treat_invalid_indexes_as_missing(token) -> None:
    document = _document()
    for pointer in (f"/items/{token}", f"/items/{token}/name"):
        assert value_at(document, pointer) is MISSING
        assert _pointer_value(document, split_pointer(pointer)) == (
            False,
            None,
        )
        assert _resolve_pointer(document, pointer) is None


@pytest.mark.parametrize("kind", ["create", "update", "delete"])
@pytest.mark.parametrize("token", INVALID_INDEXES)
def test_apply_changes_rejects_invalid_indexes(token, kind) -> None:
    document = _document()
    before = copy.deepcopy(document)
    leaf = "extra" if kind == "create" else "name"
    for pointer in (f"/items/{token}", f"/items/{token}/{leaf}"):
        with pytest.raises(JsonPointerError):
            apply_changes(document, [JsonChange(kind, pointer, None, "new")])
    assert document == before


@pytest.mark.parametrize("op", ["add", "replace", "remove"])
@pytest.mark.parametrize("token", INVALID_INDEXES)
def test_patch_ops_reject_invalid_indexes(token, op) -> None:
    document = _document()
    before = copy.deepcopy(document)
    pointers = [f"/items/{token}/name"]
    if not (op == "add" and token == "-"):  # "add /items/-" appends
        pointers.append(f"/items/{token}")
    for pointer in pointers:
        with pytest.raises(PatchOpError):
            apply_patch_ops(
                document,
                [{"op": op, "path": pointer, "value": "new"}],
            )
    assert document == before


def test_canonical_indexes_and_object_keys_still_resolve() -> None:
    document = _document()

    result = apply_changes(
        document,
        [
            JsonChange("update", "/items/10/name", "item-10", "renamed"),
            JsonChange("create", "/items/12", MISSING, {"name": "last"}),
            # Tokens that are invalid indexes remain ordinary object keys.
            JsonChange("update", "/by_id/-1", "negative", "changed"),
            JsonChange("delete", "/by_id/01", "padded", MISSING),
        ],
    )

    assert value_at(result, "/items/10/name") == "renamed"
    assert value_at(result, "/items/12/name") == "last"
    assert result["by_id"] == {"-1": "changed"}
    assert _resolve_pointer(result, "/items/0/name") == "item-0"
    assert _pointer_value(result, ("items", "11", "name")) == (
        True,
        "item-11",
    )


@pytest.mark.parametrize("pointer", ["/items/12/name", "/items/99/name"])
def test_out_of_range_parent_is_a_pointer_error(pointer) -> None:
    document = _document()
    assert value_at(document, pointer) is MISSING
    assert _resolve_pointer(document, pointer) is None
    with pytest.raises(JsonPointerError):
        apply_changes(
            document,
            [JsonChange("update", pointer, "old", "new")],
        )
