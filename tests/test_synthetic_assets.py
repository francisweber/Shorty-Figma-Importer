"""Original, programmatically constructed assets; no Figma/media dependency."""
import hashlib,struct,zlib,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from shorty_figma_importer.asset_resolver import AssetStore

def pixel():
 def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
 return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(b'\x00\x20\x40\x60\xff'))+chunk(b'IEND',b'')

class SyntheticAssets(unittest.TestCase):
 def test_original_png_and_svg_deduplicate_and_preserve_bytes(self):
  with TemporaryDirectory() as t:
   store=AssetStore(Path(t))
   for fmt,data in [('png',pixel()),('svg',b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><path d="M0 0h1v1H0z"/></svg>')]:
    options=dict(file_format=fmt,expected_sha256=hashlib.sha256(data).hexdigest(),size=[1,1])
    a=store.stage(data,**options);self.assertEqual(store.stage(data,**options),a);self.assertEqual(store.files[a],data)
   self.assertEqual(len(store.files),2)
 def test_corruption_unsafe_name_and_dimensions_are_rejected(self):
  with TemporaryDirectory() as t:
   data=pixel();store=AssetStore(Path(t));base=dict(file_format='png',expected_sha256=hashlib.sha256(data).hexdigest(),size=[1,1])
   for change in [dict(expected_sha256='0'*64),dict(size=[2,2]),dict(name='../escape.png')]:
    with self.subTest(change=change),self.assertRaises(ValueError):store.stage(data,**{**base,**change})
