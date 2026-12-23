"""Public synthetic regressions for binding priority and guarded materialization."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from shorty_figma_importer.config import load_project
from shorty_figma_importer.import_workflow import binding_plan, run_workflow
from shorty_figma_importer.mapping_preparation import analyze
from shorty_figma_importer.materialize import materialize
from shorty_figma_importer.output_contract import digest, json_bytes

DEMO = Path(__file__).resolve().parents[1] / "examples/synthetic"


class BindingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        shutil.copytree(DEMO, self.root)
        self.config = self.read("shorty.figma.json")
        self.model = self.read("figma/model.json")
        self.data = self.model["instances"]["greeting"]["data"]
        self.data.clear()
        resource = next(r for r in self.model["resources"] if r["path"].endswith("demo-text.json"))
        self.meta = self.read(resource["source"])
        self.schema = self.meta["dataSchema"]
        self.schema["properties"]["text"].update(default="Fallback", pattern=r"\S")
        self.resource = resource
        source = self.read("figma/source.json")
        source["nodes"][0].update(type="TEXT", name="Sample", visible=True, children=[],
            x=0, y=0, width=320, height=40, characters="Sample", segments=[{
                "characters": "Sample", "start": 0, "end": 6,
                "fontName": {"family": "Demo", "style": "Regular"}, "fontSize": 16,
                "fontWeight": 400, "lineHeight": {"unit": "AUTO"},
                "letterSpacing": {"unit": "PERCENT", "value": 0}, "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0}}]}])
        self.proof = self.model["evidence"][0]
        self.proof["sha256"] = self.write("figma/source.json", source)

    def read(self, path):
        return json.loads((self.root / path).read_bytes())

    def write(self, path, value):
        raw = json_bytes(value)
        (self.root / path).write_bytes(raw)
        return digest(raw)

    def prepare(self):
        self.resource["sha256"] = self.write(self.resource["source"], self.meta)
        self.write("figma/model.json", self.model)
        self.write("shorty.figma.json", self.config)
        self.write("library.json", {"format": "shorty-mapping-library", "version": 1,
            "text": {"component": "demo-text", "fontFamily": "Demo", "field": "text",
                     "styles": [], "resources": [self.resource]}, "masters": []})
        proposals = analyze(self.root, "figma/source.json", "library.json")
        plans, _, skipped = binding_plan(self.root, load_project(self.root, inspection=True), proposals)
        self.assertEqual(skipped, [])
        return plans

    def test_missing_direct_text(self):
        plan, = self.prepare()
        self.assertTrue(plan["automaticEligible"])
        self.assertTrue(plan["required"])
        applied, = self.workflow("automatic")["applied"]
        self.assertEqual(applied["binding"]["instance"], "greeting")
        self.assertTrue(applied["binding"]["confirmed"])
        self.assertEqual(self.data, {})

    def workflow(self, name):
        _, report = run_workflow(self.root, self.root.parent / name, capture="figma/source.json",
                                 contracts="library.json", auto_confirm=True)
        return report

    def contract(self, binding):
        self.write("bindings.json", {"format": "shorty-confirmed-bindings", "version": 1,
                                     "sources": [self.proof], "bindings": [binding], "preserve": []})
        self.config["compositions"]["demo"]["materialization"] = "bindings.json"

    def test_default_does_not_fill_optional_field(self):
        del self.schema["required"]
        plan, = self.prepare()
        self.assertFalse(plan["automaticEligible"])
        self.assertFalse(plan["required"])
        self.contract(plan["binding"])
        model, _ = materialize(self.model, self.root, "bindings.json")
        self.assertEqual(model["instances"]["greeting"]["data"], {})
        self.assertEqual(self.workflow("optional")["applied"], [])

    def test_confirmed_text_uses_capture_and_preserves_approval(self):
        plan, = self.prepare()
        self.contract(dict(plan["binding"], confirmed=True))
        result, _ = materialize(self.model, self.root, "bindings.json")
        self.assertEqual(result["instances"]["greeting"]["data"], {"text": "Sample"})
        self.assertEqual(self.prepare(), [])
        self.assertEqual(self.data, {})
        (self.root / "figma/source.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "checksum"):
            materialize(self.model, self.root, "bindings.json")

    def test_default_cannot_bypass_validation(self):
        plan, = self.prepare()
        self.contract(dict(plan["binding"], confirmed=True))
        for rule in ({"type": "integer"}, {"pattern": "^Other$"}, {"unknown": True}):
            with self.subTest(rule=rule):
                self.schema["properties"]["text"] = {"type": "string", "default": "Other", **rule}
                self.prepare()
                with self.assertRaises(ValueError):
                    materialize(self.model, self.root, "bindings.json")

    def test_metadata_hash_protects_required_classification(self):
        plan, = self.prepare()
        self.contract(plan["binding"])
        self.prepare()
        proposals = analyze(self.root, "figma/source.json", "library.json")
        self.write(self.resource["source"], {})
        plans, _, skipped = binding_plan(self.root, load_project(self.root, inspection=True), proposals)
        self.assertEqual(plans, [])
        self.assertIn("checksum", skipped[0]["cause"])

    def test_existing_values_are_never_repaired(self):
        for value in ("Edited", " ", None):
            with self.subTest(value=value):
                self.data["text"] = value
                self.assertEqual(self.prepare(), [])
                self.assertEqual(self.data["text"], value)

    def test_conditional_schemas_need_review(self):
        for key in ("allOf", "if"):
            with self.subTest(key=key):
                self.schema[key] = [{"required": ["text"]}] if key == "allOf" else {"required": ["text"]}
                plan, = self.prepare()
                self.assertIsNone(plan["required"])
                self.assertFalse(plan["automaticEligible"])
                report = self.workflow(key)
                self.assertEqual(report["applied"], [])
                self.assertEqual(report["status"], "open-decisions", report["diagnostics"])
                self.assertEqual(report["questions"][0]["priority"], "required")
                del self.schema[key]

    def test_ambiguous_leaf_is_not_selected(self):
        first = self.model["root"]
        second = dict(deepcopy(first), key="second", instance="second")
        self.model["instances"]["second"] = deepcopy(self.model["instances"]["greeting"])
        self.model["root"] = {"kind": "container", "key": "parent", "children": [first, second]}
        self.assertEqual(self.prepare(), [])

    def test_refresh_priority_only_follows_explicit_area_requirement(self):
        plan, = self.prepare()
        self.data["text"] = "Edited"
        binding = dict(plan["binding"], id="refresh", expected={"present": True, "value": "Edited"})
        self.contract(binding)
        self.config["sectionPreflight"] = "figma/plan.json"
        for required in (False, True):
            with self.subTest(required=required):
                self.write("figma/plan.json", {"format": "shorty-section-preflight", "version": 1,
                    "page": "demo", "sources": [self.proof], "areas": [{"id": "demo",
                        "composition": "demo", "requiredBindings": ["refresh"] if required else []}]})
                refresh, = self.prepare()
                self.assertFalse(refresh["required"])
                report = self.workflow(str(required))
                self.assertEqual(report["applied"], [])
                self.assertEqual(report["questions"][0]["priority"], "required" if required else "optional")
                self.assertTrue(any(d["code"] == "binding.unconfirmed" and
                                    d["severity"] == ("error" if required else "warning")
                                    for d in report["preflight"]["diagnostics"]))
