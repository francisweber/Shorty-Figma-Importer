"""Opt-in orchestration of existing import, native validation and browser evidence.

A review report is neither a new import manifest nor authorization to replace files.
"""
from copy import deepcopy
from pathlib import Path
import re
from math import isfinite
import subprocess
from .approve import validate_project
from .build_result import page_file
from .normalize import load_snapshot
from .output_contract import (read_file,parse_json,json_bytes,digest,checked,validate_evidence,file_set,read_bundle)
from .project_import import import_project,render_composition,write_new

STATUSES={'passed','failed','not-checked','decision-required'}


def outcome(status,reason=None,**details):
    if status not in STATUSES:raise ValueError('Unknown preflight status')
    return {'status':status,**({'reason':reason} if reason else {}),**details}


def aggregate(checks):
    states=[c['status'] for c in checks]
    return 'failed' if 'failed' in states else 'not-checked' if not states or 'not-checked' in states else 'decision-required' if 'decision-required' in states else 'passed'


def prepare_review(config,composition):
    config_raw=read_file(config.root,'shorty.figma.json')
    if parse_json(config_raw)!=config.data:raise ValueError('Project configuration changed after loading')
    mapping=config.data.get('responsivePreflight',{})
    if not isinstance(mapping,dict) or composition not in mapping or not isinstance(mapping[composition],str):
        raise ValueError('Responsive preflight needs responsivePreflight.<composition> review configuration')
    path=mapping[composition];raw=read_file(config.root,path);review=parse_json(raw)
    if (set(review)!={'format','version','projectId','viewports','knownVisualIssues'} or
            review['format']!='shorty-responsive-review' or type(review['version']) is not int or review['version']!=1
            or not isinstance(review['projectId'],str) or not re.fullmatch(r'[a-z][a-z0-9-]*',review['projectId'])):
        raise ValueError('Unsupported responsive review contract')
    widths=review['viewports']
    if not isinstance(widths,list) or not widths or len(set(widths))!=len(widths) or any(type(w) is not int or not 320<=w<=7680 for w in widths):
        raise ValueError('Invalid review viewports')
    model,(manifest,_,_)=render_composition(config,composition,config.root)
    frontend=model.get('frontend',{});rules=frontend.get('containerProjection',{}).get('reflow',[])
    if not rules or not model.get('preflight',{}).get('rulesApplied'):
        raise ValueError('Responsive preflight needs explicitly approved executable responsive rules')
    configured=frontend['page']['viewports']
    required=set(widths)|{w for rule in rules for w in (rule['breakpoint']-1,rule['breakpoint'],rule['breakpoint']+1)}
    if not required<=set(configured):raise ValueError('Frontend browser policy omits required preflight/boundary viewports')
    captures={e['id']:load_snapshot(config.root/e['path']) for e in model['evidence'] if e['kind']=='snapshot'}
    texts=[];order=[];unsupported=[]
    def collect(n,owner=None):
        if n['kind']!='component':
            for origin in n.get('origins',[]):
                for id in origin['nodes']:
                    if id not in order:order.append(id)
                    if origin['snapshot'] in captures and captures[origin['snapshot']].nodes[id]['type']=='TEXT':owner=(origin['snapshot'],id)
        if n['kind']=='component' and owner:
            snapshot,id=owner;source=captures[snapshot].nodes[id];data=model['instances'][n['instance']]['data'];runs=source.get('runs')
            sizes={r.get('fontSize') for r in runs or [] if isinstance(r,dict)}
            if len(sizes)!=1 or any(type(size) not in (int,float) or not isfinite(size) or size<=0 for size in sizes) or not isinstance(data.get('text'),str):
                unsupported.append({'nodeId':id,'reason':'No supported uniform captured font/text binding'})
            else:
                texts.append({'nodeId':id,'text':data['text'].replace('\u2028','\n'),'fontSize':next(iter(sizes)),
                              'resize':captures[snapshot].metadata(id,'textAutoResize').get('value')})
        for c in n.get('children',[]):collect(c,owner)
    collect(model['root'])
    if not isinstance(review['knownVisualIssues'],list):raise ValueError('Visual issues must be a list')
    seen=set()
    for item in review['knownVisualIssues']:
        if (not isinstance(item,dict) or set(item)!={'id','nodeId','description','evidence'} or not isinstance(item['id'],str)
                or not re.fullmatch(r'[a-z][a-z0-9-]*',item['id']) or item['id'] in seen
                or item['nodeId'] not in order or not isinstance(item['description'],str) or not item['description'].strip()):
            raise ValueError('Invalid known visual issue scope')
        seen.add(item['id']);validate_evidence([item['evidence']]);checked(read_file(config.root,item['evidence']['path']),item['evidence'])
    return {'composition':composition,'configSha256':digest(config_raw),'path':path,'sha256':digest(raw),'review':review,'model':model,'manifest':manifest,
            'texts':texts,'order':order,'unsupported':unsupported,'viewports':configured,'captures':captures}


def build_checks(validation,project):
    steps=validation.get('steps',[])
    if not isinstance(steps,list):steps=[]
    build = ['build', '--format', 'json'] if validation.get('build', {}).get('schemaVersion') == 1 else ['build']
    expected = [['component:validate',p.name] for p in sorted((project/'components').iterdir()) if p.is_dir()]
    expected.extend([['validate'], build])
    results=[]
    for command in expected:
        matches=[s for s in steps if s.get('command')==command]
        results.append(outcome('not-checked' if len(matches)!=1 else 'passed' if type(matches[0].get('result')) is int and matches[0]['result']==0 else 'failed',command=command))
    return outcome(aggregate(results),steps=results)


def evaluate_viewport(v,prepared):
    checks={};width=v['width'];required=('clientWidth','scrollWidth','geometry','textMetrics','outliers','contentClips','textClips','textOverflow','collisions','brokenImages')
    if any(k not in v for k in required) or any(not isinstance(v[k],list) for k in required if k not in ('clientWidth','scrollWidth')):
        return {'width':width,'status':'not-checked','checks':{'browserEvidence':outcome('not-checked','Incomplete browser metrics')}}
    checks['horizontalOverflow']=outcome('passed' if v['scrollWidth']<=v['clientWidth'] else 'failed')
    checks['clippingAndCollisions']=outcome('failed' if any(v[k] for k in ('contentClips','textClips','textOverflow','collisions','brokenImages')) or any(o.get('effectiveOverflow',True) for o in v['outliers']) else 'passed')
    def box_valid(b):
        return isinstance(b,dict) and all(type(b.get(k)) in (int,float) and isfinite(b[k]) for k in ('x','y','width','height'))
    if any(not isinstance(g,dict) or not isinstance(g.get('box'),list) or len(g['box'])!=4 or any(type(x) not in (int,float) or not isfinite(x) for x in g['box']) for g in v['geometry']):
        return {'width':width,'status':'not-checked','checks':{'browserEvidence':outcome('not-checked','Incomplete geometry')}}
    actual=v['textMetrics'];expected=prepared['texts'];ids=[t['nodeId'] for t in expected]
    metrics_available=all(isinstance(t,dict) and box_valid(t.get('box')) and box_valid(t.get('containerBox')) and all(k in t for k in ('nodeId','text','fontSize','fontLoaded','lineCount','whiteSpace','box','containerBox')) for t in actual)
    selected=[t for t in actual if isinstance(t,dict) and t.get('nodeId') in ids]
    if not metrics_available or not expected or prepared['unsupported']:
        checks['typography']=outcome('not-checked','Missing or unsupported source/text metrics')
        checks['textFlow']=outcome('not-checked','Missing or unsupported text metrics')
        checks['contentOrder']=outcome('not-checked','Text identity not verified')
    else:
        text_order=[t['nodeId'] for t in selected]==ids
        content=text_order and all(a['text']==e['text'] for a,e in zip(selected,expected))
        geometry_order=[n['node'] for n in v['geometry'] if n.get('node') in prepared['order']]==prepared['order']
        checks['contentOrder']=outcome('passed' if content and geometry_order else 'failed')
        checks['typography']=outcome('passed' if text_order and all(t['fontLoaded'] is True and t['fontSize']==f"{e['fontSize']:g}px" for t,e in zip(selected,expected)) else 'failed')
        flowing=[(a,e) for a,e in zip(selected,expected) if e['resize']=='HEIGHT'] if text_order else []
        flow_ok=bool(flowing) and all(a['whiteSpace'] in ('normal','pre-wrap','pre-line','break-spaces') and type(a['lineCount']) is int and a['lineCount']>=1 and a['box']['height']>0 and a['containerBox'] is not None and a['box']['y']+a['box']['height']<=a['containerBox']['y']+a['containerBox']['height']+.5 and a['box']['x']+a['box']['width']<=a['containerBox']['x']+a['containerBox']['width']+.5 for a,e in flowing)
        checks['textFlow']=outcome('passed' if flow_ok else 'failed' if flowing else 'not-checked')
    geometry={g['node']:g['box'] for g in v['geometry']};columns=[]
    for rule in prepared['model']['frontend']['containerProjection']['reflow']:
        tree=prepared['model']['frontend']['containerProjection']['sizingTree']['bindings'];child_ids=[tree[k] for k in rule['children']]
        if any(id not in geometry for id in child_ids):columns.append(outcome('not-checked','Column geometry missing'));continue
        a,b=[geometry[id] for id in child_ids];count=1 if width<rule['breakpoint'] else 2
        # Read the retained gap from the same model stack; no new layout guess.
        target=None
        def find(n):
            nonlocal target
            if n['key']==rule['node']:target=n
            for c in n.get('children',[]):find(c)
        find(prepared['model']['root']);gap=target['layout']['gap']
        ok=(abs(a[0]-b[0])<.1 and abs(b[1]-a[1]-a[3]-gap)<.1) if count==1 else (abs(a[2]-b[2])<.1 and abs(b[0]-a[0]-a[2]-gap)<.1)
        columns.append(outcome('passed' if ok else 'failed',columns=count,breakpoint=rule['breakpoint'],children=child_ids))
    checks['columns']=outcome(aggregate(columns),rules=columns)
    return {'width':width,'availableWidth':v['clientWidth'],'scrollWidth':v['scrollWidth'],'status':aggregate(checks.values()),'checks':checks,
            'textMetrics':[{k:t[k] for k in ('nodeId','fontSize','fontLoaded','lineCount','whiteSpace','box','containerBox') if k in t} for t in selected],
            'scopeBox':geometry.get(prepared['model']['root']['origins'][0]['nodes'][0])}


def create_report(config,prepared,validation,destination,pipeline_failed=False):
    project=destination/'project';frontend=validation.get('frontend',{})
    pages=[p for p in frontend.get('pages',[]) if p.get('pageId')==prepared['model']['page']['id']]
    page=pages[0] if len(pages)==1 else {};browser=page.get('browser',{});raw=browser.get('viewports',[])
    raw=[v for v in raw if isinstance(v,dict)] if isinstance(raw,list) else []
    verified=browser.get('status')=='verified'
    views=[]
    for width in prepared['viewports']:
        matches=[v for v in raw if v.get('width')==width]
        measured=len(matches)==1 and matches[0].get('status','verified' if verified else 'not-checked')=='verified'
        views.append(evaluate_viewport(matches[0],prepared) if measured else {'width':width,'status':'not-checked','checks':{'browserEvidence':outcome('not-checked','Missing unique verified viewport')}})
        if len(matches)==1 and 'screenshot' in matches[0]:
            views[-1]['screenshot']=matches[0]['screenshot']
    flowing=[e['nodeId'] for e in prepared['texts'] if e['resize']=='HEIGHT'];observed={}
    for v in views:
        for t in v.get('textMetrics',[]):
            if t['nodeId'] in flowing:observed.setdefault(t['nodeId'],[]).append(t)
    wrap=any(any(t.get('lineCount',0)>1 for t in ts) and len({t.get('box',{}).get('height') for t in ts})>1 for ts in observed.values())
    checks={'buildAndValidation':build_checks(validation,project),
            'browser':outcome(aggregate([outcome(v['status']) for v in views]+([] if verified else [outcome('not-checked')]))),
            'observedTextReflow':outcome('passed' if wrap else 'not-checked','Observed wrapping and height changes' if wrap else 'No demonstrated text reflow'),
            'existingFrontendReview':outcome('passed' if page.get('passed') is True else 'failed' if page.get('errors') else 'not-checked')}
    manifest_path='bundles/'+prepared['composition']+'/import-manifest.json'
    data = validation.get('build', {}).get('data')
    evidence = False
    if data:
        try:
            read_file(project, page_file(data, prepared['model']['page']['id']))
            evidence = (destination/manifest_path).is_file()
        except (ValueError, OSError):
            pass
    checks['outputEvidence']=outcome('passed' if evidence else 'not-checked','Manifest and built scope HTML required')
    if validation.get('candidateIntegrity'):
        checks['candidateIntegrity']=validation['candidateIntegrity']
    if pipeline_failed and validation.get('passed') is True:checks['pipeline']=outcome('failed','Preview pipeline did not complete')
    if validation.get('passed') is not True and aggregate(checks.values())=='passed':
        checks['nativeOutcome']=outcome('failed','Existing validation did not pass')
    issues=deepcopy(prepared['review']['knownVisualIssues']);source=config.preflight['spec']
    open_decisions=[{'id':d['id'],'status':d['status'],'scope':d['scope'],'reason':d['reason']} for d in source['decisions'] if d['scope']['composition']==prepared['composition'] and d['status'] in ('unresolved','proposed')]
    info=[]
    for c in prepared['captures'].values():info.extend(c.unavailable)
    model=prepared['model'];tree=model['frontend']['containerProjection']['sizingTree']
    artifacts={}
    for folder in ['bundles','frontend-captures'] + (['project/' + data['output']] if data else []):
        if not (destination/folder).exists():continue
        for path in sorted(file_set(destination/folder)):
            artifacts[folder+'/'+path]=digest(read_file(destination,folder+'/'+path))
    return {'format':'shorty-responsive-preflight-report','version':1,'approval':False,
        'project':{'id':prepared['review']['projectId'],'figma':config.data['figma'],'importer':config.data['importer']},
        'scope':{'composition':prepared['composition'],'pageId':model['page']['id'],'origins':model['root']['origins']},
        'inputs':{'review':{'path':prepared['path'],'sha256':prepared['sha256']},'projectConfigSha256':prepared['configSha256'],
                  'snapshots':[e for e in model['evidence'] if e['kind']=='snapshot'],
                  'decisions':model['preflight'],'manifestSha256':digest(read_file(destination,'bundles/'+prepared['composition']+'/import-manifest.json')) if (destination/'bundles'/prepared['composition']/'import-manifest.json').exists() else None},
        'activeRules':model['frontend']['containerProjection']['reflow'],'viewports':views,
        'technical':outcome(aggregate(checks.values()),checks=checks),
        'visual':outcome('decision-required' if issues or frontend.get('visualReviewRequired') else 'not-checked','No automated Figma pixel comparison implemented',knownIssues=issues),
        'decisions':outcome('decision-required' if open_decisions else 'passed','Only stored unresolved/proposed decisions in this scope are listed',open=open_decisions),
        'figmaInformation':{'unappliedMetadata':tree.get('unappliedMetadata',[]),'unavailable':sorted(set(info)),'unsupported':prepared['unsupported']+prepared['manifest']['composition']['unsupported']},
        'runtime':{k:validation[k] for k in ('runtime','node','php','twig','libraries','shortyCommit') if k in validation},
        'browser':browser.get('browser'),'artifacts':artifacts,
        'diagnostics':{'validation':'validation.json','log':'validation.log','note':'Raw diagnostics may contain runtime paths; excluded from deterministic report data'}}


def run_preflight(config,composition=None,output=None,validate=validate_project):
    names=config.data.get('import',{}).get('compositions',[])
    if composition is None:
        if len(names)!=1:raise ValueError('Select one configured preflight composition with --composition')
        composition=names[0]
    prepared=prepare_review(config,composition);captured={}
    def capture(project,*args):
        paths=[e['path'] for e in prepared['manifest']['files'] if e['state']=='generated']
        before={p:digest(read_file(project,p)) for p in paths}
        try:result=validate(project,*args)
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            result={'passed':False,'runtime':'native','steps':[],'diagnosticType':type(error).__name__}
        changed=[p for p in paths if not (project/p).is_file() or digest(read_file(project,p))!=before[p]]
        result['candidateIntegrity']=outcome('failed' if changed else 'passed',filesChanged=changed)
        if changed:result['passed']=False
        captured.update(destination=project.parent,validation=result);return result
    failed=False
    try:destination=import_project(config,composition,output,validate=capture)
    except ValueError:
        if not captured:raise
        failed=True;destination=captured['destination']
    # Recheck review evidence in the copied project; do not trust a cached contract.
    if digest(read_file(destination/'project',prepared['path']))!=prepared['sha256']:raise ValueError('Review inputs changed during preview')
    if digest(read_file(destination/'project','shorty.figma.json'))!=prepared['configSha256'] or digest(read_file(config.root,'shorty.figma.json'))!=prepared['configSha256']:
        raise ValueError('Project configuration changed during preflight')
    from .config import load_project
    load_project(destination/'project')
    manifest_path='bundles/'+composition+'/import-manifest.json'
    if read_file(destination,manifest_path)!=json_bytes(prepared['manifest']):raise ValueError('Generated manifest changed during preflight')
    read_bundle(destination/'bundles'/composition,destination/'project')
    for issue in prepared['review']['knownVisualIssues']:checked(read_file(destination/'project',issue['evidence']['path']),issue['evidence'])
    report=create_report(config,prepared,captured['validation'],destination,failed)
    write_new(destination,'preflight-report.json',json_bytes(report))
    summary='Responsive preflight: '+report['technical']['status']+'\nVisual review: '+report['visual']['status']+'\nScope: '+composition+'\nViewports: '+', '.join(str(v['width']) for v in report['viewports'])+'\nNo file approval or source-project update.\n'
    write_new(destination,'preflight-summary.txt',summary.encode())
    if report['technical']['status']!='passed':raise ValueError('Responsive preflight '+report['technical']['status']+'; see '+str(destination/'preflight-report.json'))
    return destination
