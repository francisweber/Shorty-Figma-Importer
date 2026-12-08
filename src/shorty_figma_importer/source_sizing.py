"""Opt-in, evidence-bound sizing for vertical text and bounded horizontal stacks.

Deliberately not a general responsive inference engine. No breakpoints or text sizing.
"""
from copy import deepcopy
from .normalize import load_snapshot
from .output_contract import digest, read_file


def bind_source_sizing(rules, nodes, project, evidence):
    if not isinstance(rules, list) or not rules:
        raise ValueError('sourceSizing requires explicit nonempty bindings')
    parents = {c['key']: p for p in nodes.values() for c in p.get('children', [])}
    sources = {e['id']: e for e in evidence if e['kind'] == 'snapshot'}
    resolved, seen = [], set()
    # Resolve horizontal parents before their vertical text children, independently of list order.
    ordered = sorted(rules, key=lambda r: 0 if isinstance(r,dict) and
        parents.get(r.get('node'),{}).get('layout',{}).get('axis')=='HORIZONTAL' else 1)
    by_node = {}
    for rule in ordered:
        if not isinstance(rule, dict) or set(rule) != {'node', 'snapshot', 'nodeId', 'parentNodeId'}:
            raise ValueError('Invalid sourceSizing binding')
        key = rule['node']
        if key in seen or key not in nodes or key not in parents:
            raise ValueError('Missing, duplicate or unparented sourceSizing node')
        seen.add(key)
        node, parent = nodes[key], parents[key]
        if parent.get('layout',{}).get('axis') == 'HORIZONTAL':
            from .source_horizontal import bind_horizontal
            resolved.append(bind_horizontal(rule,nodes,project,evidence));by_node[key]=resolved[-1]
            continue
        if node['kind'] != 'container' or parent['kind'] != 'stack':
            raise ValueError('sourceSizing currently requires a container in a stack')
        entry = sources.get(rule['snapshot'])
        if entry is None or project is None:
            raise ValueError('Missing sourceSizing snapshot evidence')
        raw = read_file(project, entry['path'])
        if digest(raw) != entry['sha256']:
            raise ValueError('sourceSizing snapshot SHA-256 mismatch')
        capture = load_snapshot(project / entry['path'])
        if capture.sha256 != entry['sha256']:
            raise ValueError('sourceSizing snapshot SHA-256 mismatch')
        facts = []
        def fact(node_id, prop):
            if node_id not in capture.nodes:
                raise ValueError('Missing sourceSizing Figma node: ' + node_id)
            item = capture.metadata(node_id, prop)
            if item['availability'] != 'captured' or item.get('status') != 'observed':
                raise ValueError('Unavailable sourceSizing fact: ' + node_id + '/' + prop)
            facts.append(item)
            return item['value']
        child_id, parent_id = rule['nodeId'], rule['parentNodeId']
        for target, node_id in ((node, child_id), (parent, parent_id)):
            if {'snapshot':rule['snapshot'], 'nodes':[node_id]} not in target['origins']:
                raise ValueError('sourceSizing mapping differs from node provenance')
            for prop in ('x','y','width','height'):
                # Parent position is relative to its original outer layout, not this fragment.
                if target is parent and prop in ('x','y'): continue
                if fact(node_id, prop) != target['geometry'][prop]:
                    raise ValueError('sourceSizing geometry differs from captured facts')
        if (fact(child_id, 'parent') != parent_id or
                fact(child_id, 'layoutPositioning') != 'AUTO' or
                fact(child_id, 'layoutSizingHorizontal') != 'FILL' or
                fact(child_id, 'layoutSizingVertical') != 'HUG' or
                fact(child_id, 'textAutoResize') != 'HEIGHT'):
            raise ValueError('Unsupported sourceSizing child context (requires AUTO text FILL/HUG/HEIGHT)')
        if capture.nodes[child_id]['type'] != 'TEXT':
            raise ValueError('sourceSizing currently supports captured text containers only')
        if fact(parent_id, 'clipsContent') is not False:
            raise ValueError('sourceSizing requires a captured unclipped parent')
        horizontal_parent = by_node.get(parent['key'],{}).get('processor')=='horizontal-fixed-fill-hug-v1'
        if (fact(parent_id, 'layoutSizingHorizontal') != ('FILL' if horizontal_parent else 'FIXED') or
                fact(parent_id, 'layoutPositioning') != 'AUTO' or
                'containerProjection' not in parent and not horizontal_parent):
            raise ValueError('sourceSizing needs a captured FIXED/AUTO parent and explicit container boundary')
        layout = parent['layout']
        expected = {'layoutMode':layout['axis'], 'layoutWrap':layout.get('wrap','NO_WRAP'),
                    'primaryAxisAlignItems':layout.get('justify','MIN'),
                    'counterAxisAlignItems':layout['align'], 'itemSpacing':layout['gap'],
                    **dict(zip(('paddingTop','paddingRight','paddingBottom','paddingLeft'),layout['padding']))}
        if layout['axis'] != 'VERTICAL' or layout.get('wrap','NO_WRAP') != 'NO_WRAP':
            raise ValueError('sourceSizing supports vertical no-wrap parents only')
        if fact(parent_id, 'layoutSizingVertical') != 'HUG' or layout.get('reserveHeight') or layout.get('clip'):
            raise ValueError('sourceSizing requires an unclipped intrinsic-height parent')
        if parent.get('style', {}).get('position') in ('absolute','fixed') or node.get('style',{}).get('position') in ('absolute','fixed'):
            raise ValueError('Positioned sourceSizing layouts are unsupported')
        for prop, value in expected.items():
            if fact(parent_id, prop) != value:
                raise ValueError('sourceSizing parent layout differs: ' + prop)
        if any(k in node.get('style',{}) for k in ('transform','zoom','overflow','overflow-x','overflow-y')):
            raise ValueError('Clipped or scaled sourceSizing content is unsupported')
        # Read-only metadata gaps stay gaps; they are not interpreted as null/defaults.
        gaps = [capture.metadata(node_id,p) for node_id in (parent_id,child_id)
                for p in ('constraints','minWidth','maxWidth','minHeight','maxHeight')]
        if any(g['availability'] == 'captured' for g in gaps):
            raise ValueError('Captured constraints/min-max require an explicit supported mapping')
        if any(k in parent.get('style',{}) for k in ('height','min-height','max-height','transform','zoom','overflow','overflow-x','overflow-y')):
            raise ValueError('Parent fixed height, clipping or scaling is unsupported')
        if node['geometry']['width'] != parent['geometry']['width'] - layout['padding'][1] - layout['padding'][3]:
            raise ValueError('FILL width contradicts parent inner width')
        node['sourceSizing'] = {'horizontal':'FILL','vertical':'HUG'}
        node.setdefault('attrs',{})['data-frontend-container'] = '1'
        resolved.append({**deepcopy(rule), 'processor':'vertical-text-fill-hug-v1',
                         'facts':facts, 'unappliedMetadata':gaps})
        by_node[key]=resolved[-1]
    for record in resolved:
        if record['processor']=='horizontal-fixed-fill-hug-v1':
            children=nodes[record['node']]['children']
            if any(c.get('sourceSizing')!={'horizontal':'FILL','vertical':'HUG'} for c in children):
                raise ValueError('Horizontal FILL stack requires explicit projection of all text children')
    return [by_node[r['node']] for r in rules]


def declarations(rule):
    if rule.get('axis') == 'HORIZONTAL' and rule == {'horizontal':'FILL','vertical':'HUG','axis':'HORIZONTAL'}:
        return {'width':'auto','min-width':'0','max-width':'100%','height':'auto',
                'min-height':'0','max-height':'none','flex':'1 1 0px'}
    if set(rule)=={'horizontal','vertical','width','height'} and rule['horizontal']==rule['vertical']=='FIXED':
        from .composition import pixels
        return {'width':pixels(rule['width']),'height':pixels(rule['height']),
                'min-width':pixels(rule['width']),'flex':'0 0 '+pixels(rule['width'])}
    if rule != {'horizontal':'FILL','vertical':'HUG'}:
        raise ValueError('Invalid resolved sourceSizing rule')
    return {'width':'auto','min-width':'0','max-width':'100%', 'align-self':'stretch',
            'height':'auto','min-height':'0','max-height':'none','flex':'0 0 auto'}


def _fixed_children_hug_dimension(source,node_id,dimension):
    from math import isfinite
    get=lambda i,k:source.metadata(i,k).get('value')
    sizing='Horizontal'if dimension=='width'else'Vertical'
    if get(node_id,'layoutSizing'+sizing)!='HUG'or get(node_id,'layoutMode')not in('HORIZONTAL','VERTICAL'):return None
    children=get(node_id,'children')
    if not isinstance(children,list)or not children:return None
    children=[i for i in children if get(i,'visible')is not False]
    if not children or any(get(i,'layoutSizing'+sizing)!='FIXED'for i in children):return None
    sizes=[get(i,dimension)for i in children];sides=('paddingLeft','paddingRight')if dimension=='width'else('paddingTop','paddingBottom');padding=[get(node_id,k)for k in sides];gap=get(node_id,'itemSpacing');reference=get(node_id,dimension)
    if any(type(v)not in(int,float)or not isfinite(v)or v<0 for v in [*sizes,*padding,gap,reference]):return None
    sum_axis=get(node_id,'layoutMode')==('HORIZONTAL'if dimension=='width'else'VERTICAL')
    measure=(sum(sizes)+gap*(len(children)-1)if sum_axis else max(sizes))+sum(padding)
    if measure<=0 or abs(measure-reference)>1/64:return None
    return {dimension:measure,'children':children,'sourceSha256':source.sha256,'reason':'HUG measure corroborated by independent FIXED children, padding and gap'}


def fixed_children_hug_maximum(source,node_id):
    """A shrinkable preferred width; never solve FILL cycles or canvas bounds."""
    return _fixed_children_hug_dimension(source,node_id,'width')


def centered_fixed_insets(source,node_id):
    """Effective centered insets when explicit FIXED boxes overcommit padding.

    Figma centers a WIDTH_AND_HEIGHT label even inside overcommitted insets.
    The CSS projection caps only the contradictory symmetric insets, retains
    the original facts, and still allows natural growth for changed contents.
    """
    from math import isfinite
    get=lambda i,k:source.metadata(i,k).get('value')
    cs=get(node_id,'children');axis=get(node_id,'layoutMode')
    if not isinstance(cs,list)or len(cs)!=1 or axis not in ('HORIZONTAL','VERTICAL'):return None
    child=cs[0]
    padding=[get(node_id,'padding'+side)for side in ('Top','Right','Bottom','Left')]
    if any(type(v)not in (int,float)or not isfinite(v)or v<0 for v in padding):return None
    actual=list(padding);changes=[]
    for dimension,indices,alignment in [('Horizontal',(1,3),'primaryAxisAlignItems'if axis=='HORIZONTAL'else'counterAxisAlignItems'),('Vertical',(0,2),'primaryAxisAlignItems'if axis=='VERTICAL'else'counterAxisAlignItems')]:
        prop='width'if dimension=='Horizontal'else'height';outer=get(node_id,prop);content=get(child,prop);a,b=indices
        if source.nodes[child]['type']=='TEXT':
            if get(child,'textAutoResize')!='WIDTH_AND_HEIGHT':continue
        elif get(child,'layoutSizing'+dimension)!='FIXED' and _fixed_children_hug_dimension(source,child,prop)is None:continue
        if get(node_id,'layoutSizing'+dimension)!='FIXED'or get(node_id,alignment)!='CENTER'or abs(padding[a]-padding[b])>1e-6:continue
        if any(type(v)not in(int,float)or not isfinite(v)or v<0 for v in(outer,content)):return None
        if content>outer:return None
        if outer-padding[a]-padding[b]<content:
            actual[a]=actual[b]=(outer-content)/2;changes.append({'axis':dimension,'outer':outer,'label':content,'capturedInset':padding[a],'effectiveInset':actual[a]})
    return {'padding':actual,'capturedPadding':padding,'child':child,'changes':changes,'reason':'Centered FIXED box with overcommitted symmetric padding'}if changes else None
