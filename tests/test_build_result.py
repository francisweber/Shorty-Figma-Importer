"""Contract boundaries with synthetic projects only."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from shorty_figma_importer.approve import validate_project
from shorty_figma_importer.build_result import legacy_data, output_dir, parse_build
from shorty_figma_importer.project_import import preview_index, render_composition, source_inventory
from shorty_figma_importer.config import ProjectConfig


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


class BuildResultTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.cfg = {"site": {"url": "https://example.org/shop/", "homePage": "home",
                             "notFoundPage": "missing"}, "paths": {"output": "public"}}
        write(self.root/"shorty.config.json", self.cfg)
        (self.root/"components").mkdir()
        self.pages = []
        for pid, filename, url, base in [
            ("home", "index.html", "./", ""),
            ("missing", "404.html", None, "/shop/"),
            ("about", "company/team/index.html", "company/team/", "../../"),
            ("other", "custom-name.html", "custom-name.html", ""),
        ]:
            (self.root/"pages"/pid).mkdir(parents=True)
            write(self.root/"data/pages"/pid/"page.json", {"title": pid})
            write(self.root/"public"/filename, pid)
            self.pages.append(dict(pageId=pid, filename=filename, urlPath=url, assetBase=base,
                                   components=["card", "icon"]))
        self.result = dict(schemaVersion=1, command="build", ok=True, diagnostics=[],
                           data=dict(output="public", deploymentPath="/shop/", pages=self.pages))

    def parse(self, status=0):
        return parse_build(self.root, json.dumps(self.result).encode(), status, {})

    def test_external_overview_uses_only_selected_files_and_keeps_production(self):
        def snapshot():
            return {p:p.read_bytes() for p in (self.root/"public").rglob("*") if p.is_file()}
        before = snapshot()
        entries = [(p, {"page":{"id":p}}, {"unsupported":[]}) for p in ("about","home","missing")]
        html = preview_index(entries, self.root, self.parse())
        self.assertIn(b'project/public/index.html', html)
        self.assertIn(b'project/public/404.html', html)
        self.assertIn(b'project/public/company/team/index.html', html)
        self.assertNotIn(b'custom-name.html', html)
        self.assertEqual(before, snapshot())
        self.assertNotIn("public/index.html", source_inventory(self.root, None))

    def test_invalid_envelopes(self):
        for key,value in [("schemaVersion",True),("schemaVersion",2),("command","validate"),
                          ("ok",False),("ok",1),("data",None),("diagnostics",{}),
                          ("diagnostics",[{"severity":"error","code":"E","message":"x"}])]:
            with self.subTest(key=key), patch.dict(self.result,{key:value}), self.assertRaises(ValueError):
                self.parse()
        with self.assertRaises(ValueError):
            self.parse(1)
        for raw in (b"{}", b"not-json", b'{"ok":true,"ok":true}'):
            with self.assertRaises(ValueError):
                parse_build(self.root,raw,0,{})

    def test_bad_inventory_or_routing_fails_closed(self):
        for key,value in [("output","dist"),("deploymentPath","//external/"),("pages",self.pages[:-1])]:
            with patch.dict(self.result["data"],{key:value}), self.assertRaises(ValueError):
                self.parse()
        for key,value in [("pageId","about"),("filename","404.html"),("filename","gone.html"),
                          ("filename","../outside.html"),("filename","/absolute.html"),("urlPath",None),
                          ("urlPath","https://example.org/"),("assetBase",None),("components",["a","a"]),
                          ("components",["card",1]),("components","button")]:
            with self.subTest(key=key),patch.dict(self.pages[0],{key:value}), self.assertRaises((ValueError,OSError)):
                self.parse()

    def test_symlinks_and_unsupported_output(self):
        root = self.root
        (root/"public/index.html").unlink()
        (root/"public/index.html").symlink_to(root/"public/404.html")
        with self.assertRaises(ValueError):
            self.parse()
        (root/"alias").symlink_to(root/"public")
        for path in ["alias","assets","../site","a/b","/absolute-output"]:
            write(root/"shorty.config.json", {"paths":{"output":path}})
            with self.assertRaises(ValueError):
                output_dir(root)

    def test_legacy_classic_only(self):
        with self.assertRaisesRegex(ValueError, "assigned routes"):
            legacy_data(self.root)
        self.cfg["site"] = {}
        write(self.root/"shorty.config.json", self.cfg)
        for page in self.pages:
            write(self.root/"public"/(page["pageId"]+".html"), "legacy")
        self.assertIn({"pageId":"home","filename":"home.html"}, legacy_data(self.root)["pages"])
        write(self.root/"data/pages/about/page.json", {"publicPath":"/company/team/"})
        with self.assertRaisesRegex(ValueError, "publicPath"):
            legacy_data(self.root)

    def test_existing_public_path_preserved_or_conflict_reported(self):
        write(self.root/"data/pages/about/page.json", {"publicPath":"/company/team/"})
        cfg = ProjectConfig(self.root, {"mapping":{"adapter":"model-v1"},
                            "compositions":{"demo":{"model":"model.json"}}}, Path("figma"))
        with patch("shorty_figma_importer.project_import.render",return_value=({}, {}, {})):
            write(self.root/"model.json", {"page":{"id":"about"},"pageData":{"title":"New"}})
            model,_ = render_composition(cfg, "demo", self.root)
            self.assertEqual(model["pageData"]["publicPath"], "/company/team/")
            write(self.root/"model.json", {"page":{"id":"about"},"pageData":{"publicPath":"/other/"}})
            with self.assertRaisesRegex(ValueError,"Conflicting publicPath"):
                render_composition(cfg, "demo", self.root)

    def invoke(self, stdout, status):
        write(self.root/"package.json", {"shorty":{"version":"2.2.0","commit":"a"*40}})
        cmd = self.root/"node_modules/.bin/shorty"
        cmd.parent.mkdir(parents=True)
        cmd.write_text("""#!/bin/sh
echo "$@" >> commands
if [ "$1" = build ]; then
  echo "technical warning" >&2
  cat reply
  exit %d
fi
""" % status)
        cmd.chmod(0o700)
        (self.root/"reply").write_text(stdout)
        result = validate_project(self.root,"docker",None,None,5)
        self.assertEqual((self.root/"commands").read_text().splitlines(),["validate","build --format json"])
        return result

    def test_docker_uses_host_node_for_frontend_review(self):
        with patch("shorty_figma_importer.frontend.review_project", return_value={"passed": True}) as review:
            self.assertTrue(self.invoke(json.dumps(self.result), 0)["passed"])
        review.assert_called_once_with(self.root, "node", 5, production=self.result["data"])

    def test_stderr_separate_from_success(self):
        self.assertTrue(self.invoke(json.dumps(self.result),0)["passed"])

    def test_failure_retains_diagnostic_and_never_uses_old_files(self):
        error = dict(severity="error",code="SHORTY_BUILD_FAILED",message="test")
        self.result.update(ok=False,data=None,diagnostics=[error])
        result = self.invoke(json.dumps(self.result),1)
        self.assertFalse(result["passed"])
        self.assertEqual(result["build"]["diagnostics"],[error])

    def test_corrupt_stdout_does_not_trigger_retry(self):
        self.assertFalse(self.invoke("unexpected",0)["passed"])
