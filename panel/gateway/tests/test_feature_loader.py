"""The OP1028 feature template, its explicit loader and a seeded shadow mismatch."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.feature_loader import (
    FIXTURE_NAMES,
    TEMPLATE_ID,
    FeatureError,
    load_feature,
    valid_model,
)
from tests.shadow import shadow_check

TEMPLATE = Path(__file__).resolve().parents[2] / "features" / "_template"
READY = {"status": "ready", "count": 3}
UNAVAILABLE = {"status": "unavailable", "count": None}
ERROR = {"status": "error", "count": None}


def fixture(name: str) -> object:
    return json.loads((TEMPLATE / "fixtures" / f"{name}.json").read_text())


def generate(tmp_path: Path, slug: str) -> Path:
    """Stand-in for the coordinator's generator: copy and substitute only the id."""
    target = tmp_path / slug
    shutil.copytree(TEMPLATE, target)
    manifest = target / "manifest.json"
    text = manifest.read_text()
    assert text.count(f'"{TEMPLATE_ID}"') == 1
    manifest.write_text(text.replace(f'"{TEMPLATE_ID}"', json.dumps(slug)))
    return target


def edit_manifest(path: Path, change: Callable[[dict[str, Any]], None]) -> None:
    manifest = path / "manifest.json"
    data = json.loads(manifest.read_text())
    change(data)
    manifest.write_text(json.dumps(data))


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    return generate(tmp_path, "pantry_count")


# Template and generated copy.


@pytest.mark.parametrize(
    ("name", "adapter", "native"),
    [
        ("ready", READY, READY),
        ("unavailable", UNAVAILABLE, UNAVAILABLE),
        ("error", ERROR, ERROR),
        ("mismatch", {"status": "ready", "count": 4}, READY),
    ],
)
def test_template_fixtures_in_both_modes(name: str, adapter: object, native: object) -> None:
    feature = load_feature(TEMPLATE)
    assert feature(fixture(name), "adapter") == adapter
    assert feature(fixture(name), "native") == native


def test_generated_copy_loads_and_matches_the_template(copy: Path) -> None:
    template, generated = load_feature(TEMPLATE), load_feature(copy)
    for name in (Path(n).stem for n in FIXTURE_NAMES):
        for mode in ("adapter", "native"):
            assert generated(fixture(name), mode) == template(fixture(name), mode)


def test_loading_writes_nothing_into_the_feature(copy: Path) -> None:
    before = sorted(p.relative_to(copy) for p in copy.rglob("*"))
    load_feature(copy)
    assert sorted(p.relative_to(copy) for p in copy.rglob("*")) == before


# Modes and source behaviour.


@pytest.mark.parametrize("mode", ["Adapter", "", "fixture", None, 1, b"native"])
def test_unknown_mode_raises(mode: Any) -> None:
    feature = load_feature(TEMPLATE)
    with pytest.raises(ValueError, match="unknown mode"):
        feature({"state": "3"}, mode)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"state": "0"}, {"status": "ready", "count": 0}),
        ({"state": "99"}, {"status": "ready", "count": 99}),
        ({}, UNAVAILABLE),
        ({"state": None}, UNAVAILABLE),
        ({"state": "100"}, ERROR),
        ({"state": "03"}, ERROR),
        ({"state": "-1"}, ERROR),
        ({"state": " 3"}, ERROR),
        ({"state": "3\n"}, ERROR),
        ({"state": "3.0"}, ERROR),
        ({"state": "٣"}, ERROR),
        ({"state": ""}, ERROR),
        ({"state": 3}, ERROR),
        ({"state": True}, ERROR),
        ({"items": "ignored", "state": "5"}, {"status": "ready", "count": 5}),
        ([], ERROR),
        (None, ERROR),
    ],
)
def test_adapter_reads_only_a_canonical_state(data: object, expected: object) -> None:
    assert load_feature(TEMPLATE)(data, "adapter") == expected


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"items": []}, {"status": "ready", "count": 0}),
        ({"items": list(range(1, 100))}, {"status": "ready", "count": 99}),
        ({}, UNAVAILABLE),
        ({"items": None}, UNAVAILABLE),
        ({"items": list(range(1, 101))}, ERROR),
        ({"items": [0]}, ERROR),
        ({"items": [-2]}, ERROR),
        ({"items": [True]}, ERROR),
        ({"items": [1.0]}, ERROR),
        ({"items": ["1"]}, ERROR),
        ({"items": [None]}, ERROR),
        ({"items": (1, 2)}, ERROR),
        ({"items": {"1": 1}}, ERROR),
        ({"items": 3}, ERROR),
        ({"state": "bad", "items": [7]}, {"status": "ready", "count": 1}),
    ],
)
def test_native_counts_only_positive_integer_ids(data: object, expected: object) -> None:
    assert load_feature(TEMPLATE)(data, "native") == expected


def test_source_does_not_mutate_its_input() -> None:
    data = {"state": "3", "items": [1, 2, 3]}
    feature = load_feature(TEMPLATE)
    feature(data, "adapter")
    feature(data, "native")
    assert data == {"state": "3", "items": [1, 2, 3]}


@pytest.mark.parametrize(
    "model",
    [
        {"status": "ready", "count": 3},
        {"status": "ready", "count": 0},
        {"status": "unavailable", "count": None},
        {"status": "error", "count": None},
    ],
)
def test_valid_models(model: object) -> None:
    assert valid_model(model)


@pytest.mark.parametrize(
    "model",
    [
        None,
        [],
        {"status": "ready"},
        {"status": "ready", "count": 100},
        {"status": "ready", "count": -1},
        {"status": "ready", "count": True},
        {"status": "ready", "count": 3.0},
        {"status": "ready", "count": None},
        {"status": "unavailable", "count": 0},
        {"status": "error", "count": 0},
        {"status": "loading", "count": None},
        {"status": "ready", "count": 3, "extra": 1},
    ],
)
def test_invalid_models(model: object) -> None:
    assert not valid_model(model)


def test_shadow_requires_plain_json_strings() -> None:
    class Status(str):
        pass

    assert not valid_model({"status": Status("ready"), "count": 3})
    assert not valid_model({Status("status"): "ready", "count": 3})


def test_a_source_returning_an_invalid_model_is_rejected(copy: Path) -> None:
    source = copy / "server" / "source.py"
    source.write_text(
        "def project(fixture: object, mode: str) -> dict[str, object]:\n"
        "    return {'status': 'ready', 'count': 100}\n"
    )
    with pytest.raises(FeatureError, match="model"):
        load_feature(copy)({}, "adapter")


# Seeded mismatch through the shadow harness.


def test_seeded_mismatch_is_detected_and_never_served() -> None:
    feature = load_feature(TEMPLATE)
    served, issues = shadow_check(
        fixture("mismatch"),
        lambda data: feature(data, "adapter"),
        lambda data: feature(data, "native"),
    )
    assert served == {"status": "ready", "count": 4}
    assert issues == ("value",)


@pytest.mark.parametrize("name", ["ready", "unavailable", "error"])
def test_agreeing_fixtures_report_no_issues(name: str) -> None:
    feature = load_feature(TEMPLATE)
    served, issues = shadow_check(
        fixture(name),
        lambda data: feature(data, "adapter"),
        lambda data: feature(data, "native"),
    )
    assert served == feature(fixture(name), "adapter")
    assert issues == ()


def test_status_disagreement_is_detected() -> None:
    feature = load_feature(TEMPLATE)
    served, issues = shadow_check(
        {"state": "2", "items": None},
        lambda data: feature(data, "adapter"),
        lambda data: feature(data, "native"),
    )
    assert served == {"status": "ready", "count": 2}
    assert issues == ("type", "value")


def test_a_failing_candidate_keeps_the_served_model() -> None:
    feature = load_feature(TEMPLATE)
    served, issues = shadow_check(
        fixture("mismatch"),
        lambda data: feature(data, "adapter"),
        lambda data: feature(data, "shadow"),
    )
    assert served == {"status": "ready", "count": 4}
    assert issues == ("candidate_error",)


# Manifest data is rejected before any source runs.


def _poison(path: Path) -> None:
    (path / "server" / "source.py").write_text("raise RuntimeError('source ran')\n")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda m: m.update(actions=["open"]), "manifest_actions"),
        (lambda m: m.update(actions=[{"id": "open"}]), "manifest_actions"),
        (lambda m: m.update(actions={}), "manifest_actions"),
        (lambda m: m.update(extra=1), "manifest_fields"),
        (lambda m: m.pop("mockup"), "manifest_fields"),
        (lambda m: m.update(schema=2), "manifest_schema"),
        (lambda m: m.update(schema=True), "manifest_schema"),
        (lambda m: m.update(schema=1.0), "manifest_schema"),
        (lambda m: m.update(schema="1"), "manifest_schema"),
        (lambda m: m.update(id="other_feature"), "manifest_id"),
        (lambda m: m.update(id="Pantry_count"), "manifest_id"),
        (lambda m: m.update(id=7), "manifest_id"),
        (lambda m: m.update(views="home"), "manifest_views"),
        (lambda m: m.update(views=["home", "detail"]), "manifest_views"),
        (lambda m: m.update(views=[]), "manifest_views"),
        (lambda m: m.update(slots=[1]), "manifest_slots"),
        (lambda m: m.update(slots=None), "manifest_slots"),
        (lambda m: m.update(reads=[["sensor.sample", ["state"]]]), "manifest_reads"),
        (lambda m: m.update(reads={"sensor.sample": "state"}), "manifest_reads"),
        (lambda m: m.update(reads={"sensor.sample": ["state", "attributes"]}), "manifest_reads"),
        (lambda m: m["reads"].update({"sensor.other": ["state"]}), "manifest_reads"),
        (lambda m: m.update(reads={"sensor.other": ["state"]}), "manifest_reads"),
        (lambda m: m.update(reads={}), "manifest_reads"),
        (lambda m: m.update(mockup="OP1029"), "manifest_mockup"),
    ],
)
def test_manifest_rejections_happen_before_import(
    copy: Path, change: Callable[[dict[str, Any]], None], code: str,
) -> None:
    _poison(copy)
    edit_manifest(copy, change)
    with pytest.raises(FeatureError) as raised:
        load_feature(copy)
    assert str(raised.value) == code


def test_a_poisoned_source_runs_once_the_data_is_valid(copy: Path) -> None:
    _poison(copy)
    with pytest.raises(RuntimeError, match="source ran"):
        load_feature(copy)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"schema": 1', '"schema": 1, "schema": 1'),
        ('"sensor.sample": ["state"]', '"sensor.sample": ["state"], "sensor.sample": ["state"]'),
    ],
)
def test_duplicate_keys_are_rejected(copy: Path, old: str, new: str) -> None:
    _poison(copy)
    manifest = copy / "manifest.json"
    text = manifest.read_text()
    assert text.count(old) == 1
    manifest.write_text(text.replace(old, new))
    with pytest.raises(FeatureError, match="duplicate_key"):
        load_feature(copy)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("[]", "manifest"),
        ("null", "manifest"),
        ("{", "json"),
        ('{"schema": NaN}', "json"),
        ('{"schema": Infinity}', "json"),
        ("{} trailing", "json"),
        (" " * 4097, "size"),
    ],
)
def test_malformed_manifest_files(copy: Path, text: str, code: str) -> None:
    _poison(copy)
    (copy / "manifest.json").write_text(text)
    with pytest.raises(FeatureError, match=f"^{code}$"):
        load_feature(copy)


def test_non_utf8_manifest(copy: Path) -> None:
    _poison(copy)
    (copy / "manifest.json").write_bytes(b'{"id": "\xff"}')
    with pytest.raises(FeatureError, match="encoding"):
        load_feature(copy)


@pytest.mark.parametrize(
    "slug",
    ["Pantry", "1pantry", "_pantry", "pantry-count", "pantry.count", "a" * 33, "class", "def", "pass",
     "pantryé", ""],
)
def test_bad_slugs_are_rejected(tmp_path: Path, slug: str) -> None:
    target = generate(tmp_path, slug or "empty")
    edit_manifest(target, lambda m: m.update(id=slug))
    _poison(target)
    with pytest.raises(FeatureError, match="manifest_id"):
        load_feature(target)


@pytest.mark.parametrize("slug", ["a", "a" * 32, "pantry_count_2", "x9"])
def test_good_slugs_load(tmp_path: Path, slug: str) -> None:
    assert load_feature(generate(tmp_path, slug))(fixture("ready"), "adapter") == READY


def test_directory_name_must_match_the_id(copy: Path) -> None:
    moved = copy.rename(copy.parent / "other_count")
    _poison(moved)
    with pytest.raises(FeatureError, match="manifest_id"):
        load_feature(moved)


def test_template_id_only_names_the_template(tmp_path: Path) -> None:
    target = tmp_path / "_template_copy"
    shutil.copytree(TEMPLATE, target)
    with pytest.raises(FeatureError, match="manifest_id"):
        load_feature(target)


# Undeclared sources and files.


@pytest.mark.parametrize(
    "extra",
    [
        "server/other.py",
        "server/__init__.py",
        "client/Other.svelte",
        "fixtures/extra.json",
        "README.md",
        "server/__pycache__/source.cpython-312.pyc",
    ],
)
def test_undeclared_files_are_rejected(copy: Path, extra: str) -> None:
    _poison(copy)
    (copy / extra).parent.mkdir(parents=True, exist_ok=True)
    (copy / extra).write_text("")
    with pytest.raises(FeatureError, match="inventory"):
        load_feature(copy)


@pytest.mark.parametrize(
    "missing", ["manifest.json", "server/source.py", "client/Feature.svelte", "fixtures/mismatch.json"],
)
def test_missing_files_are_rejected(copy: Path, missing: str) -> None:
    _poison(copy)
    (copy / missing).unlink()
    with pytest.raises(FeatureError, match="inventory"):
        load_feature(copy)


def test_symlinked_source_is_rejected(copy: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("raise RuntimeError('source ran')\n")
    source = copy / "server" / "source.py"
    source.unlink()
    source.symlink_to(outside)
    with pytest.raises(FeatureError, match="inventory"):
        load_feature(copy)


def test_symlinked_directory_is_rejected(copy: Path, tmp_path: Path) -> None:
    link = tmp_path / "linked" / "pantry_count"
    link.parent.mkdir()
    link.symlink_to(copy, target_is_directory=True)
    with pytest.raises(FeatureError, match="directory"):
        load_feature(link)


def test_missing_directory_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(FeatureError, match="directory"):
        load_feature(tmp_path / "absent")


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ('{"state": "3", "entity_id": "sensor.other"}', "fixture"),
        ('["state"]', "fixture"),
        ('{"state": "3", "state": "4"}', "duplicate_key"),
        ('{"state": NaN}', "json"),
    ],
)
def test_fixture_data_is_checked_before_import(copy: Path, text: str, code: str) -> None:
    _poison(copy)
    (copy / "fixtures" / "error.json").write_text(text)
    with pytest.raises(FeatureError, match=f"^{code}$"):
        load_feature(copy)


@pytest.mark.parametrize(
    "source",
    [
        "import json\n",
        "import os\n",
        "import re, socket\n",
        "from urllib import request\n",
        "from panel_gateway import connected\n",
        "from . import sibling\n",
        "def project(fixture, mode):\n    import subprocess\n",
        "def broken(:\n",
        "return 1\n",
    ],
)
def test_source_outside_the_import_allowlist_never_runs(copy: Path, source: str) -> None:
    (copy / "server" / "source.py").write_text("raise RuntimeError('source ran')\n" + source)
    with pytest.raises(FeatureError, match="^source"):
        load_feature(copy)


@pytest.mark.parametrize(
    "source",
    ["project = print\n", "class project:\n    pass\n", "x = 1\n"],
)
def test_source_must_define_a_project_function(copy: Path, source: str) -> None:
    (copy / "server" / "source.py").write_text(source)
    with pytest.raises(FeatureError, match="source_project"):
        load_feature(copy)
