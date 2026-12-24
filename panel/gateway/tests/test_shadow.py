"""Exercise the serving movie adapter against an independent fixture source."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import load_policy, project_view
from tests.shadow import AdapterFailure, shadow_check
from tests.test_connected import _item, binding

PUBLISHER = "sensor.media_dashboard_status"
Fixture = dict[str, list[dict[str, Any]]]


def catalog() -> Fixture:
    return {"in_theaters": [
        {"title": "Paper Birds", "year": 2026, "runtime_min": 96},
        {"title": "Hidden Row", "hidden": True},
        {"title": "Red Sand", "year": 2025, "runtime_min": 80},
    ], "coming_soon": []}


def adapter(categories: Fixture) -> dict[str, Any]:
    data = binding()
    data["views"]["home"] = [_item("listing", PUBLISHER, "movies")]
    policy = load_policy(data)
    assert not policy.actions and not policy.allowed_calls
    model = project_view(
        policy, "home", {PUBLISHER: "ok"}, {PUBLISHER: {"categories": categories}},
    )
    return {"rows": model["listing"]["movieRows"], "reported": model["listing"]["movieCategories"]}


def example(categories: Fixture) -> dict[str, Any]:
    # Only this fixture's fields and ordering. No provider or movie port.
    return {
        "reported": list(categories),
        "rows": [
            {
                "title": row["title"], "category": shelf, "year": str(row["year"]), "runtime": str(row["runtime_min"]),
                "details": {"lines": [f"{row['runtime_min'] // 60}h {row['runtime_min'] % 60}m", str(row["year"])]},
            }
            for shelf, entries in categories.items()
            for row in entries if not row.get("hidden")
        ],
    }


def test_matching_sources_serve_only_projected_rows() -> None:
    served, issues = shadow_check(catalog(), adapter, example)
    assert issues == ()
    assert [row["title"] for row in served["rows"]] == ["Paper Birds", "Red Sand"]
    assert served["reported"] == ["in_theaters", "coming_soon"]


def test_candidate_cannot_change_input_or_served_model() -> None:
    original = catalog()

    def drift(categories: Fixture) -> object:
        categories["in_theaters"][0]["title"] = "Changed"
        return example(categories)

    served, issues = shadow_check(original, adapter, drift)
    assert original == catalog()
    assert served == adapter(catalog())
    assert issues == ("value",)


def test_candidate_failure_or_unavailability_never_replaces_adapter() -> None:
    def failed(categories: Fixture) -> object:
        raise RuntimeError("Do not include exception text")

    served, issues = shadow_check(catalog(), adapter, failed)
    assert served == adapter(catalog())
    assert issues == ("candidate_error",)
    served, issues = shadow_check(catalog(), adapter, lambda _: None)
    assert served == adapter(catalog())
    assert issues == ("type",)


def test_adapter_failure_does_not_enable_candidate() -> None:
    def failed(categories: Fixture) -> object:
        raise RuntimeError("fixture internals")

    with pytest.raises(AdapterFailure, match="^adapter_error$") as failure:
        shadow_check(catalog(), failed, lambda _: pytest.fail("candidate ran"))
    assert failure.value.__suppress_context__
