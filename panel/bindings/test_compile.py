"""The compiler handles reviewed inventories, never a raw HA configuration."""

import stat
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory

spec = spec_from_file_location(
    "bindings_compiler", Path(__file__).with_name("compile.py")
)
assert spec and spec.loader
compiler = module_from_spec(spec)
spec.loader.exec_module(compiler)


class TestBindings(unittest.TestCase):
    def setUp(self) -> None:
        self.inventory = {
            "source": {
                view: {"sensor.alpha": "weather" if view == "home" else "sensors"}
                for view in compiler.VIEWS
            },
            "labels": {"sensor.alpha": "Temperature"},
        }

    def test_climate_targets(self) -> None:
        self.inventory["source"]["home"] = {"climate.alpha": "climate"}
        row = compiler.compile_views(self.inventory)["views"]["home"][0]
        self.assertTrue({"temperature", "target_temp_low", "target_temp_high"} <= set(row["attributes"]))

    def test_scope_and_private_output(self) -> None:
        result = compiler.compile_views(self.inventory)
        self.assertEqual(len(result["views"]), 13)
        self.assertEqual(len({rows[0]["id"] for rows in result["views"].values()}), 13)
        row = result["views"]["home"][0]
        self.assertEqual(row["attributes"], ["unit_of_measurement", "device_class"])
        self.assertEqual(set(row), {"id", "label", "group", "attributes", "entity"})
        self.inventory["labels"]["sensor.alpha"] = "Weather"
        self.inventory["source"]["home"] = {
            "weather.sky": "weather",
            "sensor.alpha": "weather",
        }
        self.assertEqual(
            row["id"], compiler.compile_views(self.inventory)["views"]["home"][1]["id"]
        )
        with TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "bindings.json"
            compiler.write_private(path, result)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                compiler.write_private(path, result)
        with self.assertRaises(ValueError):
            compiler.write_private(
                Path(__file__).resolve().with_suffix(".json"), result
            )

    def test_unexpected_inputs(self) -> None:
        for entry in (
            {},
            {"sensor.one": "lights"},
            {"script.run": "health"},
            {"light.*": "garage"},
        ):
            self.inventory["source"]["home"] = entry
            with self.assertRaises(ValueError):
                compiler.compile_views(self.inventory)
        del self.inventory["source"]["home"]
        with self.assertRaises(ValueError):
            compiler.compile_views(self.inventory)

    def test_label_guards(self) -> None:
        for label in ("<script>", "file://private", "a\nb", "sensor.alpha"):
            self.inventory["labels"]["sensor.alpha"] = label
            with self.assertRaises(ValueError):
                compiler.compile_views(self.inventory)

    def test_duplicate_keys(self) -> None:
        with self.assertRaises(ValueError):
            compiler._unique([("key", 1), ("key", 2)])
