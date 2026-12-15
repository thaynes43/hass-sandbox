"""The feature generator only needs a local template and the standard library."""

import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from panel.features.generate import generate

MANIFEST = (
    b'{\r\n  "schema": 1, "id" : "feature_sample", "views": ["home"],\r\n'
    b'  "slots": ["sample"], "reads": {"sensor.sample": ["state"]},\r\n'
    b'  "actions": [], "mockup": "OP1028"\r\n}\r\n'
)
FILES = {
    "manifest.json": MANIFEST,
    "client/Feature.svelte": b"<p>feature_sample</p>\n",
    "server/source.py": b'SAMPLE = "feature_sample"\n',
    "fixtures/ready.json": b'{"state":"3","items":[1,2,3]}\n',
}


class TestGenerate(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.repo = Path(directory).resolve()
        self.root = self.repo / "panel" / "features"
        self.template = self.root / "_template"
        for name, content in FILES.items():
            path = self.template / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def test_copies_template_and_replaces_only_manifest_id(self) -> None:
        output = generate(self.root, "unit_sample")
        self.assertEqual(output, self.root / "unit_sample")
        self.assertEqual(
            {
                path.relative_to(output).as_posix()
                for path in output.rglob("*")
                if path.is_file()
            },
            set(FILES),
        )
        for name, content in FILES.items():
            with self.subTest(name=name):
                self.assertEqual((self.template / name).read_bytes(), content)
                if name == "manifest.json":
                    content = content.replace(b'"feature_sample"', b'"unit_sample"')
                self.assertEqual((output / name).read_bytes(), content)

    def test_ignores_nested_id_and_handles_an_escaped_top_level_key(self) -> None:
        manifest = b'{"nested":{"id":"feature_sample"},"\\u0069d":"feature_sample"}'
        (self.template / "manifest.json").write_bytes(manifest)
        output = generate(self.root, "unit_sample")
        self.assertEqual(
            (output / "manifest.json").read_bytes(),
            b'{"nested":{"id":"feature_sample"},"\\u0069d":"unit_sample"}',
        )

    def test_rejects_invalid_and_reserved_slugs(self) -> None:
        (self.root / "loader.py").touch()
        for slug in (
            "",
            "../outside",
            "a/b",
            "a\\b",
            "_template",
            "9sample",
            "Sample",
            "samplé",
            "sample\n",
            "a" * 33,
            "class",
            "generate",
            "test_generate",
            "loader",
            "con",
        ):
            with self.subTest(slug=slug), self.assertRaises(ValueError):
                generate(self.root, slug)
        self.assertEqual(
            {path.name for path in self.root.iterdir()}, {"_template", "loader.py"}
        )

    def test_existing_destinations_are_preserved(self) -> None:
        directory = self.root / "existing_dir"
        directory.mkdir()
        file = self.root / "existing_file"
        file.write_bytes(b"existing data")
        link = self.root / "existing_link"
        link.symlink_to(self.root / "missing")
        for path in (directory, file, link):
            with self.subTest(path=path.name), self.assertRaises(FileExistsError):
                generate(self.root, path.name)
        self.assertEqual(list(directory.iterdir()), [])
        self.assertEqual(file.read_bytes(), b"existing data")
        self.assertEqual(link.readlink(), self.root / "missing")
        self.assertFalse((self.root / "missing").exists())

    def test_symlink_at_template_or_feature_root_is_rejected(self) -> None:
        alias = self.repo / "alias"
        alias.symlink_to(self.root.parent, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinks"):
            generate(alias / self.root.name, "unit_sample")

        actual_template = self.template.rename(self.root / "actual_template")
        self.template.symlink_to(actual_template, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinks"):
            generate(self.root, "unit_sample")
        self.assertFalse((self.root / "unit_sample").exists())

    def test_nested_symlinks_are_rejected_even_if_dangling(self) -> None:
        link = self.template / "server" / "link"
        for target in (self.template / "fixtures", self.repo / "missing"):
            with self.subTest(target=target.name):
                link.symlink_to(target, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, "symlinks"):
                    generate(self.root, "unit_sample")
                self.assertFalse((self.root / "unit_sample").exists())
                link.unlink()

    def test_omits_stale_caches(self) -> None:
        paths = (
            "server/__pycache__/stale.pyc",
            "server/stale.pyc",
            "server/stale.pyo",
            ".pytest_cache/data",
            ".mypy_cache/data",
            ".ruff_cache/data",
        )
        for name in paths:
            path = self.template / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"cached data")

        output = generate(self.root, "a" * 32)
        self.assertEqual(
            {path.relative_to(output).as_posix() for path in output.rglob("*")},
            set(FILES) | {"server", "client", "fixtures"},
        )

    def test_invalid_manifest_cleans_up_and_can_be_retried(self) -> None:
        manifest = self.template / "manifest.json"
        for content in (
            b'{"id":"unfinished',
            b"[]",
            b"{}",
            b'{"id":3}',
            b'{"id":"one","id":"two"}',
            b'{"id":"one","nested":{"key":1,"key":2}}',
            b'{"id":"one","schema":NaN}',
        ):
            with self.subTest(content=content):
                manifest.write_bytes(content)
                with self.assertRaises(ValueError):
                    generate(self.root, "unit_sample")
                self.assertFalse((self.root / "unit_sample").exists())
        manifest.write_bytes(MANIFEST)
        self.assertTrue(generate(self.root, "unit_sample").is_dir())

    def test_cli_generates_from_repo_root_and_reports_conflicts(self) -> None:
        shutil.copyfile(
            Path(__file__).with_name("generate.py"), self.root / "generate.py"
        )
        command = [sys.executable, "-B", "panel/features/generate.py", "cli_sample"]

        result = subprocess.run(
            command, cwd=self.repo, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.root / "cli_sample"))
        self.assertIn(
            b'"id" : "cli_sample"',
            (self.root / "cli_sample/manifest.json").read_bytes(),
        )

        result = subprocess.run(
            command, cwd=self.repo, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("cli_sample", result.stderr)


if __name__ == "__main__":
    unittest.main()
