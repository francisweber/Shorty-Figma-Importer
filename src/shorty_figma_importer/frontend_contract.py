"""Explicit project semantics and function facts; never infer roles from Figma geometry."""
from copy import deepcopy
import re
from urllib.parse import urlsplit
from .output_contract import digest, parse_json, read_file, file_kind

TAGS = {'div', 'header', 'nav', 'main', 'footer', 'section', 'aside', 'article', 'form'}
ATTRS = {'id', 'aria-label', 'aria-labelledby', 'aria-describedby'}
STATUSES = {'confirmed', 'unknown', 'static-preview'}


def contract_check(spec):
    if spec.get('format') != 'shorty-frontend-quality' or spec.get('version') != 1:
        raise ValueError('Unsupported frontend quality contract')
    page = spec['page']
    if page['type'] not in ('page', 'fragment') or page['mode'] not in ('static-reference', 'functional', 'fluid-preview'):
        raise ValueError('Invalid frontend page scope')
    fluid='fluidLayout' in spec
    if fluid != (page['mode']=='fluid-preview') or fluid and 'containerProjection' in spec:
        raise ValueError('Fluid layout requires an exclusive explicit fluid-preview mode')
    if fluid:
        from .fluid_layout import contract_check as fluid_check
        fluid_check({k:v for k,v in spec['fluidLayout'].items() if k!='resolution'})
    widths = page['viewports']
    if (not isinstance(widths, list) or not widths or len(set(widths)) != len(widths)
            or any(type(w) is not int or not 320 <= w <= 7680 for w in widths)
            or page['referenceViewport'] not in widths):
        raise ValueError('Invalid frontend reference/viewports')
    if any(tag not in TAGS - {'div'} for tag in page['requiredLandmarks']):
        raise ValueError('Invalid required landmark')
    seen = set()
    for item in spec.get('interactions', []):
        if (not isinstance(item.get('id'), str) or not re.fullmatch(r'[a-z][a-z0-9-]*', item['id'])
                or item['id'] in seen or item.get('status') not in STATUSES
                or item.get('kind') not in ('link','action','form-preview') or not item.get('reason')):
            raise ValueError('Invalid function status contract')
        seen.add(item['id'])
        if item['status'] == 'confirmed':
            if not item.get('target') or not item.get('evidence'):
                raise ValueError('Confirmed interaction needs target evidence')
        elif 'target' in item or 'evidence' in item:
            raise ValueError('Unconfirmed interaction cannot carry a target')


def semantic(node, value):
    if node['kind'] not in ('container', 'stack', 'section') or value['tag'] not in TAGS:
        raise ValueError('Unsupported semantic target/tag')
    attrs = value.get('attrs', {})
    if any(k not in ATTRS or not isinstance(v, str) or not v.strip() for k,v in attrs.items()):
        raise ValueError('Unsupported semantic attribute')
    if 'id' in attrs and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', attrs['id']):
        raise ValueError('Invalid semantic ID')
    node['tag'] = value['tag']
    node.setdefault('attrs', {}).update(attrs)
    node['attrs']['data-frontend-node'] = node['key']


def confirmed_target(project, item):
    if item['kind'] != 'link':
        raise ValueError('Confirmed actions require an implemented handler; only evidenced links are supported')
    proof = item['evidence']
    raw = read_file(project, proof['path'])
    if digest(raw) != proof['sha256']:
        raise ValueError('Interaction evidence checksum mismatch')
    value = parse_json(raw)
    # An explicit key path, not execution or a heuristic search.
    for key in proof['keys']:
        value = value[key]
    target = item['target']
    if value != target or not isinstance(target, str) or not target or any(ord(c) < 33 for c in target):
        raise ValueError('Interaction target differs from its evidence')
    url = urlsplit(target)
    if target.startswith('//') or url.scheme not in ('', 'https', 'http', 'mailto', 'tel'):
        raise ValueError('Unsafe interaction target')
    if url.scheme in ('http', 'https') and not url.netloc:
        raise ValueError('Invalid interaction URL')
    return {'id': 'mapping:' + proof['path'], 'kind':'mapping', 'path':proof['path'],
            'sha256':proof['sha256'], 'version':'1'}


def apply_contract(model, project, path):
    raw = read_file(project, path)
    spec = parse_json(raw)
    contract_check(spec)
    if not isinstance(spec.get('semantics', {}), dict):
        raise ValueError('Semantic project mapping must be keyed by model node')
    result = deepcopy(model)
    if result['version'] != 1 or 'frontend' in result:
        raise ValueError('Frontend contract requires an unextended v1 source model')
    # Resolve references before addressing exact, explicit node keys.
    from .composition import expand
    result['root'] = expand(result['root'], result.get('sections', {}))
    result['sections'] = {}
    nodes = {}
    def collect(node):
        if node['key'] in nodes: raise ValueError('Duplicate frontend model target')
        nodes[node['key']] = node
        for child in node.get('children', []): collect(child)
    collect(result['root'])
    for key, value in spec.get('semantics', {}).items(): semantic(nodes[key], value)
    # A prefix group preserves the existing stack and captured child coordinates.
    # Its main role and exact member list are project decisions, not inferred semantics.
    for group in spec.get('groups', []):
        parent = nodes[group['parent']]
        children = parent['children']; members = group['children']; layout = parent['layout']
        if (not members or [c['key'] for c in children[:len(members)]] != members
                or layout['axis'] != 'VERTICAL' or layout['gap'] != 0 or any(layout['padding'])
                or children[0]['geometry']['y'] != 0 or group['key'] in nodes):
            raise ValueError('Semantic grouping requires an explicit contiguous zero-gap stack prefix')
        selected = children[:len(members)]
        height = selected[-1]['geometry']['y'] + selected[-1]['geometry']['height']
        wrapper = {'key':group['key'], 'kind':'stack', 'geometry':{
            'x':0, 'y':0, 'width':parent['geometry']['width'], 'height':height},
            'attrs':{'data-frontend-group':group['key']},
            'selector':'[data-frontend-group="' + group['key'] + '"]',
            'layout':{**deepcopy(layout), 'prefix':'--' + group['key'], 'reserveHeight':False},
            'origins':deepcopy(parent['origins']), 'children':selected}
        if 'fluidLayout'in spec:
            wrapper['attrs']['data-layout-key']=wrapper['key']
            wrapper['selector']='[data-layout-key="'+wrapper['key']+'"]'
        semantic(wrapper, group)
        parent['children'] = [wrapper, *children[len(members):]]
        nodes[wrapper['key']] = wrapper
    projection = None
    if 'fluidLayout' in spec and 'resolution' in spec['fluidLayout']:
        raise ValueError('Input fluid contract cannot contain forged resolution')
    if 'containerProjection' in spec:
        from .container_projection import bind_projection
        projection = bind_projection(spec['containerProjection'], nodes, spec['page'],
                                     project=project, evidence=result['evidence'])
    if projection is not None and 'reflow' in projection:
        from .layout_decisions import bind_reflow
        projection['reflow']=bind_reflow(projection['reflow'],result,model,nodes,project,spec['page'])
    records = {r['path']:r for r in result['resources']}
    for entry in spec.get('resources', []):
        target = entry['path']
        if file_kind(target) not in ('component-template','component-metadata','component-scss','layout-template'):
            raise ValueError('Frontend resource is not a component/layout contract')
        old = records.get(target)
        if (old or {}).get('sha256') != entry.get('expectedSha256'):
            raise ValueError('Frontend resource differs from reviewed source')
        content = read_file(project, entry['source'])
        if digest(content) != entry['sha256']: raise ValueError('Frontend resource checksum mismatch')
        resource = {'path':target, 'source':entry['source'], 'sha256':entry['sha256'],
                    'state':'generated', 'origins':deepcopy(result['root']['origins']),
                    'requires':deepcopy((old or {}).get('requires', []))}
        records[target] = resource
    result['resources'] = list(records.values())
    if 'layout' in spec:
        if spec['layout'] not in records: raise ValueError('Missing explicit frontend layout')
        result['page']['layout'] = spec['layout']
    for instance, fields in spec.get('instances', {}).items():
        target = result['instances'][instance]
        metadata = records['components/' + target['component'] + '/' + target['component'] + '.json']
        schema = parse_json(read_file(project, metadata['source']))['dataSchema']
        if any(field not in schema['properties'] for field in fields):
            raise ValueError('Frontend data field is not declared by its component schema')
        target['data'].update(deepcopy(fields))
    if 'fluidLayout' in spec:
        # Managed style inputs must survive candidate output and remain hash-bound.
        for component in spec['fluidLayout']['components']:
            style='components/'+component+'/'+component+'.scss'
            resource=next((r for r in result['resources'] if r['path']==style),None)
            if resource is None or resource['source']==style:
                raise ValueError('Fluid component stylesheet needs a separate immutable input path')
            if digest(read_file(project,resource['source']))!=resource['sha256']:
                raise ValueError('Fluid component source checksum mismatch')
            proof={'id':'mapping:'+resource['source'],'kind':'mapping','path':resource['source'],
                   'sha256':resource['sha256'],'version':'fluid-component-root-v1'}
            result['evidence'].append(proof);result['mappings'].append(proof['id'])
    evidence = {'id':'mapping:' + path, 'kind':'mapping', 'path':path, 'sha256':digest(raw), 'version':'1'}
    result['evidence'].append(evidence); result['mappings'].append(evidence['id'])
    seen = set(); interactions = []
    for item in spec.get('interactions', []):
        key = item['id']; node = nodes[item['node']]
        if (not re.fullmatch(r'[a-z][a-z0-9-]*', key) or key in seen
                or item['status'] not in STATUSES or item['kind'] not in ('link','action','form-preview')
                or not item.get('reason') or node['kind'] not in ('container','stack','section')):
            raise ValueError('Invalid or ambiguous function status')
        seen.add(key)
        component_instance=item.get('componentInstance')
        if component_instance is not None:
            children=node.get('children',[])
            if len(children)!=1 or children[0]['kind']!='component' or children[0]['instance']!=component_instance:
                raise ValueError('Interaction instance is not the declared component boundary')
            def count_binding(value):
                if isinstance(value,dict):return int(value.get('interactionId')==key)+sum(count_binding(v) for v in value.values())
                if isinstance(value,list):return sum(count_binding(v) for v in value)
                return 0
            if count_binding(result['instances'][component_instance]['data'])!=1:
                raise ValueError('Missing or ambiguous component interaction binding')
        elif node.setdefault('attrs', {}).get('data-frontend-interaction'):
            raise ValueError('Multiple interactions require separate explicit targets')
        if item['status'] != 'confirmed' and ('target' in item or 'evidence' in item):
            raise ValueError('Unconfirmed interaction cannot carry a target')
        if item['status'] == 'confirmed':
            proof = confirmed_target(project, item)
            result['evidence'].append(proof); result['mappings'].append(proof['id'])
        if component_instance is None:node['attrs']['data-frontend-interaction'] = key
        interactions.append({**deepcopy(item), 'origins':deepcopy(node['origins'])})
    proofs = {}
    for proof in result['evidence']:
        if proof['id'] in proofs and proofs[proof['id']] != proof:
            raise ValueError('Conflicting frontend evidence')
        proofs[proof['id']] = proof
    result['evidence'] = list(proofs.values())
    result['mappings'] = list(dict.fromkeys(result['mappings']))
    result['version'] = 2
    result['frontend'] = {'format':spec['format'], 'version':1, 'page':deepcopy(spec['page']),
                          'pageId':result['page']['id'], 'mapping':evidence,
                          'interactions':interactions,
                          'semantics':[{"key":key, **deepcopy(value)} for key,value in spec.get('semantics', {}).items()] +
                              [{"key":g['key'], "tag":g['tag'], "attrs":g.get('attrs', {})} for g in spec.get('groups', [])]}
    if 'fluidLayout' in spec:
        result['frontend']['fluidLayout']=deepcopy(spec['fluidLayout'])
    if projection is not None:
        result['frontend']['containerProjection'] = projection
        from .preflight import applied_decisions
        applied=applied_decisions(projection)
        if applied and 'preflight' in result:
            result['preflight']['rulesApplied']=True
            result['preflight']['appliedDecisions']=applied
    if 'fluidLayout' in spec or projection is not None and ('layoutResolution' in projection or 'layoutScopes' in projection):
        from .layout_resolution import resolve_layout
        resolve_layout(result)
    if 'responsiveViews' in spec:
        if not isinstance(spec['responsiveViews'],str) or 'fluidLayout'not in spec:raise ValueError('Responsive views need an explicit Fluid contract')
        from .multi_view import bind_views
        bind_views(result,project,spec['responsiveViews'])
    return result
