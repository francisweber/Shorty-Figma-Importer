"""Loopback-only acceptance of synthetic production files (no Core build required)."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import socket
import subprocess
import unittest

from shorty_figma_importer import frontend
from shorty_figma_importer.frontend_http import preview, check_routes

NODE = os.environ.get('SHORTY_NODE', 'node')
SCRIPT = Path(frontend.__file__).with_name('frontend_browser.mjs')
ICON = '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12"><circle r="10"/></svg>'


def synthetic_font():
    """Original TrueType fixture. One rectangular glyph for T and an empty .notdef."""
    from struct import pack, unpack

    def padded(data):
        return data + bytes(-len(data) % 4)

    def checksum(data):
        raw = padded(data)
        return sum(unpack('>' + 'I' * (len(raw) // 4), raw)) & 0xffffffff

    # Format 4 character map, simple contour and short offsets.
    glyph = pack('>5h2H4B8h', 1, 0, 0, 400, 700, 3, 0, 1, 1, 1, 1,
                 0, 0, 400, 0, 0, 700, 0, -700)
    label = 'Test'.encode('utf-16-be')
    tables = {
        'head': pack('>4I2H16x4h2H3h', 65536, 65536, 0, 0x5f0f3cf5, 3, 1000,
                     0, 0, 400, 700, 0, 8, 2, 0, 0),
        'hhea': pack('>I3hH6h10xH', 65536, 800, -200, 0, 500, 0, 100, 400, 1, 0, 0, 2),
        'maxp': pack('>I6H16x', 65536, 2, 4, 1, 0, 0, 1),
        'hmtx': pack('>4H', 500, 0, 500, 0),
        'loca': pack('>3H', 0, 0, len(glyph)//2),
        'glyf': glyph,
        'cmap': pack('>4HI16H', 0, 1, 3, 1, 12, 4, 32, 0, 4, 4, 1, 0,
                     84, 65535, 0, 84, 65535, 65536-83, 1, 0, 0),
        'OS/2': pack('>HhHH50x4sHHH3hHH', 0, 500, 400, 5, b'TEST', 64, 84, 84,
                     800, -200, 0, 800, 200),
        'post': pack('>I28x', 196608),
        'name': pack('>3H', 0, 4, 54) + b''.join(
            pack('>6H', 3, 1, 1033, key, len(label), 0) for key in (1, 2, 4, 6)) + label,
    }
    directory = pack('>I4H', 65536, 10, 128, 3, 32)
    payload = b''
    for key, table in sorted(tables.items()):
        offset = 172 + len(payload)
        if key == 'head':
            adjustment = offset + 8
        directory += pack('>4sIII', key.encode(), checksum(table), offset, len(table))
        payload += padded(table)
    font = directory + payload
    check = (0xb1b0afba - checksum(font)) & 0xffffffff
    return font[:adjustment] + pack('>I', check) + font[adjustment+4:]


def get(site, path, method='GET'):
    conn = HTTPConnection(site.host, timeout=3)
    try:
        conn.request(method, path)
        response = conn.getresponse()
        return response.status, response.getheader('Content-Type'), response.read()
    finally:
        conn.close()


def inventory(folder):
    return {f.relative_to(folder): sha256(f.read_bytes()).digest()
            for f in folder.rglob('*') if f.is_file()}


class HttpTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/'project'
        self.dist = self.root/'dist'
        self.nested = self.dist/'one/two/index.html'
        self.nested.parent.mkdir(parents=True)
        self.nested.write_text('<main>Nested</main>')
        (self.dist/'index.html').write_text('Home')
        (self.dist/'home.html').write_text('Classic')
        (self.dist/'404.html').write_text('<meta name="robots" content="noindex"><a href="/p/">Home</a>')
        self.data = {'output':'dist','deploymentPath':'/p/', 'pages':[
            {'pageId':'home','urlPath':'./','filename':'index.html','assetBase':''},
            {'pageId':'example','urlPath':'one/two/','filename':'one/two/index.html','assetBase':'../../'},
            {'pageId':'missing','urlPath':None,'filename':'404.html','assetBase':'/p/'}]}
        self.contract = self.root/'figma/comparison/frontend/example.json'
        self.contract.parent.mkdir(parents=True)
        self.policy = {'format':'shorty-frontend-quality','version':1,'pageId':'example',
                       'mapping':{'path':'explicit.json','sha256':'0'*64},
                       'page':{'type':'fragment','mode':'static-reference','referenceViewport':390,
                               'viewports':[390],'requiredLandmarks':['main']},
                       'interactions':[], 'semantics':[]}
        self.contract.write_text(json.dumps(self.policy))

    def test_parallel_mounts_ephemeral_and_closed_on_exception(self):
        with self.assertRaisesRegex(RuntimeError,'abort'):
            with preview(self.root,self.data) as a, preview(self.root,self.data) as b:
                self.assertNotEqual(a.host,b.host)
                self.assertRegex(a.host,r'^127\.0\.0\.1:\d+$')
                self.assertEqual(get(a,'/p/')[2],b'Home')
                self.assertEqual(get(b,'/p/one/two/')[2],b'<main>Nested</main>')
                raise RuntimeError('abort')
        for site in a,b:
            with self.assertRaises(OSError):
                get(site,'/p/')

    def test_confinement_and_read_only(self):
        (self.root/'secret').write_text('private')
        (self.dist/'escape').symlink_to(self.root)
        (self.dist/'file').symlink_to(self.root/'secret')
        (self.dist/'validation.json').write_text('private')
        with preview(self.root,self.data) as site:
            for path in ('/index.html','/p/../secret','/p/%2e%2e/secret','/p/%2Fsecret','/p/one/',
                         '/p/escape/secret','/p/file','/p/validation.json','/p/.git/config',
                         '/p/figma/mapping.json','/p/node_modules/package.json','/p/bundles/'):
                status,_,body = get(site,path)
                self.assertEqual(status,404,path)
                self.assertNotIn(b'private',body)
                self.assertNotIn(b'Index of',body)
            self.assertEqual(get(site,'/p/','HEAD')[2],b'')
            self.assertEqual(get(site,'/p/','PUT')[0],501)
        for bad in ('..','.', 'figma','components','other','dist/one'):
            with self.assertRaises(ValueError), preview(self.root,dict(self.data,output=bad)):
                self.fail('unexpected mount')

    def test_status_and_legacy(self):
        with preview(self.root,self.data) as site:
            checks=check_routes(site)
            self.assertEqual([x['actual'] for x in checks],[200]*3+[404]*4)
            self.assertTrue(all(x['bodyMatches'] for x in checks))
            self.assertEqual(get(site,'/p/x/y.html')[2],get(site,'/p/404.html')[2])
            self.assertEqual(get(site,'/p/img.svg')[2],b'')
        legacy={'output':'dist','pages':[{'pageId':'home','filename':'home.html'}]}
        with preview(self.root,legacy) as site:
            self.assertEqual(get(site,'/home.html')[2],b'Classic')
            self.assertEqual(get(site,'/not-here')[2],b'')
            self.assertEqual(check_routes(site)[0]['path'],'/home.html')

    def media(self):
        (self.dist/'css').mkdir()
        (self.dist/'a b.svg').write_text(ICON)
        (self.dist/'font.ttf').write_bytes(synthetic_font())
        (self.dist/'css/test.css').write_text('''@font-face{font-family:Test;src:url(../font.ttf?v=1)}
          main{background-image:url("../a%20b.svg#test");font-family:Test}''')
        self.nested.write_text('''<!doctype html><link rel="icon" href="/p/a%20b.svg">
          <link rel="stylesheet" href="../../css/test.css?version=1">
          <main>Text<picture><source srcset="/p/a%20b.svg 1x, ../../a%20b.svg 2x">
          <img alt="" src="../../a%20b.svg"></picture></main>''')

    def test_static_and_actual_resources_error_documents_and_isolation(self):
        self.media()
        before=inventory(self.dist)
        review=frontend.review_project(self.root,NODE,production=self.data)
        self.assertTrue(review['passed'],str(review)[:1700])
        page=review['pages'][0]
        self.assertEqual(set(page['assets']),{'font.ttf','a b.svg','css/test.css'})
        self.assertEqual(page['production']['assetBase'],'../../')
        browser=page['browser']
        self.assertTrue(all(p['noindex'] and p['homeLinks']==1 for p in browser['probes']))
        self.assertEqual([p['actual'] for p in browser['probes']],[200,404,404,404])
        self.assertIn('loaded',[f['status'] for f in browser['viewports'][0]['fontFaces']])
        rows=browser['viewports'][0]['http']['resources']
        self.assertTrue({'Font','Stylesheet','Image'} <= {r['type'] for r in rows},rows)
        self.assertNotIn('127.0.0.1:',json.dumps(review))
        self.assertEqual(before,inventory(self.dist))

    def test_noindex_and_error_relative_home_link(self):
        (self.dist/'404.html').write_text('<a href="./">Home</a>')
        result=frontend.review_project(self.root,NODE,production=self.data)
        self.assertFalse(result['passed'])
        self.assertEqual({e['code'] for e in result['pages'][0]['errors']},{'missing-noindex','error-home-link'})

    def test_missing_asset_and_invalid_mount_even_for_unselected_variant(self):
        self.media()
        (self.dist/'font.ttf').unlink()
        with self.nested.open('a') as f:
            f.write('<img alt="" src="/p/a%20b.svg" srcset="/a%20b.svg 4x">')
        result=frontend.review_project(self.root,NODE,production=self.data)
        self.assertFalse(result['passed'])
        page=result['pages'][0]
        self.assertTrue({'missing-asset','unsafe-asset','browser-resource-or-runtime'} <= {e['code'] for e in page['errors']})
        self.assertIn(404,[r.get('status') for r in page['browser']['viewports'][0]['http']['failures']])

    def probe(self, folder, timeout=30):
        with preview(self.root,self.data) as site:
            return frontend.run_browser([NODE,str(SCRIPT),site.origin+'/p/one/two/','[390]',str(folder),'example'],timeout)

    def test_parallel_browser_screenshots(self):
        self.media()
        paths=[self.root.parent/name for name in ('one','two')]
        with ThreadPoolExecutor(2) as pool:
            a,b=pool.map(self.probe,paths)
        self.assertEqual(a,b)
        self.assertTrue(inventory(paths[0]))
        self.assertEqual(inventory(paths[0]),inventory(paths[1]))

    def test_dynamic_modules_blocked_origins_and_runtime_errors(self):
        with socket.socket() as trap:
            trap.bind(('127.0.0.1',0))
            trap.listen()
            trap.settimeout(.1)
            (self.dist/'child.js').write_text('console.error("module diagnostic");throw Error("probe error")')
            (self.dist/'main.js').write_text('import "./child.js"')
            self.nested.write_text(f'''<script type="module" src="../../main.js"></script>
                <img src="https://example.invalid/x.png"><script>
                new Image().src="http://127.0.0.1:{trap.getsockname()[1]}/other";</script>''')
            result=self.probe(self.root.parent/'diagnostics')['viewports'][0]['http']
            with self.assertRaises(socket.timeout):
                trap.accept()
        self.assertIn('/p/child.js',[r['url'] for r in result['resources']])
        self.assertIn('module diagnostic',result['errors'])
        self.assertIn('probe error',str(result['errors']))
        self.assertIn('https://example.invalid/x.png',result['blocked'])
        self.assertIn('/other',str(result['blocked']))

    def test_timeout_is_not_a_pass(self):
        self.nested.write_text('<main>Waiting</main><script>while(true){}</script>')
        result=frontend.review_project(self.root,NODE,timeout=2,production=self.data)
        self.assertFalse(result['passed'])
        self.assertIn({'code':'browser-not-verified','detail':'TimeoutExpired'},result['pages'][0]['limitations'])

    def motion_review(self, content, widths=(390,), timeout=60):
        self.nested.write_text('<!doctype html><main data-fluid-role="content"><section>'
                               + content + '</section></main>')
        self.policy['page']['viewports']=list(widths)
        self.contract.write_text(json.dumps(self.policy))
        before=inventory(self.dist)
        review=frontend.review_project(self.root,NODE,timeout=timeout,production=self.data)
        self.assertEqual(before,inventory(self.dist))
        return review['pages'][0]

    def test_static_screenshot_is_stable(self):
        page=self.motion_review('Static')
        self.assertTrue(page['baselineEligible'])
        shot=page['browser']['viewports'][0]['screenshot']
        self.assertEqual(shot['status'],'stable')
        self.assertIn(shot['attempts'],(2,3,4))
        self.assertTrue(shot['saved'])

    def test_css_motion_does_not_invalidate_technical_evidence(self):
        for animation in ('1s infinite alternate','12s both'):
            with self.subTest(animation=animation):
                page=self.motion_review('<style>@keyframes slide{from{transform:translateX(0)}'
                    'to{transform:translateX(300px)}} i{display:block;width:40px;height:40px;'
                    'background:teal;animation:slide linear '+animation+'}</style><i></i>')
                self.assertTrue(page['passed'])
                self.assertFalse(page['baselineEligible'])
                self.assertIn('visual-review-required',[e['code'] for e in page['limitations']])
                view=page['browser']['viewports'][0]
                self.assertEqual(view['screenshot'],{'status':'unstable','attempts':4,'saved':True})
                self.assertEqual(view['http']['actual'],200)
                self.assertTrue(view['componentRoots'])
                self.assertTrue((self.root.parent/'frontend-captures/example-390.png').read_bytes().startswith(b'\x89PNG'))

    def test_animated_svg_between_static_viewports(self):
        (self.dist/'animated.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="90">'
            '<circle r="30" cy="40"><animate attributeName="cx" values="40;260;40" dur="1s" repeatCount="indefinite"/></circle></svg>')
        page=self.motion_review('<picture><source media="(min-width:1200px)" srcset="../../animated.svg">'
                                '<img alt="" src="data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22%20width=%2220%22%20height=%2220%22/%3E"></picture>',
                                (390,1440,768))
        self.assertTrue(page['passed'],page['errors'])
        views=page['browser']['viewports']
        self.assertEqual([v['width'] for v in views],[390,1440,768])
        self.assertEqual([v['screenshot']['status'] for v in views],['stable','unstable','stable'])
        self.assertTrue(all(v['componentRoots'] and v['http']['actual']==200 for v in views))
        self.assertEqual([[r.get('status') for r in v['http']['resources'] if r['url']=='/p/animated.svg']
                          for v in views],[[],[200],[]])
        self.assertEqual(len(inventory(self.root.parent/'frontend-captures')),3)
        self.assertFalse(page['baselineEligible'])

    def test_resize_keeps_only_current_document_svg_failure(self):
        # The old and new documents can both request this URL on the switch to wide.
        page=self.motion_review('<picture><source media="(min-width:1200px)" srcset="../../missing.svg">'
                                '<img alt="" src="data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22/%3E"></picture>',
                                (768,1440,390))
        self.assertFalse(page['passed'])
        self.assertFalse(page['baselineEligible'])
        views=page['browser']['viewports']
        self.assertEqual([v['status'] for v in views],['verified']*3,views)
        self.assertEqual([v['http']['errors'] for v in views],[[],[],[]])
        self.assertEqual([[(r['url'],r.get('status')) for r in v['http']['failures']]
                          for v in views],[[],[('/p/missing.svg',404)],[]])
        self.assertEqual([e['width'] for e in page['errors'] if e['code']=='browser-resource-or-runtime'],[1440])
        self.assertTrue(all(v['screenshot']['status']=='stable' for v in views))

    def test_continuous_js_and_video_stream(self):
        page=self.motion_review('''<video autoplay muted playsinline></video><p></p><script>
            const c=document.createElement('canvas'), ctx=c.getContext('2d');
            document.querySelector('video').srcObject=c.captureStream(30);
            setInterval(()=>{ctx.fillStyle='hsl('+Math.floor(performance.now()/4)+' 80% 50%)';
             ctx.fillRect(0,0,300,150);document.querySelector('p').textContent=Date.now()},20)
            </script>''')
        self.assertEqual([e['code'] for e in page['errors']],['unverified-script'])
        view=page['browser']['viewports'][0]
        self.assertEqual(view['screenshot']['status'],'unstable')
        self.assertEqual(view['http']['errors'],[])

    def test_moving_broken_page_keeps_all_diagnostics(self):
        page=self.motion_review('''<style>body{margin:0}main{width:2050px}
            @keyframes paint{from{background:red}to{background:blue}}
            section{animation:paint 1s linear infinite}</style>Broken
            <script>new Image().src="missing.svg";console.error('test console');
            throw Error('test exception')</script>''')
        self.assertFalse(page['passed'])
        self.assertTrue({'horizontal-overflow','browser-resource-or-runtime','unverified-script'}
                        <= {e['code'] for e in page['errors']})
        view=page['browser']['viewports'][0]
        self.assertEqual(view['screenshot']['status'],'unstable')
        self.assertEqual(view['scrollWidth'],2050)
        self.assertEqual(view['http']['actual'],200)
        self.assertIn('test exception',str(view['http']['errors']))
        self.assertIn('test console',view['http']['errors'])
        self.assertIn(('/p/one/two/missing.svg',404),[(r['url'],r.get('status')) for r in view['http']['failures']])

    def test_png_write_failure_is_local_and_not_a_baseline(self):
        folder=self.root.parent/'frontend-captures'
        (folder/'example-390.png').mkdir(parents=True)
        page=self.motion_review('Static',(390,768))
        a,b=page['browser']['viewports']
        self.assertTrue(page['passed'])
        self.assertFalse(page['baselineEligible'])
        self.assertEqual(a['screenshot']['status'],'failed')
        self.assertIn('PNG write failed',a['screenshot']['error'])
        self.assertTrue(a['componentRoots'])
        self.assertEqual(b['screenshot']['status'],'stable')

    def test_timeout_preserves_first_viewport_and_marks_remaining_unchecked(self):
        page=self.motion_review('<script>if(innerWidth===1440)while(true){}</script>',(390,1440,768),5)
        self.assertFalse(page['passed'])
        self.assertEqual(page['browser']['status'],'not-verified')
        first,second,third=page['browser']['viewports']
        self.assertTrue(first['componentRoots'])
        self.assertEqual(first['screenshot']['status'],'stable')
        self.assertEqual([second['status'],third['status']],['not-checked']*2)
        self.assertEqual(second['error'],'TimeoutExpired')
