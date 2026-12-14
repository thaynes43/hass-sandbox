"""Offline comparisons on trusted, finite synthetic fixtures only (OP1215).

Run the serving adapter first. Return its model unchanged even if the candidate
fails. A separate copy of the same input goes to each source. These functions
must be pure. Copying inputs does not isolate code or fence external writes.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy

from tests.model_compare import compare_models


class AdapterFailure(RuntimeError):
    """There is no baseline and the candidate was never called."""


def shadow_check[Fixture, Model](
    fixture: Fixture,
    adapter: Callable[[Fixture], Model],
    candidate: Callable[[Fixture], object],
) -> tuple[Model, tuple[str, ...]]:
    """Stop on adapter failure. A candidate cannot supply the served model."""
    try:
        served = adapter(deepcopy(fixture))
    except Exception:  # noqa: BLE001 - strip arbitrary adapter error text
        raise AdapterFailure("adapter_error") from None
    try:
        alternative = candidate(deepcopy(fixture))
    except Exception:  # noqa: BLE001 - do not expose the failed candidate or its error text
        return served, ("candidate_error",)
    return served, compare_models(served, alternative)
