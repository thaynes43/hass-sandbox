"""Generate a disposable feature and exercise both sources and the actual view."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from generate import generate
from tests.feature_loader import load_feature
from tests.shadow import shadow_check

FEATURES = Path(__file__).resolve().parent
CLIENT = FEATURES.parent / "client"


def check(root: Path) -> None:
    shutil.copytree(FEATURES / "_template", root / "_template", symlinks=True)
    module = generate(root, "example_counter")
    project = load_feature(module)

    def adapter(fixture: object) -> dict[str, object]:
        return project(fixture, "adapter")

    def native(fixture: object) -> dict[str, object]:
        return project(fixture, "native")

    models = []
    for case in ("ready", "unavailable", "error", "mismatch"):
        data = json.loads((module / "fixtures" / f"{case}.json").read_text())
        served, differences = shadow_check(data, adapter, native)
        expected = ("value",) if case == "mismatch" else ()
        if differences != expected or served != adapter(data):
            raise ValueError(f"unexpected shadow result for {case}")
        models.append({"case": case, "adapter": served, "native": native(data)})

    # Use the installed client toolchain. Only the generated view enters the
    # temporary test directory, outside src/ and the Docker build context.
    with tempfile.TemporaryDirectory(dir=CLIENT / "tests", prefix="generated-") as work:
        view = Path(work) / "view"
        shutil.copytree(module / "client", view)
        tools = CLIENT / "node_modules/.bin"
        subprocess.run(
            [tools / "eslint", "--max-warnings=0", view], cwd=CLIENT, check=True
        )
        subprocess.run(
            [tools / "svelte-check", "--workspace", view, "--no-tsconfig", "--fail-on-warnings"],
            cwd=CLIENT,
            check=True,
        )
        subprocess.run(
            ["node", "scripts/check-feature.mjs", str(view)],
            input=json.dumps(models),
            text=True,
            cwd=CLIENT,
            check=True,
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        check(Path(directory))
