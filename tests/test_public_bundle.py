"""Original synthetic safety/regeneration tests, no private reference inputs."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json,shutil,unittest
from shorty_figma_importer.composition import render
from shorty_figma_importer.output_contract import read_bundle,stage_bundle,read_file,parse_json
from shorty_figma_importer.regenerate import plan
ROOT=Path(__file__).resolve().parents[1]/'examples/synthetic'

class PublicBundleTests(unittest.TestCase):
 def model(self):return json.loads((ROOT/'figma/model.json').read_bytes())
 def test_deterministic_real_renderer_output(self):
  first=render(self.model(),ROOT);self.assertEqual(first,render(self.model(),ROOT));self.assertEqual(first[2]['instanceOrder'],['greeting'])
  self.assertIn(b"component('demo-text'",first[1]['pages/demo/demo.tpl'])
 def test_bundle_roundtrip_and_tamper(self):
  manifest,payload,_=render(self.model(),ROOT)
  with TemporaryDirectory() as t:
   bundle=Path(t)/'bundle';stage_bundle(bundle,ROOT,manifest,payload)
   self.assertEqual(read_bundle(bundle,ROOT),(manifest,payload))
   (bundle/'payload/pages/demo/demo.tpl').write_text('tampered')
   with self.assertRaises(ValueError):read_bundle(bundle,ROOT)
 def test_existing_destination_is_not_overwritten(self):
  manifest,payload,_=render(self.model(),ROOT)
  with TemporaryDirectory() as t:
   bundle=Path(t)/'bundle';bundle.mkdir();(bundle/'keep.txt').write_text('keep')
   with self.assertRaises((ValueError,OSError)):stage_bundle(bundle,ROOT,manifest,payload)
   self.assertEqual((bundle/'keep.txt').read_text(),'keep')
 def test_resource_checksum_and_path_fail_closed(self):
  for prop,value in [('sha256','0'*64),('source','../escape.tpl')]:
   model=self.model();model['resources'][0][prop]=value
   with self.subTest(prop=prop),self.assertRaises(ValueError):render(model,ROOT)
 def test_duplicate_instances_are_rejected(self):
  model=self.model();leaf=deepcopy(model['root']);model['root']={'key':'wrapper','kind':'container','geometry':leaf['geometry'],'origins':leaf['origins'],'attrs':{'class':'demo'},'selector':'.demo','style':{},'children':[leaf,deepcopy(leaf)]}
  model['root']['children'][1]['key']='second'
  with self.assertRaises(ValueError):render(model,ROOT)
 def test_x_detects_local_conflict_without_modifying_sources(self):
  with TemporaryDirectory() as t:
   t=Path(t);project=t/'project';shutil.copytree(ROOT,project)
   manifest,payload,_=render(self.model(),project);bundle=t/'base';stage_bundle(bundle,project,manifest,payload)
   local=t/'local';local.mkdir()
   for name,data in payload.items():p=local/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
   incoming=self.model();incoming['instances']['greeting']['data']['text']='Incoming content'
   m,f,_=render(incoming,project);other=t/'incoming';stage_bundle(other,project,m,f)
   target=local/'data/pages/demo/components/greeting.json';target.write_text('{"text":"Local content"}\n');before=target.read_bytes()
   report,writes,deletes=plan(bundle,project,other,project,local)
   self.assertTrue(any(g['status']=='blocked' for g in report['groups']));self.assertEqual(target.read_bytes(),before)
 def test_json_duplicate_keys_and_symlinks_are_rejected(self):
  with self.assertRaises(ValueError):parse_json(b'{"key":1,"key":2}')
  with TemporaryDirectory() as t:
   p=Path(t);(p/'source').write_text('safe');(p/'link').symlink_to('source')
   with self.assertRaises(ValueError):read_file(p,'link')
