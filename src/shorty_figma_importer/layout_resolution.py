"""Opt-in declaration ownership over the existing evidence-bound sizing tree.

No new sizing algorithm, capture path, renderer or responsive rule selection.
"""
from copy import deepcopy
from .composition import reference_layout, pixels
from .container_projection import declaration_layers

ROLES = {'viewport', 'section', 'content', 'layout', 'component', 'fixed', 'decoration'}
OWNED = {'width','min-width','max-width','height','min-height','max-height','flex',
         'flex-grow','flex-shrink','flex-basis','display','flex-direction','align-items',
         'align-self','gap','padding','padding-top','padding-right','padding-bottom',
         'padding-left','position','left','right','top','bottom','transform','zoom',
         'overflow','overflow-x','overflow-y','aspect-ratio','flex-wrap',
         'inline-size','block-size','min-inline-size','max-inline-size','min-block-size',
         'max-block-size','grid-template-columns'}


def canonical(css):
    """Expand supported flex shorthand so longhands cannot silently compete."""
    result = {}
    for prop,value in css.items():
        if prop == 'flex':
            parts = {'none': ['0','0','auto']}.get(value, value.split())
            if len(parts) != 3:
                raise ValueError('Unsupported flex shorthand in layout resolution')
            result.update(zip(('flex-grow','flex-shrink','flex-basis'), parts))
        else:
            result[prop] = value
    return result


def index_nodes(root):
    result = {}
    def visit(n):
        if n['key'] in result: raise ValueError('Duplicate layout resolution node')
        result[n['key']] = n
        for c in n.get('children', []): visit(c)
    visit(root)
    return result


def known_width_requirements(records, nodes, root, available):
    """Conservative lower bounds, not guessed text metrics or a CSS solver."""
    def visit(key):
        record = records[key]; n = nodes[key]; size = record['sizing']
        children = [c['key'] for c in n.get('children', []) if c['key'] in records]
        lower = [visit(c) for c in children]
        box = n.get('layout')
        content = 0
        if box:
            horizontal = record['effective'].get('flex-direction') == 'row'
            content = (sum(lower) + box['gap'] * max(0, len(lower)-1) if horizontal else max(lower, default=0))
            content += box['padding'][1] + box['padding'][3]
        bounded = size['root'] or size.get('bounded')
        fixed = size['width'] == 'FIXED' and not bounded
        if fixed and content > size['sourceWidth'] + 1/64:
            raise ValueError('Fixed parent cannot contain known child widths: ' + key)
        required = size['sourceWidth'] if fixed else content
        record['knownMinWidthPx'] = required
        record['intrinsicWidthStatus'] = 'browser-required' if not box and not fixed else 'known-lower-bound-only'
        return required
    required = visit(root)
    # Viewport availability can be smaller due to outer padding/scrollbars;
    # this proves impossibility only. Browser validation remains mandatory.
    if required > available + 1/64:
        raise ValueError('Known fixed widths and gaps exceed scope availability: ' + root)
    return required


def _resolve_one(model):
    """Bind existing decisions to one final declaration record per scoped node.

    Called after sizing-tree and approved-reflow binding, before CSS emission.
    The project must explicitly assign every layout wrapper a role. Phase 1
    accepts one verified tree, not arbitrary mixed capture/positioned layouts.
    """
    projection = model['frontend']['containerProjection']
    spec = projection['layoutResolution']
    tree = projection.get('sizingTree')
    if (not isinstance(spec,dict) or set(spec) != {'version','root','roles'}
            or type(spec['version']) is not int or spec['version'] != 1
            or not tree or 'sourceSizing' in projection or spec['root'] != tree['root']):
        raise ValueError('Layout resolution requires one explicit verified sizingTree scope')
    nodes = index_nodes(model['root'])
    bindings = tree['bindings']
    roles = spec['roles']
    if not isinstance(roles,dict) or set(roles) != set(bindings) or any(not isinstance(r,str) or r not in ROLES for r in roles.values()):
        raise ValueError('Missing, unknown or ambiguous layout resolution role')
    scope = index_nodes(nodes[spec['root']])
    wrappers = {k for k,n in scope.items() if n['kind'] != 'component'}
    if wrappers != set(bindings): raise ValueError('Incomplete layout resolution scope')
    # We cannot safely resolve arbitrary selector overlap. Fail closed instead
    # of constructing another specificity/override layer.
    reserved = set()
    for key in bindings:
        _, values, _ = reference_layout(nodes[key])
        reserved.update(values)
    for selector,css in model.get('rules', []):
        if OWNED.intersection(css) or reserved.intersection(css):
            raise ValueError('Unowned layout declaration in model rule: ' + selector)
    records = {}
    parents = {c['key']:p for p in nodes.values() for c in p.get('children', [])}
    for key in bindings:
        n = nodes[key]; sizing = n.get('sizingTree'); role = roles[key]
        if not sizing: raise ValueError('Unverified layout resolution size: ' + key)
        boundary = n.get('containerProjection')
        if role == 'viewport' and (not boundary or boundary['mode'] != 'viewport'):
            raise ValueError('Viewport role needs an explicit viewport boundary: ' + key)
        if role == 'content' and (not boundary or boundary['mode'] != 'content'):
            raise ValueError('Content role needs an explicit content boundary: ' + key)
        if boundary and role not in ('viewport','content','section'):
            raise ValueError('Container role contradicts explicit boundary: ' + key)
        leaves = n.get('children', [])
        if role == 'component' and (len(leaves) != 1 or leaves[0]['kind'] != 'component'):
            raise ValueError('Component role requires an explicit component leaf: ' + key)
        if role in ('fixed','decoration') and (sizing['width'] != 'FIXED' or sizing['height'] != 'FIXED'):
            raise ValueError('Fixed/decorative role requires captured fixed dimensions: ' + key)
        if n.get('containerShrink') and sizing['width'] == 'FIXED':
            raise ValueError('Project shrink contradicts FIXED width: ' + key)
        if 'containerAspect' in n:
            raise ValueError('Aspect projection needs a separate approved height policy: ' + key)
        for prop,value in n.get('style', {}).items():
            if prop in reserved:
                raise ValueError('Unowned layout variable in model style: ' + key + '/' + prop)
            if prop not in OWNED: continue
            if prop in ('width','height') and value == pixels(n['geometry'][prop]): continue
            if prop == 'flex' and value == 'none': continue
            if sizing.get('fixedLayout',{}).get(prop)==value or sizing.get('capturedPadding',{}).get(prop)==value:continue
            raise ValueError('Conflicting or unsupported explicit layout style: ' + key + '/' + prop)
        reference,_,extras = reference_layout(n)
        if extras: raise ValueError('Negative-gap layout resolution is not supported: ' + key)
        stages = [('project-model-style', n.get('style', {})), ('reference-layout',reference), *declaration_layers(n)]
        effective = {}; history = {}; replaced = []
        for stage,css in stages:
            origin = ('figma' if stage == 'figma-sizing-tree' else
                      'approved-project' if stage in ('approved-reflow','approved-frame-aspect') else 'project')
            if stage == 'reference-layout': origin = 'figma-reference-and-model'
            for prop,value in canonical(css).items():
                prior = history.get(prop, [])
                item = {'stage':stage,'origin':origin,'value':value}
                if prior and prior[-1]['value'] != value:
                    replaced.append({'property':prop,'previous':deepcopy(prior[-1]),'replacement':item,
                                     'reason':'Verified sizing, explicit boundary or approved reflow owns this property'})
                history.setdefault(prop, []).append(item)
                effective[prop] = value
        parent = parents.get(key)
        available = None
        if parent and parent['key'] in bindings and 'layout' in parent:
            available = parent['geometry']['width'] - parent['layout']['padding'][1] - parent['layout']['padding'][3]
        records[key] = {'role':role,'roleOrigin':'project-mapping',
                        'referenceGeometry':deepcopy(n['geometry']),
                        'origins':deepcopy(n['origins']), 'sizing':deepcopy(sizing),
                        'referenceParentInnerWidth':available,
                        'effective':effective,'history':history,'replaced':replaced,
                        'componentBoundary':{'max-width':'100%','min-width':'0'}
                            if n.get('containerConstraint') and any(c['kind']=='component' for c in leaves) else {}}
        n['resolvedLayout'] = records[key]
    minimum = min(projection['minimumViewport'], nodes[spec['root']]['geometry']['width'])
    required = known_width_requirements(records, nodes, spec['root'], minimum)
    conditional = deepcopy(projection.get('reflow', []))
    transitions = []
    for rule in conditional:
        targets = [rule['node'], *rule['children']]
        if any(k not in records for k in targets):
            raise ValueError('Approved reflow leaves layout resolution scope')
        from .layout_decisions import conditional_declarations
        states = {key:canonical(css) for key,_,css in conditional_declarations(rule)}
        transitions.append({'decision':rule['decision'],'basisSha256':rule['basisSha256'],
                            'breakpoint':rule['breakpoint'],'origin':'approved-project',
                            'effectiveChanges':states,
                            'replaced':{k:{p:records[k]['effective'].get(p) for p in css} for k,css in states.items()}})
    proof = {'version':1,'processor':'layout-resolution-v1','root':spec['root'],
             'nodes':records,'conditionalRules':conditional,'transitions':transitions,
             'knownMinimumWidthPx':required,'checkedAvailableWidthPx':minimum,
             'roleMapping':deepcopy(model['frontend']['mapping']),
             'snapshot':tree['snapshot'],'facts':deepcopy(tree['facts']),
             'unappliedMetadata':deepcopy(tree['unappliedMetadata'])}
    projection['layoutResolutionEvidence'] = proof
    return proof


def bind_scopes(scopes, nodes, project, evidence):
    """Independent trees with explicit verified vertical parent boundaries."""
    from .sizing_tree import bind_tree
    from .normalize import load_snapshot
    from .output_contract import read_file, digest
    if not isinstance(scopes,list) or not scopes:
        raise ValueError('layoutScopes requires a nonempty explicit scope list')
    seen_ids=set();owned=set();result=[]
    for scope in scopes:
        if (not isinstance(scope,dict) or set(scope)!={'id','sizingTree','layoutResolution','boundary'}
                or not isinstance(scope['id'],str) or not scope['id']
                or scope['id'] in seen_ids):
            raise ValueError('Missing or duplicate layout scope identity')
        from .composition import SLUG
        if not SLUG.fullmatch(scope['id']):raise ValueError('Unsafe scope identity')
        seen_ids.add(scope['id']);tree=scope['sizingTree']
        if not isinstance(tree,dict) or not isinstance(tree.get('bindings'),dict) or tree.get('root') not in nodes or any(k not in nodes for k in tree['bindings']):
            raise ValueError('Missing scope root or node binding')
        keys=set(tree['bindings'])
        if owned & keys:raise ValueError('Overlapping layout scope ownership')
        owned.update(keys)
        subtree=index_nodes(nodes[tree['root']])
        if {k for k,n in subtree.items() if n['kind']!='component'}!=keys:
            raise ValueError('Incomplete or nested layout scope')
        if scope['layoutResolution'].get('root')!=tree['root']:
            raise ValueError('Scope roots differ')
    # Validate all ownership before any sizing annotation is attached.
    selectors=[nodes[k]['selector'] for k in owned]
    if len(set(selectors))!=len(selectors):raise ValueError('Colliding scope selectors')
    for key in owned:
        if nodes[key]['selector']!='[data-layout-key="'+key+'"]' or nodes[key].get('attrs',{}).get('data-layout-key')!=key:
            raise ValueError('Multi-scope declarations require unique explicit layout-key selectors')
    parents={c['key']:n for n in nodes.values() for c in n.get('children',[])}
    def capture(sid):
        proof=next((e for e in evidence if e['id']==sid and e['kind']=='snapshot'),None)
        if proof is None:raise ValueError('Missing scope boundary evidence')
        if digest(read_file(project,proof['path']))!=proof['sha256']:raise ValueError('Stale scope boundary evidence')
        return load_snapshot(project/proof['path']),proof
    for scope in scopes:
        tree=scope['sizingTree'];root=nodes[tree['root']];boundary=scope['boundary']
        if not isinstance(boundary,dict) or set(boundary)!={'parent','container','snapshot','nodeId'}:
            raise ValueError('Scope needs an explicit parent boundary')
        parent=parents.get(tree['root'])
        if (parent is None or parent['key']!=boundary['parent'] or parent['key'] in owned
                or parent.get('layout',{}).get('axis')!='VERTICAL'
                or parent.get('style',{}).get('position') in ('absolute','fixed')
                ):
            raise ValueError('Unsupported scope parent; explicit vertical container required: '+tree['root'])
        container=nodes.get(boundary['container'])
        if container is None or not container.get('containerProjection'):
            raise ValueError('Missing explicit scope container boundary')
        current=parent
        while current['key']!=container['key']:
            if current.get('layout',{}).get('axis','VERTICAL')!='VERTICAL' or current.get('style',{}).get('position') in ('absolute','fixed'):
                raise ValueError('Unsupported allocation between scope and boundary')
            current=parents.get(current['key'])
            if current is None:raise ValueError('Scope boundary is not an ancestor')
        src,proof=capture(boundary['snapshot']);own,_=capture(tree['snapshot'])
        node_id=tree['bindings'][tree['root']]
        if any(not own.source.get(k) or own.source[k]!=src.source.get(k) for k in ('fileKey','pageId')):
            raise ValueError('Scope and boundary refer to different Figma sources')
        if type(src.metadata(boundary['nodeId'],'width').get('value')) not in (int,float):
            raise ValueError('Missing scope parent width evidence')
        if (own.metadata(node_id,'parent').get('value')!=boundary['nodeId']
                or {'snapshot':boundary['snapshot'],'nodes':[boundary['nodeId']]} not in parent['origins']
                or src.metadata(boundary['nodeId'],'layoutMode').get('value')!='VERTICAL'
                or abs(src.metadata(boundary['nodeId'],'width').get('value',-1)-parent['geometry']['width'])>1/64):
            raise ValueError('Scope parent provenance or geometry differs')
        for prop,value in [('itemSpacing',parent['layout']['gap']),*zip(('paddingTop','paddingRight','paddingBottom','paddingLeft'),parent['layout']['padding'])]:
            fact=src.metadata(boundary['nodeId'],prop)
            if fact['availability']!='captured' or fact.get('value')!=value:
                raise ValueError('Scope parent layout differs: '+prop)
        resolved=bind_tree(tree,nodes,project,evidence)
        root.setdefault('attrs',{})['data-layout-scope']=scope['id']
        result.append({**deepcopy(scope),'sizingTree':resolved,'boundaryEvidence':{
            'snapshot':boundary['snapshot'],'sha256':proof['sha256'],'parent':parent['key'],
            'nodeId':boundary['nodeId'],'referenceWidth':parent['geometry']['width'],'parentLayout':deepcopy(parent['layout']),
            'containerKey':container['key'],'container':deepcopy(container['containerProjection'])}})
    return result


def resolve_layout(model):
    if 'fluidLayout' in model['frontend']:
        from .fluid_layout import resolve
        return resolve(model)
    projection=model['frontend']['containerProjection']
    if 'layoutScopes' not in projection:return _resolve_one(model)
    records={};proofs=[];rules=[];transitions=[]
    for scope in projection['layoutScopes']:
        keys=set(scope['sizingTree']['bindings'])
        local={**projection,'sizingTree':scope['sizingTree'],'layoutResolution':scope['layoutResolution'],
               'reflow':[r for r in projection.get('reflow',[]) if r['node'] in keys]}
        view={**model,'frontend':{**model['frontend'],'containerProjection':local}}
        proof=_resolve_one(view)
        if records.keys() & proof['nodes'].keys():raise ValueError('Overlapping resolved scope ownership')
        for key,record in proof['nodes'].items():record['scope']=scope['id']
        records.update(proof['nodes']);rules.extend(proof['conditionalRules']);transitions.extend(proof['transitions'])
        proofs.append({'id':scope['id'],'boundary':deepcopy(scope['boundaryEvidence']),'resolution':proof})
    if len(rules)!=len(projection.get('reflow',[])):raise ValueError('Reflow is not owned by an active scope')
    proof={'version':2,'processor':'layout-resolution-multiscope-v1','nodes':records,
           'scopes':proofs,'conditionalRules':rules,'transitions':transitions}
    projection['layoutResolutionEvidence']=proof
    return proof


def verify_resolution(model):
    """Reject stale in-memory bindings instead of serializing forged final CSS."""
    if 'fluidLayout' in model['frontend']:
        from .fluid_layout import verify
        return verify(model)
    clone = deepcopy(model)
    expected = resolve_layout(clone)
    actual = model['frontend']['containerProjection'].get('layoutResolutionEvidence')
    actual_nodes = {k:n['resolvedLayout'] for k,n in index_nodes(model['root']).items() if 'resolvedLayout' in n}
    if actual != expected or actual_nodes != expected['nodes']:
        raise ValueError('Stale layout resolution; rebind reviewed model before rendering')
