"""Explicit loader for one trusted, generated feature directory (OP1283).

Test support, not production: nothing in ``panel_gateway`` imports it, and it
does no discovery. A caller names one directory. ``load_feature(path)`` checks
the directory's file inventory, the manifest and the fixtures as data first. Only
then does it compile ``server/source.py`` and run it in a fresh module that is not
registered in ``sys.modules`` and writes no bytecode. It returns
``feature(fixture, mode)``, which rejects an unknown mode and any model that
is not one of the three declared shapes.

The checks are a contract gate for reviewed code, not a sandbox. The import
allowlist stops a sample from reaching the gateway or the network by accident.
Contract checks use fixed FeatureError codes. Exceptions from file access,
executing trusted module code or calling the source can propagate to the caller.
"""

from __future__ import annotations

import ast
import json
import keyword
import re
import stat
import types
from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard

TEMPLATE_DIR = "_template"
TEMPLATE_ID = "feature_sample"
SLUG = re.compile(r"[a-z][a-z0-9_]{0,31}")
MODES = ("adapter", "native")
MAX_COUNT = 99
MAX_BYTES = 4096
MAX_SOURCE_BYTES = 16384
SOURCE = ("server", "source.py")
FIXTURE_NAMES = ("ready.json", "unavailable.json", "error.json", "mismatch.json")
FIXTURE_FIELDS = frozenset({"state", "items"})
INVENTORY: dict[str, frozenset[str] | None] = {
    "manifest.json": None,
    "server": frozenset({"source.py"}),
    "client": frozenset({"Feature.svelte"}),
    "fixtures": frozenset(FIXTURE_NAMES),
}
# Every field is fixed for the static demo scope except ``id``.
SCOPE: dict[str, object] = {
    "schema": 1,
    "views": ["home"],
    "slots": ["sample"],
    "reads": {"sensor.sample": ["state"]},
    "actions": [],
    "mockup": "OP1028",
}
ALLOWED_IMPORTS = frozenset({"__future__", "re"})

Feature = Callable[[object, str], dict[str, object]]


class FeatureError(ValueError):
    """The directory, manifest, fixtures, source or model broke the contract."""


def load_feature(path: Path) -> Feature:
    """Validate ``path`` as data, then load its reviewed source."""
    _check_inventory(path)
    _check_manifest(_read_json(path / "manifest.json", MAX_BYTES), path.name)
    for name in FIXTURE_NAMES:
        _check_fixture(_read_json(path / "fixtures" / name, MAX_BYTES))
    project = _load_project(path.joinpath(*SOURCE))

    def feature(fixture: object, mode: str) -> dict[str, object]:
        if type(mode) is not str or mode not in MODES:
            raise ValueError("unknown mode")
        model = project(fixture, mode)
        if not valid_model(model):
            raise FeatureError("model")
        return model

    return feature


def valid_model(model: object) -> TypeGuard[dict[str, object]]:
    """True only for the ready, unavailable and error shapes of schema 1."""
    if type(model) is not dict or set(model) != {"status", "count"}:
        return False
    if any(type(key) is not str for key in model) or type(model["status"]) is not str:
        return False
    status, count = model["status"], model["count"]
    if status == "ready":
        return type(count) is int and 0 <= count <= MAX_COUNT
    return status in ("unavailable", "error") and count is None


def _check_inventory(path: Path) -> None:
    _require(_is_dir(path), "directory")
    _require(_names(path) == set(INVENTORY), "inventory")
    for name, children in INVENTORY.items():
        entry = path / name
        if children is None:
            _require(_is_file(entry), "inventory")
            continue
        _require(_is_dir(entry) and _names(entry) == children, "inventory")
        _require(all(_is_file(entry / child) for child in children), "inventory")


def _check_manifest(manifest: object, directory: str) -> None:
    if type(manifest) is not dict:
        raise FeatureError("manifest")
    _require(set(manifest) == {"id", *SCOPE}, "manifest_fields")
    feature_id = manifest["id"]
    _require(type(feature_id) is str and _valid_slug(feature_id), "manifest_id")
    expected = TEMPLATE_ID if directory == TEMPLATE_DIR else directory
    _require(feature_id == expected, "manifest_id")
    for field, value in SCOPE.items():
        _require(_same_json(manifest[field], value), f"manifest_{field}")


def _check_fixture(fixture: object) -> None:
    _require(type(fixture) is dict and set(fixture) <= FIXTURE_FIELDS, "fixture")


def _load_project(source_path: Path) -> Callable[[object, str], object]:
    text = _read_text(source_path, MAX_SOURCE_BYTES)
    try:
        tree = ast.parse(text, filename=str(source_path))
        _check_imports(tree)
        code = compile(tree, str(source_path), "exec", dont_inherit=True)
    except SyntaxError:
        raise FeatureError("source") from None
    module = types.ModuleType("panel_feature_sample")
    module.__file__ = str(source_path)
    exec(code, module.__dict__)  # noqa: S102 - reviewed source, validated above
    project = module.__dict__.get("project")
    if type(project) is not types.FunctionType:
        raise FeatureError("source_project")
    return project


def _check_imports(tree: ast.Module) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            _require(node.level == 0, "source_import")
            names = [node.module or ""]
        else:
            continue
        _require(all(name in ALLOWED_IMPORTS for name in names), "source_import")


def _read_json(path: Path, limit: int) -> object:
    text = _read_text(path, limit)
    try:
        return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except FeatureError:
        raise
    except (ValueError, RecursionError):
        raise FeatureError("json") from None


def _read_text(path: Path, limit: int) -> str:
    _require(_is_file(path), "inventory")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    _require(len(data) <= limit, "size")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise FeatureError("encoding") from None


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise FeatureError("duplicate_key")
        result[key] = value
    return result


def _reject_constant(_name: str) -> object:
    raise FeatureError("json")


def _same_json(value: object, expected: object) -> bool:
    """Exact-type structural equality, so ``True`` never stands in for ``1``."""
    if type(value) is not type(expected):
        return False
    if isinstance(expected, dict) and isinstance(value, dict):
        return set(value) == set(expected) and all(_same_json(value[k], expected[k]) for k in expected)
    if isinstance(expected, list) and isinstance(value, list):
        return len(value) == len(expected) and all(map(_same_json, value, expected))
    return value == expected


def _valid_slug(value: str) -> bool:
    return SLUG.fullmatch(value) is not None and not keyword.iskeyword(value)


def _names(path: Path) -> set[str]:
    return {entry.name for entry in path.iterdir()}


def _is_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def _is_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise FeatureError(code)
