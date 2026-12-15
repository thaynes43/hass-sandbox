"""Generate an offline Panel feature from the sibling template."""

import argparse
import json
import keyword
import re
import shutil
import stat
from pathlib import Path

SLUG = re.compile(r"[a-z][a-z0-9_]{0,31}")
RESERVED = re.compile(r"generate|test_generate|aux|con|nul|prn|(?:com|lpt)[1-9]")
CACHE_NAMES = {"__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"}


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key in template manifest: {key}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"invalid JSON number in template manifest: {value}")


def _skip_delimiters(text: str, index: int) -> int:
    while text[index] in " \t\r\n,:":
        index += 1
    return index


def _replace_id(path: Path, slug: str) -> bytes:
    text = path.read_bytes().decode("utf-8")
    manifest = json.loads(
        text, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant
    )
    if isinstance(manifest, dict):
        # Locate the top-level value in the validated JSON and preserve the other bytes.
        decoder = json.JSONDecoder()
        index = text.index("{") + 1
        for key in manifest:
            _, index = decoder.raw_decode(text, _skip_delimiters(text, index))
            start = _skip_delimiters(text, index)
            value, index = decoder.raw_decode(text, start)
            if key == "id" and isinstance(value, str):
                return (text[:start] + json.dumps(slug) + text[index:]).encode("utf-8")
    raise ValueError("template manifest must contain a string id")


def _copy_template(source: Path, destination: Path) -> None:
    for entry in source.iterdir():
        mode = entry.lstat().st_mode
        if stat.S_ISLNK(mode):
            raise ValueError(f"symlinks are forbidden in the feature template: {entry}")
        if entry.name in CACHE_NAMES or entry.name.endswith((".pyc", ".pyo")):
            continue
        target = destination / entry.name
        if stat.S_ISDIR(mode):
            target.mkdir()
            _copy_template(entry, target)
        elif stat.S_ISREG(mode):
            shutil.copyfile(entry, target)
        else:
            raise ValueError(f"unsupported file in the feature template: {entry}")


def generate(root: Path, slug: str) -> Path:
    """Copy root/_template to a new root/slug and return the generated directory."""
    if not SLUG.fullmatch(slug) or keyword.iskeyword(slug) or RESERVED.fullmatch(slug):
        raise ValueError(f"invalid or reserved feature slug: {slug!r}")

    template = (root / "_template").absolute()
    for path in (*reversed(template.parents), template):
        if path.is_symlink():
            raise ValueError(
                f"symlinks are forbidden in the feature template path: {path}"
            )
    if not template.is_dir():
        raise NotADirectoryError(f"feature template directory is missing: {template}")

    # A sibling Python module must keep its unambiguous import name.
    module_path = root / f"{slug}.py"
    if module_path.exists() or module_path.is_symlink():
        raise ValueError(f"feature slug conflicts with a Python module: {slug!r}")

    destination = root / slug
    destination.mkdir()
    try:
        _copy_template(template, destination)
        manifest = destination / "manifest.json"
        manifest.write_bytes(_replace_id(manifest, slug))
    except BaseException:
        shutil.rmtree(destination)
        raise
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slug", help="new feature directory and manifest id")
    args = parser.parse_args()
    try:
        destination = generate(Path(__file__).absolute().parent, args.slug)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(destination)


if __name__ == "__main__":
    main()
