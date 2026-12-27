"""Public integration cases using the offline demo, with only the Core process stubbed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import unittest

from shorty_figma_importer import __version__
from shorty_figma_importer.approve import approve
from shorty_figma_importer.build_result import LEGACY
from shorty_figma_importer.composition import render
from shorty_figma_importer.config import load_project
from shorty_figma_importer.import_workflow import run_workflow
from shorty_figma_importer.output_contract import digest, json_bytes, stage_bundle
from shorty_figma_importer.regenerate import review

DEMO = Path(__file__).resolve().parents[1] / "examples/synthetic"


def configure(root, partial=False):
    """Select the demo and optionally a deliberately unavailable second area."""
    config = json.loads((root / "shorty.figma.json").read_bytes())
    model = json.loads((root / "figma/model.json").read_bytes())
    model["page"]["coverage"] = "complete"
    (root / "figma/model.json").write_bytes(json_bytes(model))
    if partial:
        config["compositions"]["unavailable"] = {"nodeId": "1:2", "model": "figma/missing.json"}
    config["import"] = {"compositions": list(config["compositions"]), "outputDirectory": "previews",
                        "preview": {"runtime": "docker"}}
    config["importWorkflow"] = {"capture": "figma/source.json", "contracts": "library.json"}
    resource = next(r for r in model["resources"] if r["path"].endswith("demo-text.json"))
    library = {"format": "shorty-mapping-library", "version": 1, "masters": [],
               "text": {"component": "demo-text", "fontFamily": "Demo", "field": "text",
                        "styles": [], "resources": [resource]}}
    (root / "library.json").write_bytes(json_bytes(library))
    (root / "shorty.figma.json").write_bytes(json_bytes(config))


def checked(project, *args):
    out = project / "dist"
    out.mkdir()
    (out / "index.html").write_text("Core home")
    (out / "demo.html").write_text("Demo")
    return {"passed": True, "build": {"data": {"output": "dist", "pages": [
        {"pageId": "home", "filename": "index.html"}, {"pageId": "demo", "filename": "demo.html"}]}}}


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "project"
        shutil.copytree(DEMO, self.site)

    def test_version_locks(self):
        path = self.site / "shorty.figma.json"
        config = json.loads(path.read_bytes())
        self.assertEqual(config["importer"]["version"], __version__)
        for version, revision in (("0.1.2", None), (__version__, "0"*40)):
            config["importer"].update(version=version, gitRevision=revision)
            path.write_bytes(json_bytes(config))
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "mismatch"):
                load_project(self.site)
            self.assertEqual(before, path.read_bytes())

    def test_legacy_revisions_are_explicit(self):
        self.assertEqual(LEGACY, {"a3749d58821ec74871874a7ce1436e56e9e65e0e",
                                  "e231b729c52ad523459ca186918f3b8c887b7cd4"})

    def test_full_preview_with_open_visual_review(self):
        configure(self.site)
        def pending(project, *args):
            return dict(checked(project), frontend={"visualReviewRequired": True, "passed": True})
        run, result = run_workflow(self.site, self.root / "workflow", validate=pending)
        self.assertEqual(result["status"], "complete", result["diagnostics"])
        self.assertFalse(result["approval"])
        self.assertEqual(result["visual"]["status"], "decision-required")
        self.assertFalse(result["visual"]["designApproval"])
        self.assertEqual(result["preview"]["path"], "preview/index.html")
        self.assertEqual((run / "preview/project/dist/index.html").read_text(), "Core home")
        self.assertIn("project/dist/demo.html", (run / "preview/index.html").read_text())

    def test_partial_preview_has_its_own_index(self):
        configure(self.site, partial=True)
        run, result = run_workflow(self.site, self.root / "workflow", validate=checked)
        self.assertEqual(result["status"], "partial", result["diagnostics"])
        self.assertIn("unavailable", result["coverage"]["blockedAreas"])
        self.assertFalse(result["approval"])
        self.assertEqual(result["preview"]["pages"], [
            {"composition": "demo", "path": "partial/demo/index.html"}])
        self.assertEqual((run / "partial/demo/project/dist/index.html").read_text(), "Core home")
        self.assertIn("project/dist/demo.html", (run / "partial/demo/index.html").read_text())
        self.assertFalse((run / "preview").exists())

    def test_visual_review_prevents_baseline_even_with_valid_group(self):
        model = json.loads((self.site / "figma/model.json").read_bytes())
        basis, incoming, local = (self.root / name for name in ("basis", "incoming", "local"))
        for bundle, text in ((basis, "First"), (incoming, "Updated")):
            model["instances"]["greeting"]["data"]["text"] = text
            manifest, payload, _ = render(model, self.site)
            stage_bundle(bundle, self.site, manifest, payload)
        shutil.copytree(basis / "payload", local)
        args = (basis, self.site, incoming, self.site, local, self.root / "review")
        report = review(*args)
        groups = [g["id"] for g in report["groups"] if g["status"] == "candidate"]
        self.assertTrue(groups)
        target = self.root / "approval"
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            approve(*args, "0"*64, groups, target)
        def pending(*args):
            return {"passed": True, "frontend": {"passed": True, "visualReviewRequired": True,
                                                "pages": [{"baselineEligible": False}]}}
        sha = digest((args[-1] / "report.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "Manual visual review required"):
            approve(*args, sha, groups, target, validate=pending)
        self.assertFalse((target / "proposed-baseline").exists())
        self.assertIn("First", (local / "data/pages/demo/components/greeting.json").read_text())

    def test_preflight_retains_measured_width_after_interruption(self):
        from shorty_figma_importer.config import ProjectConfig
        from shorty_figma_importer.responsive_preflight import create_report

        config = load_project(self.site)
        config = ProjectConfig(config.root, config.data, config.mapping_root,
                               {"spec": {"decisions": []}})
        model = json.loads((self.site / "figma/model.json").read_bytes())
        model.update(preflight={}, frontend={"containerProjection": {"reflow": [], "sizingTree": {}}})
        prepared = {"composition": "demo", "model": model, "viewports": [390, 1440],
                    "review": {"projectId": "demo", "knownVisualIssues": []},
                    "path": "review.json", "sha256": "a"*64, "configSha256": "b"*64,
                    "manifest": {"composition": {"unsupported": []}}, "captures": {},
                    "texts": [], "unsupported": []}
        first = dict(width=390, status="verified", clientWidth=390, scrollWidth=390,
                     geometry=[], textMetrics=[], outliers=[], contentClips=[], textClips=[],
                     textOverflow=[], collisions=[], brokenImages=[],
                     screenshot={"status": "unstable", "attempts": 4, "saved": True})
        browser = {"status": "not-verified", "viewports": [first, {"width": 1440, "status": "not-checked"}]}
        frontend = {"pages": [{"pageId": "demo", "browser": browser}], "visualReviewRequired": True}
        commands = [["component:validate", "demo-text"], ["validate"], ["build", "--format", "json"]]
        result = create_report(config, prepared, {
            "frontend": frontend, "build": {"schemaVersion": 1},
            "steps": [{"command": command, "result": 0} for command in commands]}, self.root)
        self.assertEqual(result["technical"]["checks"]["buildAndValidation"]["status"], "passed")
        self.assertEqual(result["technical"]["status"], "not-checked")
        measured, missing = result["viewports"]
        self.assertEqual(measured["scrollWidth"], 390)
        self.assertEqual(measured["screenshot"], first["screenshot"])
        self.assertEqual(missing["status"], "not-checked")
        self.assertEqual(result["visual"]["status"], "decision-required")
        self.assertFalse(result["approval"])
