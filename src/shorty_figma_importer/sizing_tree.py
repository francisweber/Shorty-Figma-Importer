"""Evidence-bound size dependency graph, resolved before CSS emission."""
from copy import deepcopy
from .normalize import load_snapshot
from .output_contract import read_file,digest
from .composition import check_stack,pixels


def dependencies(entries, root):
    """Axis dependencies: FILL -> parent, HUG -> children; detect cycles first."""
    if root not in entries: raise ValueError('Missing sizing root')
    if any(c not in entries for e in entries.values() for c in e['children']):
        raise ValueError('Incomplete sizing dependencies')
    edges={key+':'+axis:[] for key in entries for axis in ('width','height')}
    for key,e in entries.items():
        for axis in ('width','height'):
            mode=e[axis]
            if key==root and axis=='width':continue  # explicit bounded project boundary
            if mode=='FILL':
                if e['parent'] not in entries:raise ValueError('Unbounded FILL: '+key+'/'+axis)
                edges[key+':'+axis].append(e['parent']+':'+axis)
            elif mode=='HUG':
                edges[key+':'+axis].extend(c+':'+axis for c in e['children']
                    if not (axis=='height' and entries[c].get('heightFill')=='stretch'))
            elif mode!='FIXED':raise ValueError('Unknown sizing mode: '+key+'/'+axis)
    active=set();done=set();order=[]
    def visit(key):
        if key in active:raise ValueError('Cyclic sizing dependency: '+key)
        if key in done:return
        active.add(key)
        for dep in edges[key]:visit(dep)
        active.remove(key);done.add(key);order.append(key)
    for key in edges:visit(key)
    return edges,order


def bind_tree(spec,nodes,project,evidence):
    extended = spec.get('version') == 2
    allowed = {'version','root','snapshot','bindings','constraints'} | ({'profile','frameAspects'} if extended else set())
    if (set(spec)-allowed or not {'version','root','snapshot','bindings'}<=set(spec) or type(spec['version']) is not int or spec['version'] not in (1,2)
            or extended and spec.get('profile') != 'auto-layout-stretch-v1'):
        raise ValueError('Unsupported sizingTree contract')
    if spec.get('constraints') not in (None,'auto-layout-min-v1'):raise ValueError('Unsupported constraint policy')
    if extended and not isinstance(spec.get('frameAspects',{}),dict):raise ValueError('Invalid frame aspect policies')
    applied_constraints=[]
    bindings=spec['bindings'];root=spec['root']
    if not isinstance(bindings,dict) or root not in bindings or len(set(bindings.values()))!=len(bindings):
        raise ValueError('Missing or ambiguous sizingTree bindings')
    proof=next((e for e in evidence if e['id']==spec['snapshot'] and e['kind']=='snapshot'),None)
    if proof is None:raise ValueError('Missing sizingTree snapshot')
    raw=read_file(project,proof['path'])
    if digest(raw)!=proof['sha256']:raise ValueError('sizingTree SHA-256 mismatch')
    capture=load_snapshot(project/proof['path'])
    if capture.sha256!=proof['sha256']:raise ValueError('sizingTree changed while reading')
    facts=[];gaps=[];entries={};parents={c['key']:p['key'] for p in nodes.values() for c in p.get('children',[])}
    def fact(id,prop):
        if id not in capture.nodes:raise ValueError('Missing sizingTree node: '+id)
        item=capture.metadata(id,prop)
        if item['availability']!='captured' or item.get('status')!='observed':raise ValueError('Missing sizingTree fact: '+id+'/'+prop)
        facts.append(item);return item['value']
    def same(id,prop,value):
        if fact(id,prop)!=value:raise ValueError('Contradictory sizingTree fact: '+id+'/'+prop)
    for key,id in bindings.items():
        if key not in nodes:raise ValueError('Missing model node: '+key)
        n=nodes[key];src=capture.nodes.get(id)
        if src is None or {'snapshot':spec['snapshot'],'nodes':[id]} not in n['origins']:raise ValueError('sizingTree provenance differs')
        if n['kind'] not in ('container','stack'):raise ValueError('Unsupported sizingTree node kind')
        for prop in ('width','height','x','y'):
            if key==root and prop in ('x','y'):continue
            same(id,prop,n['geometry'][prop])
        same(id,'layoutPositioning','AUTO')
        if key!=root:
            if parents.get(key) not in bindings:raise ValueError('Incomplete sizingTree parent')
            same(id,'parent',bindings[parents[key]])
        for prop in ('constraints','minWidth','maxWidth','minHeight','maxHeight','layoutGrow','layoutAlign'):
            item=capture.metadata(id,prop)
            if prop=='constraints' and item['availability']=='captured' and spec.get('constraints')=='auto-layout-min-v1':
                parent_id=src['parent']
                known_parent=parent_id in capture.nodes and capture.metadata(parent_id,'layoutMode').get('value') in ('HORIZONTAL','VERTICAL')
                if item['value']!={'horizontal':'MIN','vertical':'MIN'} or not (key==root or known_parent):
                    raise ValueError('MIN constraint requires verified Auto Layout context')
                facts.append(item);applied_constraints.append({'node':key,'fact':item,'interpretation':'explicit root boundary' if key==root else 'AUTO child governed by parent Auto Layout'})
                continue
            if extended and prop in ('layoutGrow','layoutAlign') and item['availability']=='captured':
                value=item['value']
                if (prop=='layoutGrow' and (type(value) not in (int,float) or value not in (0,1))
                        or prop=='layoutAlign' and value not in ('INHERIT','STRETCH')):
                    raise ValueError('Unsupported stretch metadata: '+id+'/'+prop)
                facts.append(item);continue
            if extended and prop in ('minWidth','maxWidth','minHeight','maxHeight') and item['availability']=='explicit-null':
                facts.append(item);continue
            gaps.append(item)
            if item['availability']=='captured':raise ValueError('Unsupported explicit sizing constraint: '+id+'/'+prop)
        children=[c['key'] for c in n['children'] if c['kind']!='component']
        if any(c not in bindings for c in children):raise ValueError('Incomplete sizingTree child mapping')
        # Completeness is checked against source hierarchy too, not just model children.
        if n['kind']=='stack':
            actual={s['id'] for s in capture.nodes.values() if s['parent']==id}
            if actual!={bindings[c] for c in children}:raise ValueError('Missing captured children in sizingTree')
            box=n['layout'];same(id,'layoutMode',box['axis']);same(id,'layoutWrap','NO_WRAP')
            same(id,'primaryAxisAlignItems',box.get('justify','MIN'));same(id,'counterAxisAlignItems',box['align'])
            same(id,'itemSpacing',box['gap'])
            for prop,value in zip(('paddingTop','paddingRight','paddingBottom','paddingLeft'),box['padding']):same(id,prop,value)
            if box.get('reserveHeight'):raise ValueError('Intrinsic sizingTree cannot reserve source height')
            clipped=fact(id,'clipsContent');same(id,'clipsContent',bool(box.get('clip',False)))
            check_stack(n)
        fixed_layout={}
        captured_padding={}
        if extended and n['kind']=='container':
            for prop,source_prop in [('padding-top','paddingTop'),('padding-right','paddingRight'),('padding-bottom','paddingBottom'),('padding-left','paddingLeft')]:
                if prop in n.get('style',{}):
                    value=fact(id,source_prop)
                    if n['style'][prop]!=pixels(value):raise ValueError('Container padding differs from source')
                    captured_padding[prop]=pixels(value)
        if extended and n['kind']=='container' and n.get('style',{}).get('display')=='flex':
            # Atomic fixed frames may preserve their captured centering; no new stack emitter.
            same(id,'layoutSizingHorizontal','FIXED');same(id,'layoutSizingVertical','FIXED')
            same(id,'layoutMode','HORIZONTAL');same(id,'primaryAxisAlignItems','CENTER');same(id,'counterAxisAlignItems','CENTER')
            for prop in ('paddingTop','paddingRight','paddingBottom','paddingLeft','itemSpacing'):same(id,prop,0)
            fixed_layout={'display':'flex','align-items':'center','justify-content':'center'}
            if any(n['style'].get(k)!=v for k,v in fixed_layout.items()):raise ValueError('Fixed frame alignment differs')
        if any(p in n.get('style',{}) for p in ('position','height','min-height','max-height','transform','zoom','overflow','overflow-x','overflow-y')):
            raise ValueError('Unsupported sizingTree style override')
        if src['type']=='TEXT':
            expected='WIDTH_AND_HEIGHT' if fact(id,'layoutSizingHorizontal')=='HUG' else 'HEIGHT'
            same(id,'textAutoResize',expected)
        entries[key]={'width':fact(id,'layoutSizingHorizontal'),'height':fact(id,'layoutSizingVertical'),
                      'parent':parents.get(key),'children':children}
        if extended:
            entries[key]['axis']=n.get('layout',{}).get('axis')
            entries[key]['fixedLayout']=fixed_layout
            entries[key]['capturedPadding']=captured_padding
    if 'containerProjection' not in nodes[root] or entries[root]['width']!='FIXED':
        raise ValueError('sizingTree requires explicit FIXED-width root boundary')
    if extended:
        for key,e in entries.items():
            if e['width']=='FILL' and entries.get(e['parent'],{}).get('axis')=='HORIZONTAL':same(bindings[key],'layoutGrow',1)
            if e['height']!='FILL':continue
            parent=entries.get(e['parent']);pn=nodes.get(e['parent'],{})
            if not parent or not parent.get('axis'):raise ValueError('FILL height needs a captured stack parent')
            id=bindings[key]
            if parent['axis']=='HORIZONTAL':
                same(id,'layoutAlign','STRETCH')
                drivers=[c for c in parent['children'] if entries[c]['height']!='FILL']
                if not drivers:raise ValueError('Stretch row has no independent height driver')
                expected=max(nodes[c]['geometry']['height'] for c in drivers)+pn['layout']['padding'][0]+pn['layout']['padding'][2]
                if abs(expected-pn['geometry']['height'])>1/64:raise ValueError('Unverified stretch row height')
                e['heightFill']='stretch'
                # A stretched consumer must still contain its fixed descendants
                # when the independent text driver becomes shorter.
                box=nodes[key].get('layout')
                if box is None:
                    if nodes[key]['children']:raise ValueError('Opaque stretch height is unsupported')
                    e['minimumHeight']=0
                else:
                    if box['axis']!='VERTICAL' or any(entries[c]['height']=='HUG' for c in e['children']):
                        raise ValueError('Stretch minimum needs bounded vertical descendants')
                    e['minimumHeight']=box['padding'][0]+box['padding'][2]+box['gap']*max(0,len(e['children'])-1)
                    e['minimumHeight']+=sum(nodes[c]['geometry']['height'] for c in e['children'] if entries[c]['height']=='FIXED')
                    if e['minimumHeight']>expected+1/64:raise ValueError('Stretch minimum exceeds captured row height')
            elif parent['height'] in ('FIXED','FILL'):
                same(id,'layoutGrow',1);e['heightFill']='remaining'
                fills=[c for c in parent['children'] if entries[c]['height']=='FILL']
                available=pn['geometry']['height']-pn['layout']['padding'][0]-pn['layout']['padding'][2]-pn['layout']['gap']*max(0,len(parent['children'])-1)
                available-=sum(nodes[c]['geometry']['height'] for c in parent['children'] if c not in fills)
                shared_fill(available,[nodes[c]['geometry']['height'] for c in fills])
            else:raise ValueError('Unbounded main-axis FILL height')
        for key,e in entries.items():
            if e['height']=='FILL' and e.get('heightFill')=='remaining' and entries[e['parent']]['height']=='FILL' and not entries[e['parent']].get('heightFill'):
                raise ValueError('Unresolved FILL height parent')
    edges,order=dependencies(entries,root)
    for key,e in entries.items():
        n=nodes[key]
        if e['height']=='FILL' and not extended:raise ValueError('FILL height not supported yet')
        if n['kind']=='stack':
            box=n['layout'];fills=[c for c in e['children'] if entries[c]['width']=='FILL']
            if box['axis']=='HORIZONTAL' and fills:
                available=n['geometry']['width']-box['padding'][1]-box['padding'][3]-box['gap']*(len(e['children'])-1)
                available-=sum(nodes[c]['geometry']['width'] for c in e['children'] if c not in fills)
                shared_fill(available,[nodes[c]['geometry']['width'] for c in fills])
            if box['axis']=='VERTICAL':
                available=n['geometry']['width']-box['padding'][1]-box['padding'][3]
                if any(abs(nodes[c]['geometry']['width']-available)>1/64 for c in fills):raise ValueError('Contradictory cross-axis FILL')
    for key,e in entries.items():
        n=nodes[key];parent=nodes.get(e['parent'],{})
        n['sizingTree']={**e,'mainAxisFill':parent.get('layout',{}).get('axis')=='HORIZONTAL',
                         'sourceWidth':n['geometry']['width'],'sourceHeight':n['geometry']['height'],'root':key==root}
        if key!=root and 'containerProjection' in n:
            if e['width']!='FIXED' or n['containerProjection']['mode']!='content':raise ValueError('Only bounded FIXED content containers supported')
            n['sizingTree']['bounded']=True
        n.setdefault('attrs',{})['data-frontend-container']='1'
    frame_policies=[]
    if extended:
        from .config import load_project
        from .preflight import load_preflight
        for key,ref in spec.get('frameAspects',{}).items():
            if key not in bindings or not isinstance(ref,dict) or set(ref)!={'preflight','decision'}:
                raise ValueError('Invalid frame aspect decision reference')
            data=load_project(project).data
            if data.get('preflight')!=ref['preflight']:raise ValueError('Unconfigured frame aspect decision')
            review=load_preflight(project,ref['preflight'],data)
            decision=next((d for d in review['spec']['decisions'] if d['id']==ref['decision']),None)
            geometry=nodes[key]['geometry'];ratio={'width':geometry['width'],'height':geometry['height']}
            if (not decision or decision['status']!='approved' or decision['origin']!='project'
                    or decision['rule']!={'property':'layout.frameAspect','value':ratio}
                    or decision['scope']['snapshot']!=spec['snapshot'] or decision['scope']['nodes']!=[bindings[key]]
                    or entries[key]['height']!='FIXED' or len(nodes[key]['children'])!=1 or nodes[key]['children'][0]['kind']!='component'):
                raise ValueError('Unapproved or mismatched frame aspect policy')
            selected=data['compositions'][decision['scope']['composition']]
            from .output_contract import parse_json
            source_nodes={}
            def visit(n):
                source_nodes[n['key']]=n
                for c in n.get('children',[]):visit(c)
            visit(parse_json(read_file(project,selected['model']))['root'])
            if key not in source_nodes or source_nodes[key]['geometry']!=geometry:raise ValueError('Frame aspect source model differs')
            nodes[key]['sizingTree']['frameAspect']=[ratio['width'],ratio['height']]
            frame_policies.append({**ref,'node':key,'ratio':ratio,'origin':'approved-project','basisSha256':review['decisionBases'][decision['id']]})
    result = {**deepcopy(spec),'processor':'size-dependency-tree-v1','facts':facts,'unappliedMetadata':gaps,
            'dependencies':edges,'resolutionOrder':order}
    if extended:result['framePolicies']=frame_policies
    if spec.get('constraints'):result['constraintsApplied']=applied_constraints
    return result


def shared_fill(available, source_widths):
    """Require measured equal sharing; never infer arbitrary grow weights."""
    from math import isfinite
    if (type(available) not in (int,float) or not isfinite(available) or available<=0 or not source_widths
            or any(type(w) not in (int,float) or not isfinite(w) or w<=0 or abs(w-available/len(source_widths))>1/64 for w in source_widths)):
        raise ValueError('Unverified equal FILL distribution')
    return available/len(source_widths)


def declarations(rule):
    css={'box-sizing':'border-box','min-width':'0'}
    if rule['root'] or rule.get('bounded'):pass  # existing explicit container projection owns its width
    elif rule['width']=='FILL':
        css.update(width='auto',**{'max-width':'100%','flex':'1 1 0px' if rule['mainAxisFill'] else '0 0 auto'})
        if not rule['mainAxisFill']:css['align-self']='stretch'
    elif rule['width']=='HUG':css.update(width='max-content',**{'max-width':'100%','flex':'0 1 auto'})
    else:css.update(width=pixels(rule['sourceWidth']),**{'min-width':pixels(rule['sourceWidth']),'flex':'0 0 auto'})
    css['height']='auto' if rule['height']=='HUG' else pixels(rule['sourceHeight'])
    if rule.get('heightFill')=='stretch':css.update(height='auto',**{'align-self':'stretch','min-height':pixels(rule['minimumHeight'])})
    if rule.get('heightFill')=='remaining':css.update(height='auto',flex='1 1 0px',**{'min-height':'0'})
    if rule.get('fixedLayout'):css.update(rule['fixedLayout'])
    return css
