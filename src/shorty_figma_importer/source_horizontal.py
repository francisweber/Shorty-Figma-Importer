"""Bounded horizontal FIXED-icon + FILL/HUG vertical text stack projection."""
from copy import deepcopy
from .normalize import load_snapshot
from .output_contract import digest, read_file


def bind_horizontal(rule, nodes, project, evidence):
    parent = next(p for p in nodes.values() if any(c['key']==rule['node'] for c in p.get('children',[])))
    node = nodes[rule['node']]
    entry = next((e for e in evidence if e['id']==rule['snapshot'] and e['kind']=='snapshot'),None)
    if entry is None: raise ValueError('Missing horizontal snapshot evidence')
    raw=read_file(project,entry['path'])
    if digest(raw)!=entry['sha256']: raise ValueError('Horizontal snapshot SHA-256 mismatch')
    capture=load_snapshot(project/entry['path'])
    if capture.sha256!=entry['sha256']: raise ValueError('Horizontal capture changed while reading')
    facts=[];gaps=[]
    def fact(id,prop):
        if id not in capture.nodes: raise ValueError('Missing horizontal source node: '+id)
        f=capture.metadata(id,prop)
        if f['availability']!='captured' or f.get('status')!='observed':
            raise ValueError('Unavailable horizontal fact: '+id+'/'+prop)
        facts.append(f);return f['value']
    def expect(id,prop,value):
        if fact(id,prop)!=value:raise ValueError('Contradictory horizontal fact: '+id+'/'+prop)
    def check(target,id):
        if {'snapshot':rule['snapshot'],'nodes':[id]} not in target['origins']:
            raise ValueError('Horizontal provenance differs')
        for prop in ('width','height','x','y'):
            if target is parent and prop in ('x','y'):continue
            expect(id,prop,target['geometry'][prop])
        expect(id,'layoutPositioning','AUTO')
        for prop in ('constraints','minWidth','maxWidth','minHeight','maxHeight'):
            f=capture.metadata(id,prop);gaps.append(f)
            if f['availability']=='captured':raise ValueError('Unsupported horizontal constraints/min-max')
        if any(k in target.get('style',{}) for k in ('height','min-height','max-height','transform','zoom','overflow','overflow-x','overflow-y','position')):
            raise ValueError('Unsupported horizontal style override')
    def stack(target,id,axis):
        if target['kind']!='stack':raise ValueError('Horizontal context needs mapped stacks')
        box=target['layout']
        if box.get('reserveHeight') or box.get('clip'):raise ValueError('Horizontal stack must grow unclipped')
        expected={'layoutMode':axis,'layoutWrap':'NO_WRAP','primaryAxisAlignItems':box.get('justify','MIN'),
                  'counterAxisAlignItems':box['align'],'itemSpacing':box['gap'],
                  **dict(zip(('paddingTop','paddingRight','paddingBottom','paddingLeft'),box['padding']))}
        if box['axis']!=axis:raise ValueError('Horizontal axis differs')
        for p,v in expected.items():expect(id,p,v)
        expect(id,'layoutSizingVertical','HUG');expect(id,'clipsContent',False)
    pid=rule['parentNodeId'];nid=rule['nodeId']
    check(parent,pid);check(node,nid);stack(parent,pid,'HORIZONTAL');stack(node,nid,'VERTICAL')
    expect(nid,'parent',pid);expect(nid,'layoutSizingHorizontal','FILL')
    if 'containerProjection' not in parent:raise ValueError('Horizontal parent requires explicit container boundary')
    mode=fact(pid,'layoutSizingHorizontal')
    if mode=='FILL':
        outer=fact(pid,'parent')
        expect(outer,'layoutMode','VERTICAL');expect(outer,'layoutSizingHorizontal','FIXED')
        if fact(outer,'width')-fact(outer,'paddingLeft')-fact(outer,'paddingRight')!=parent['geometry']['width']:
            raise ValueError('Horizontal root FILL contradicts its captured outer context')
    elif mode!='FIXED':raise ValueError('Unsupported horizontal root sizing')
    siblings=[c for c in parent['children'] if c is not node]
    if len(siblings)!=1 or len(parent['children'])!=2:raise ValueError('Prototype requires one fixed sibling')
    icon=siblings[0]
    if icon['kind']!='container' or len(icon.get('origins',[]))!=1 or len(icon['origins'][0]['nodes'])!=1:
        raise ValueError('Missing unambiguous fixed icon mapping')
    iid=icon['origins'][0]['nodes'][0]
    # Fixed media may have its own source clip; its wrapper must not introduce clipping.
    check(icon,iid);expect(iid,'parent',pid)
    expect(iid,'layoutSizingHorizontal','FIXED');expect(iid,'layoutSizingVertical','FIXED')
    remaining=parent['geometry']['width']-sum(parent['layout']['padding'][i] for i in (1,3))-parent['layout']['gap']-icon['geometry']['width']
    if remaining<=0 or abs(remaining-node['geometry']['width'])>1/64:
        raise ValueError('Horizontal FILL geometry contradicts fixed sibling/gap')
    if any(c['kind']!='container' for c in node['children']):raise ValueError('Only mapped text wrappers supported')
    for child in node['children']:
        cid=child['origins'][0]['nodes'][0]
        if capture.nodes.get(cid,{}).get('type')!='TEXT':raise ValueError('FILL stack must contain captured text')
        expect(cid,'parent',nid)
    node['sourceSizing']={'horizontal':'FILL','vertical':'HUG','axis':'HORIZONTAL'}
    icon['sourceSizing']={'horizontal':'FIXED','vertical':'FIXED','width':icon['geometry']['width'],'height':icon['geometry']['height']}
    for target in (node,icon):target.setdefault('attrs',{})['data-frontend-container']='1'
    return {**deepcopy(rule),'processor':'horizontal-fixed-fill-hug-v1','facts':facts,'unappliedMetadata':gaps}
