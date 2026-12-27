"""Shared post-build HTML/asset review, also used before isolated W/X approval."""
from html.parser import HTMLParser
from pathlib import Path
import json
import os
import re
import subprocess
import signal
from tempfile import TemporaryDirectory
from .frontend_http import check_routes, preview, public_path, local_name
from .regenerate import local_bytes
from urllib.parse import urlsplit, urljoin
from .frontend_contract import contract_check
from .output_contract import read_file
from .build_result import page_file

VOID = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.nodes = []; self.stack = []; self.errors = []
        self.feed(html); self.close()
        if self.stack: self.errors.append('Unclosed tags: ' + ','.join(n['tag'] for n in self.stack))

    def handle_starttag(self, tag, attrs):
        if len(dict(attrs)) != len(attrs): self.errors.append('Duplicate HTML attribute: ' + tag)
        node = {'tag':tag, 'attrs':dict(attrs), 'parents':list(self.stack), 'text':''}
        self.nodes.append(node)
        if tag not in VOID: self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID: self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1]['tag'] != tag:
            self.errors.append('Unexpected closing tag: ' + tag)
            return
        self.stack.pop()

    def handle_data(self, text):
        for node in self.stack: node['text'] += text


def review_html(project, policy, html=None, *, production=None):
    """Pure deterministic structure/function review. Not a full HTML/WCAG validator."""
    contract_check(policy)
    from .frontend_contract import confirmed_target
    for item in policy["interactions"]:
        if item["status"] == "confirmed": confirmed_target(project, item)
    page = policy['pageId']
    output = production["output"] if production else "dist"
    if production:
        route = next((p for p in production["pages"] if p["pageId"]==page), None)
        if not route: raise ValueError(f"No verified production file for page {page}")
    if html is None:
        relative = page_file(production, page)
        html = read_file(project, relative).decode()
    doc = Document(html); errors=[]; warnings=[]; limitations=[]
    def add(collection, code, detail): collection.append({'code':code, 'detail':detail})
    for error in doc.errors: add(errors,'html-structure',error)
    ids={}
    if policy['page']['type']=='page':
        for tag in ('html','head','body'):
            if sum(n['tag']==tag for n in doc.nodes)!=1: add(errors,'document-structure',tag)
    for node in doc.nodes:
        if any(n['tag']=='p' for n in node['parents']) and node['tag'] in {'p','div','section','header','footer','main','ul','ol','h1','h2','h3','h4','h5','h6'}:
            add(errors,'html-nesting','Block element inside paragraph')
        if node['tag'] in ('a','button') and any(n['tag'] in ('a','button') for n in node['parents']):
            add(errors,'html-nesting','Nested interactive elements')
        attrs=node['attrs']; identifier=attrs.get('id')
        if identifier:
            if identifier in ids: add(errors,'duplicate-id',identifier)
            ids[identifier]=node
        if any(key.startswith('on') for key in attrs): add(errors,'inline-event',node['tag'])
        if node['tag']=='script': add(errors,'unverified-script','Script execution has no supported interaction contract')
    for node in doc.nodes:
        for attr in ('aria-labelledby','aria-describedby','for'):
            for identifier in (node['attrs'].get(attr) or '').split():
                if identifier not in ids: add(errors,'missing-id-reference',identifier)
    headings=[n for n in doc.nodes if re.fullmatch(r'h[1-6]',n['tag'])]
    if policy['page']['type']=='page':
        if sum(n['tag']=='main' for n in doc.nodes)!=1: add(errors,'main-count','Full page requires exactly one main')
        if sum(n['tag']=='h1' for n in headings)!=1: add(errors,'h1-count','Full page requires exactly one mapped H1')
        last=0
        for node in headings:
            level=int(node['tag'][1])
            if level>last+1: add(errors,'heading-order',node['tag']+': '+node['text'].strip())
            if not node['text'].strip(): add(errors,'empty-heading',node['tag'])
            last=level
    for tag in policy['page']['requiredLandmarks']:
        if not any(n['tag']==tag for n in doc.nodes): add(errors,'missing-landmark',tag)
    for node in doc.nodes:
        if node['tag']=='main' and any(p['tag']=='main' for p in node['parents']): add(errors,'nested-main','main')
    for item in policy.get('semantics',[]):
        if 'component' in item:
            matches=[n for n in doc.nodes if n['attrs'].get('data-component')==item['component']]
            valid=bool(matches) and all(n['tag']==item['tag'] for n in matches)
        else:
            matches=[n for n in doc.nodes if n['attrs'].get('data-frontend-node')==item['key']]
            valid=len(matches)==1 and matches[0]['tag']==item['tag']
        if not valid:
            add(errors,'semantic-mapping',item['key']);continue
        if item.get('outsideMain') and any(p['tag']=='main' for n in matches for p in n['parents']):
            add(errors,'landmark-scope',item['key'])
    interactions={item['id']:item for item in policy['interactions']}
    wrappers={}
    for key,item in interactions.items():
        matches=[n for n in doc.nodes if n['attrs'].get('data-frontend-interaction')==key]
        if len(matches)!=1: add(errors,'interaction-target',key);continue
        wrappers[key]=matches[0]
        if item.get('componentInstance') and not any(n['attrs'].get('data-layout-key')==item['node'] for n in matches[0]['parents']):
            add(errors,'component-interaction-owner',key)
        if item['status']=='unknown': add(warnings,'unknown-interaction',key+': '+item['reason'])
        if item['status']=='static-preview': add(limitations,'static-preview',key+': '+item['reason'])
        if policy['page']['mode']=='functional' and item['status']!='confirmed':
            add(errors,'incomplete-function',key)
    for node in doc.nodes:
        if 'data-frontend-interaction' in node['attrs'] and node['attrs']['data-frontend-interaction'] not in interactions:
            add(errors,'unmapped-interaction',node['attrs']['data-frontend-interaction'])
        tag=node['tag'];attrs=node['attrs']; ancestors=[*node['parents'],node]
        wrapper=next((n for n in reversed(ancestors) if 'data-frontend-interaction' in n['attrs']),None)
        item=interactions.get(wrapper['attrs']['data-frontend-interaction']) if wrapper else None
        active=(tag=='a' and 'href' in attrs) or tag=='button' or (tag=='form' and 'action' in attrs) or attrs.get('role') in ('button','link')
        if (tag=='button' and 'disabled'in attrs and attrs.get('type')=='submit' and 'formaction'not in attrs
                and item and item['kind']=='form-preview' and item['status']=='static-preview'
                and any(p['tag']=='form' and 'action'not in p['attrs'] for p in node['parents'])):
            active=False
        if active and (not item or item['status']!='confirmed' or tag!='a' or attrs.get('href')!=item.get('target')):
            add(errors,'unverified-interaction',tag+': '+str(attrs.get('href',attrs.get('action',''))))
        if tag in ('input','textarea','select'):
            labelled=bool(attrs.get('aria-label') or attrs.get('aria-labelledby') or any(n['tag']=='label' and (n in node['parents'] or n['attrs'].get('for')==attrs.get('id') and attrs.get('id')) for n in doc.nodes))
            if not labelled: add(errors,'unnamed-control',tag)
            if not item or item['kind']!='form-preview': add(errors,'unmapped-control',tag)
    for key,item in interactions.items():
        if item['status']=='confirmed' and key in wrappers:
            links=[n for n in doc.nodes if n['tag']=='a' and wrappers[key] in n['parents'] and n['attrs'].get('href')==item['target']]
            if len(links)!=1: add(errors,'confirmed-link-rendering',key)
            if item['target'].startswith('#') and item['target'][1:] not in ids: add(errors,'missing-link-fragment',key)
    assets={}; checked=set()
    mount = production.get('deploymentPath', '/') if production else '/'
    document_url = public_path(production, route) if production else '/'
    base = next((n['attrs']['href'] for n in doc.nodes if n['tag']=='base' and n['attrs'].get('href')), '')
    document_url = urljoin(document_url, base)

    def css(text, source):
        text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
        for match in re.finditer(r'''(?:url\(\s*|@import\s+(?!url\())(?:"([^"]+)"|'([^']+)'|([^'"\s)]+))''', text, re.I):
            value = next(x for x in match.groups() if x)
            asset(value, source)

    def asset(value, source=document_url):
        if not value: add(errors,'empty-asset-reference',source);return
        value = value.strip()
        if value.startswith('#') or urlsplit(value).scheme in ('data','blob'): return
        if not value or '\\' in value:
            add(errors,'unsafe-asset',value);return
        url = urlsplit(urljoin(source, value))
        if url.scheme or url.netloc:
            add(warnings,'external-asset',value);return
        try:
            name = local_name(url.path, mount)
            raw = local_bytes(project/output, name)
        except ValueError: add(errors,'unsafe-asset',value);return
        except OSError: add(errors,'missing-asset',value);return
        assets[name]={'bytes':len(raw)}
        if name.lower().endswith('.css') and name not in checked:
            checked.add(name)
            css(raw.decode(), url.path)

    for node in doc.nodes:
        attrs=node['attrs']; tag=node['tag']
        if tag=='img' and 'alt' not in attrs:add(errors,'missing-alt',attrs.get('src',''))
        if tag=='img' and not attrs.get('srcset') and 'src' not in attrs: asset(None)
        if tag in ('img','script','source','audio','video','track','embed','iframe') and 'src' in attrs:
            asset(attrs['src'])
        if tag=='link' and set((attrs.get('rel') or '').lower().split()) & {
                'stylesheet','preload','modulepreload','icon','apple-touch-icon','manifest'} and 'href' in attrs:
            asset(attrs['href'])
        if tag=='link' and 'stylesheet' in (attrs.get('rel') or '').lower().split() and 'href' not in attrs:
            asset(None)
        if tag in ('image','use'): asset(attrs.get('href') or attrs.get('xlink:href'))
        if tag=='video' and 'poster' in attrs: asset(attrs['poster'])
        if tag=='object' and 'data' in attrs: asset(attrs['data'])
        for key in ('srcset','imagesrcset'):
            for match in re.finditer(r'(?:^|,)\s*(data:\S+|[^\s,]+)(?:\s+[^,]*)?',attrs.get(key) or ''):
                asset(match[1])
        if tag=='style': css(node['text'], document_url)
        if attrs.get('style'): css(attrs['style'], document_url)
    return {'format':'shorty-frontend-review','version':1,'pageId':page,'mapping':policy['mapping'],
            'errors':errors,'warnings':warnings,'limitations':limitations,
            'headings':[{'tag':n['tag'],'text':n['text'].strip()} for n in headings],
            'landmarks':{t:sum(n['tag']==t for n in doc.nodes) for t in ('header','nav','main','footer','section')},
            'assets':dict(sorted(assets.items()))}


def run_browser(command, timeout):
    # The temporary journal survives a hard timeout only until we read it here.
    with TemporaryDirectory(prefix='shorty-probe-') as tmp:
        progress = Path(tmp)/'completed.jsonl'
        args = [*command, str(progress)] if len(command)==8 else command
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              start_new_session=True, env={**os.environ, 'TMPDIR':tmp}) as process:
            try:
                stdout, _ = process.communicate(timeout=timeout)
            except BaseException as error:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.communicate()
                if not isinstance(error, subprocess.TimeoutExpired):
                    raise
                reason = 'TimeoutExpired'
            else:
                if not process.returncode:
                    return json.loads(stdout)
                reason = f'Browser process exited with status {process.returncode}'
            completed = []
            if progress.is_file():
                for line in progress.read_bytes().splitlines(keepends=True):
                    if line.endswith(b'\n'):
                        completed.append(json.loads(line))
            for width in json.loads(command[3])[len(completed):]:
                completed.append({'width':width,'status':'not-checked','error':reason})
            return {'status':'not-verified','error':reason,'viewports':completed,'probes':[]}


def review_project(project, node, timeout=60, *, production):
    directory=project/'figma/comparison/frontend'
    if not directory.exists(): return None
    try:
        with preview(project, production) as site:
            checks = check_routes(site)
            result = review_pages(project, node, timeout, production, directory, site, checks)
            result['http'] = checks
            return result
    except (OSError, ValueError) as error:
        return {'passed':False,'pages':[],'errors':[{'code':'http-not-verified','detail':type(error).__name__}]}


def review_pages(project, node, timeout, production, directory, site, checks):
    reports=[]
    home = next((path for path,p in site.routes.items() if p.get('urlPath')=='./'), '')
    probes = [{'path':c['path'],'expected':c['expected']} for c in checks
              if site.error and c['pageId']==site.error['pageId']]
    for path in sorted(directory.glob('*.json')):
        try:
            policy=json.loads(read_file(project,path.relative_to(project).as_posix()))
            report=review_html(project,policy,production=production)
            page=next(p for p in production['pages'] if p['pageId']==policy['pageId'])
            route=public_path(production,page)
            report['production']={'path':route,'filename':page['filename'],'assetBase':page.get('assetBase')}
            for check in checks:
                if check['expected']!=check['actual'] or not check['bodyMatches']:
                    report['errors'].append({'code':'http-route','detail':check['path']})
        except (OSError, ValueError, KeyError, TypeError) as error:
            reports.append({'pageId':path.stem,'passed':False,'status':'failed',
                            'errors':[{'code':'invalid-contract','detail':str(error)}],
                            'warnings':[], 'limitations':[]})
            continue
        command=[str(node),str(Path(__file__).with_name('frontend_browser.mjs')),
                 site.origin+route,json.dumps(policy['page']['viewports']),
                 str(project.parent/'frontend-captures'),policy['pageId'],json.dumps(probes),home]
        try:
            browser=run_browser(command, timeout)
            report['browser']=browser
            samples=[v['http'] for v in browser['viewports'] if 'http' in v]
            if ([v['width'] for v in browser['viewports']]!=policy['page']['viewports']
                    or any(s['path']!=route or s['expected']!=200 for s in samples)
                    or len(samples)!=len(browser['viewports'])
                    or any(v.get('status')=='not-checked' for v in browser['viewports'])
                    or [(s['path'],s['expected']) for s in browser['probes']]!=[(p['path'],p['expected']) for p in probes]):
                browser['status']='not-verified'
            if browser['status']!='verified':
                report['limitations'].append({'code':'browser-not-verified','detail':browser.get('error','Incomplete browser evidence')})
            for sample in browser['probes']:
                if (sample['actual']!=sample['expected'] or sample['errors'] or sample['failures'] or sample['blocked']):
                    report['errors'].append({'code':'browser-resource-or-runtime','detail':sample['path']})
                if not sample['noindex']:
                    report['errors'].append({'code':'missing-noindex','detail':sample['path']})
                if sample['homeLinks']!=browser['probes'][0]['homeLinks']:
                    report['errors'].append({'code':'error-home-link','detail':sample['path']})
            if len(browser['probes'])==len(probes):
                probes=[]
            for viewport in browser['viewports']:
                sample=viewport.get('http')
                unchecked=viewport.get('status')=='not-checked'
                if sample and (sample['errors'] or sample['failures'] or sample['blocked']
                               or (sample['actual']!=200 and not (unchecked and sample['actual'] is None))):
                    report['errors'].append({'code':'browser-resource-or-runtime','detail':route,'width':viewport['width']})
                if unchecked and 'scrollWidth' not in viewport:
                    continue
                multi=policy.get('containerProjection',{}).get('layoutScopes')
                if multi:
                    active={scope['id'] for scope in multi}
                    def scoped(finding):
                        return finding.get('scope') in active or bool(set(finding.get('scopes',[])) & active)
                    for field in ('outliers','contentClips','textClips','textOverflow','collisions','textOverlaps'):
                        if field not in viewport:
                            report['errors'].append({'code':'layout-not-verified','detail':field});continue
                        findings=[f for f in viewport[field] if field!='outliers' or f['effectiveOverflow']]
                        for collection,selected in (('errors',[f for f in findings if scoped(f)]),('limitations',[f for f in findings if not scoped(f)])):
                            if selected:report[collection].append({'code':'scoped-layout-'+field if collection=='errors' else 'legacy-layout-'+field,'detail':str(viewport['width'])+' px','findings':selected})
                    if viewport['scrollWidth']>viewport['clientWidth']:
                        report['limitations'].append({'code':'mixed-page-horizontal-overflow','detail':str(viewport['width'])+' px: '+str(viewport['scrollWidth']-viewport['clientWidth'])+' px; inspect scope findings separately'})
                    if viewport['brokenImages']:report['errors'].append({'code':'broken-image','detail':str(viewport['brokenImages'])})
                    if any(f.get('fallbackSuspected') for f in viewport.get('fontSamples',[])):report['warnings'].append({'code':'font-fallback','detail':str(viewport['width'])+' px','findings':[f for f in viewport['fontSamples'] if f.get('fallbackSuspected')]})
                    if viewport.get('collapsedMedia'):report['errors'].append({'code':'collapsed-media','detail':str(viewport['width'])+' px','findings':viewport['collapsedMedia']})
                else:
                    overflow=viewport['scrollWidth']-(viewport.get('clientWidth',viewport['width']) if policy.get('containerProjection') or policy.get('fluidLayout') else viewport['width'])
                    if overflow > (0 if policy.get('containerProjection') or policy.get('fluidLayout') else 1):
                        finding={'code':'horizontal-overflow','detail':f"{viewport['width']} px: {overflow} px horizontal overflow",'measurement':viewport}
                        collection='errors' if policy.get('containerProjection') or policy.get('fluidLayout') or policy['page']['mode']=='functional' or viewport['width']==policy['page']['referenceViewport'] else 'limitations'
                        report[collection].append(finding)
                    if viewport['brokenImages']:report['errors'].append({'code':'broken-image','detail':str(viewport['brokenImages'])})
                    if any(f.get('fallbackSuspected') for f in viewport.get('fontSamples',[])):report['warnings'].append({'code':'font-fallback','detail':str(viewport['width'])+' px','findings':[f for f in viewport['fontSamples'] if f.get('fallbackSuspected')]})
                    if viewport.get('collapsedMedia'):report['errors'].append({'code':'collapsed-media','detail':str(viewport['width'])+' px','findings':viewport['collapsedMedia']})
                    if policy.get('containerProjection') or policy.get('fluidLayout'):
                        for field in ('outliers','contentClips','textClips','textOverflow','collisions', *(['textOverlaps'] if 'textOverlaps' in viewport or policy.get('fluidLayout') else [])):
                            if field not in viewport:
                                report['errors'].append({'code':'layout-not-verified','detail':field})
                            elif (any(x['effectiveOverflow'] for x in viewport[field]) if field=='outliers' else viewport[field]):
                                report['errors'].append({'code':'projected-layout-'+field,'detail':str(viewport['width'])+' px', 'findings':viewport[field]})
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
            report['browser']={'status':'not-verified','viewports':[
                {'width':width,'status':'not-checked','error':type(error).__name__} for width in policy['page']['viewports']]}
            report['limitations'].append({'code':'browser-not-verified','detail':type(error).__name__})
        complete=report['browser'].get('status')=='verified'
        report['passed']=not report['errors'] and complete
        if policy.get('containerProjection',{}).get('layoutScopes'):
            report['scopesPassed']=report['passed']
            legacy_failures=[f for f in report['limitations'] if f['code'].startswith('legacy-layout-') or f['code']=='mixed-page-horizontal-overflow']
            report['legacyLayoutStatus']='failed' if legacy_failures else 'passed'
            report['passed']=report['passed'] and not legacy_failures  # Known-broken full page.
        views=report['browser']['viewports']
        stable=bool(views) and all(v.get('screenshot',{}).get('status')=='stable' and v['screenshot'].get('saved') is True for v in views)
        report['baselineEligible']=report['passed'] and stable
        if any(v.get('screenshot',{}).get('status') in ('unstable','failed') for v in views):
            report['limitations'].append({'code':'visual-review-required','detail':'Check per-viewport screenshot evidence manually'})
        report['status']='failed' if report['errors'] else 'not-verified' if not complete else 'passed-with-limitations' if report['limitations'] or report['warnings'] else 'passed'
        if report.get('scopesPassed') and report.get('legacyLayoutStatus')=='failed':
            report['status']='scopes-passed-full-page-blocked'
        reports.append(report)
    return {'passed':bool(reports) and all(r['passed'] for r in reports),'pages':reports,
            'visualReviewRequired':any(item['code']=='visual-review-required' for r in reports for item in r['limitations'])}
