"""Redacted view-model comparator on synthetic fixtures (OP1214).

Disconnected: no gateway, source, HA, device, network or real data. Every model
here is invented in this file.
"""

from __future__ import annotations

import copy
import pathlib
from collections.abc import Callable
from typing import Any

import pytest

from tests.model_compare import (
    CODES,
    MAX_DEPTH,
    MAX_INT,
    MAX_ISSUES,
    MAX_NODES,
    MAX_TEXT,
    compare_models,
)

SECRET = "s3cr3t-token-value"


def rows(count: int = 80) -> dict[str, Any]:
    return {
        "view": "home",
        "updated": 1.5,
        "stale": False,
        "rows": [
            {"id": f"r{n}", "label": f"Row {n}", "value": n, "on": n % 2 == 0}
            for n in range(count)
        ],
    }


def reordered(model: dict[str, Any]) -> dict[str, Any]:
    return {key: model[key] for key in reversed(list(model))}


# --- equal -----------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        None,
        True,
        0,
        -1.25,
        "",
        "text",
        [],
        {},
        [1, [2, [3]]],
        {"a": {"b": [None]}},
        rows(),
    ],
)
def test_equal_models_report_nothing(model: object) -> None:
    assert compare_models(model, copy.deepcopy(model)) == ()
    assert compare_models(model, model) == ()


def test_mapping_key_order_is_ignored() -> None:
    model = rows()
    other = reordered(copy.deepcopy(model))
    other["rows"] = [reordered(row) for row in other["rows"]]
    assert list(other) != list(model)
    assert compare_models(model, other) == ()


def test_signed_zero_is_equal() -> None:
    assert compare_models({"t": 0.0}, {"t": -0.0}) == ()


# --- seeded differences ------------------------------------------------------


@pytest.mark.parametrize(
    ("adapter", "candidate", "expected"),
    [
        ({"a": 1, "b": 2}, {"a": 1}, ("missing",)),
        ({"a": 1}, {"a": 1, "b": 2}, ("extra",)),
        ({"a": 1}, {"b": 1}, ("missing", "extra")),
        ({"a": True}, {"a": 1}, ("type",)),
        ({"a": 0}, {"a": False}, ("type",)),
        ({"a": 1}, {"a": 1.0}, ("type",)),
        ({"a": None}, {"a": 0}, ("type",)),
        ({"a": "1"}, {"a": 1}, ("type",)),
        ({"a": []}, {"a": {}}, ("type",)),
        ([], {}, ("type",)),
        ({"a": 1}, {"a": 2}, ("value",)),
        ({"a": "x"}, {"a": "y"}, ("value",)),
        ({"a": True}, {"a": False}, ("value",)),
        ([1, 2], [2, 1], ("value", "value")),
        ([1, 2, 3], [1], ("missing", "missing")),
        ([1], [1, 2, 3], ("extra", "extra")),
        ({"b": {"x": 1}, "a": [1]}, {"a": [2], "b": {"x": "1"}}, ("value", "type")),
    ],
)
def test_seeded_difference(
    adapter: object, candidate: object, expected: tuple[str, ...]
) -> None:
    assert compare_models(adapter, candidate) == expected


def test_seeded_differences_in_a_full_model() -> None:
    model = rows()
    other = copy.deepcopy(model)
    del other["rows"][3]["label"]
    other["rows"][10]["extra"] = 1
    other["rows"][20]["on"] = 1
    other["rows"][30]["value"] = 31
    other["rows"].append({"id": "new"})
    assert compare_models(model, other) == (
        "missing",
        "extra",
        "type",
        "value",
        "extra",
    )


def test_report_is_deterministic_and_order_insensitive() -> None:
    model = rows()
    other = copy.deepcopy(model)
    for row in other["rows"][:5]:
        row["value"] = "changed"
        del row["on"]
    first = compare_models(model, other)
    assert first == compare_models(reordered(model), reordered(other))
    assert first == compare_models(copy.deepcopy(model), copy.deepcopy(other))


# --- malformed input ---------------------------------------------------------


class SubDict(dict[str, Any]):
    pass


class SubStr(str):
    pass


@pytest.mark.parametrize(
    "bad",
    [
        float("nan"),
        float("inf"),
        -float("inf"),
        (1, 2),
        {1, 2},
        b"x",
        bytearray(b"x"),
        object(),
        1j,
        {1: "x"},
        {(1,): "x"},
        {None: 1},
        SubDict(a=1),
        SubStr("x"),
        {SubStr("k"): 1},
        [float("nan")],
        {"a": [{"b": object()}]},
    ],
)
def test_malformed_model_is_invalid_even_when_identical(bad: object) -> None:
    assert compare_models(bad, bad) == ("invalid",)
    assert compare_models({"m": bad}, {"m": 1}) == ("invalid",)
    assert compare_models(1, [bad]) == ("invalid",)


def test_cycles_are_invalid_even_when_identical() -> None:
    loop: list[object] = []
    loop.append(loop)
    node: dict[str, object] = {"a": {}}
    node["a"] = {"back": node}
    assert compare_models(loop, loop) == ("invalid",)
    assert compare_models(node, node) == ("invalid",)
    assert compare_models({"x": 1}, {"x": node}) == ("invalid",)


def test_shared_acyclic_substructure_is_valid() -> None:
    leaf = {"k": [1, 2]}
    assert (
        compare_models({"a": leaf, "b": leaf}, {"a": {"k": [1, 2]}, "b": {"k": [1, 2]}})
        == ()
    )


def test_invalid_and_limit_are_both_reported() -> None:
    assert compare_models(float("nan"), "x" * (MAX_TEXT + 1)) == ("invalid", "limit")


# --- bounds ------------------------------------------------------------------


def nested(depth: int) -> object:
    model: object = 1
    for _ in range(depth):
        model = [model]
    return model


def test_depth_limit() -> None:
    assert compare_models(nested(MAX_DEPTH), nested(MAX_DEPTH)) == ()
    assert compare_models(nested(MAX_DEPTH + 1), 1) == ("limit",)
    deep = nested(100_000)
    assert compare_models(deep, deep) == ("limit",)


def test_node_limit() -> None:
    assert compare_models(list(range(MAX_NODES - 1)), list(range(MAX_NODES - 1))) == ()
    assert compare_models(list(range(MAX_NODES)), []) == ("limit",)
    wide = {f"k{n}": None for n in range(MAX_NODES)}
    assert compare_models(wide, wide) == ("limit",)
    exploding: object = 1
    for _ in range(64):
        exploding = [exploding, exploding]
    assert compare_models(exploding, exploding) == ("limit",)


def test_text_and_int_limits() -> None:
    assert compare_models("x" * MAX_TEXT, "x" * MAX_TEXT) == ()
    assert compare_models("x" * (MAX_TEXT + 1), "") == ("limit",)
    assert compare_models({"k" * (MAX_TEXT + 1): 1}, {}) == ("limit",)
    assert compare_models(MAX_INT, -MAX_INT) == ("value",)
    assert compare_models(MAX_INT + 1, 0) == ("limit",)
    assert compare_models(0, -(10**5000)) == ("limit",)


def test_report_is_capped_with_a_trailing_limit() -> None:
    exact = compare_models(list(range(MAX_ISSUES)), [-1] * MAX_ISSUES)
    assert exact == ("value",) * MAX_ISSUES
    capped = compare_models(list(range(500)), [-1] * 500)
    assert capped == ("value",) * (MAX_ISSUES - 1) + ("limit",)
    assert compare_models([], list(range(500)))[-1] == "limit"


# --- hostile objects, mutation, redaction -------------------------------------


class Hostile(dict[str, Any]):
    def __getattribute__(self, name: str) -> Any:
        raise RuntimeError(SECRET)

    def __iter__(self) -> Any:
        raise RuntimeError(SECRET)

    def __len__(self) -> int:
        raise RuntimeError(SECRET)

    def __eq__(self, other: object) -> bool:
        raise RuntimeError(SECRET)

    __hash__ = None


class HostileKey(str):
    def __hash__(self) -> int:
        raise RuntimeError(SECRET)

    def __eq__(self, other: object) -> bool:
        raise RuntimeError(SECRET)

    def __lt__(self, other: object) -> bool:
        raise RuntimeError(SECRET)


class HostileList(list[Any]):
    def __iter__(self) -> Any:
        raise RuntimeError(SECRET)

    def __len__(self) -> int:
        raise RuntimeError(SECRET)


class HostileFloat(float):
    def __ne__(self, other: object) -> bool:
        raise RuntimeError(SECRET)


@pytest.mark.parametrize(
    "make",
    [
        Hostile,
        lambda: HostileKey("k"),
        lambda: HostileList([1]),
        lambda: HostileFloat(1.0),
    ],
    ids=["dict", "str", "list", "float"],
)
def test_hostile_objects_run_no_code(make: Callable[[], object]) -> None:
    hostile = make()
    assert compare_models(hostile, hostile) == ("invalid",)
    assert compare_models({"a": [hostile]}, {"a": [1]}) == ("invalid",)


def test_inputs_are_not_mutated() -> None:
    model = rows(5)
    other = reordered(copy.deepcopy(model))
    other["rows"][1]["label"] = SECRET
    snapshot = copy.deepcopy((model, other))
    orders = (list(model), list(other))
    compare_models(model, other)
    assert (model, other) == snapshot
    assert (list(model), list(other)) == orders


def test_report_never_discloses_keys_values_or_errors() -> None:
    cases: list[tuple[object, object]] = [
        ({SECRET: SECRET}, {}),
        ({}, {SECRET: [SECRET]}),
        ({"k": SECRET}, {"k": SECRET + "!"}),
        ({"k": SECRET}, {"k": 1}),
        ({"k": Hostile()}, {"k": SECRET}),
        ([SECRET] * 40, [SECRET + "?"] * 40),
        ({SECRET: float("nan")}, {SECRET: 1}),
    ]
    for adapter, candidate in cases:
        report = compare_models(adapter, candidate)
        assert report
        assert len(report) <= MAX_ISSUES
        assert set(report) <= set(CODES)
        assert SECRET not in repr(report)


# --- not a runtime dependency --------------------------------------------------


def test_runtime_never_imports_the_comparator() -> None:
    runtime = pathlib.Path(__file__).resolve().parents[1] / "panel_gateway"
    sources = list(runtime.rglob("*.py"))
    assert sources
    assert not [path for path in sources if "model_compare" in path.read_text()]
