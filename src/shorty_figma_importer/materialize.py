"""Opt-in, guarded value transfer into an existing Composition (no rendering)."""
from copy import deepcopy
import re

from .adapters.captured_content import apply_style_bindings, paint_color
from .asset_resolver import AssetStore
from .normalize import load_snapshot
from .output_contract import digest, json_bytes, parse_json, read_file, validate_evidence


def index(root):
    result = {}
    def visit(node):
        if node['key'] in result:
            raise ValueError('Duplicate composition node: ' + node['key'])
        result[node['key']] = node
        for child in node.get('children', []):
            visit(child)
    visit(root)
    return result


def field(container, path):
    if not isinstance(path, list) or not path or any(
            not ((isinstance(step, str) and step) or (type(step) is int and step >= 0)) for step in path):
        raise ValueError('Invalid field path')
    for step in path[:-1]:
        container = container[step]
    key = path[-1]
    if not ((isinstance(container, dict) and isinstance(key, str)) or
            (isinstance(container, list) and type(key) is int and key < len(container))):
        raise ValueError('Field parent or index is missing')
    return container, key


def guard(container, key, expected):
    present = key in container if isinstance(container, dict) else True
    if not isinstance(expected, dict) or type(expected.get('present')) is not bool:
        raise ValueError('Missing explicit expected-value guard')
    if set(expected) != ({'present', 'value'} if expected['present'] else {'present'}):
        raise ValueError('Invalid expected-value guard')
    if present != expected['present'] or (present and json_bytes(container[key]) != json_bytes(expected['value'])):
        raise ValueError('Existing Composition value conflicts with confirmed input guard')


def schema_value(model, project, instance, path, value):
    metadata = 'components/{0}/{0}.json'.format(instance['component'])
    resource = next(r for r in model['resources'] if r['path'] == metadata)
    content = read_file(project, resource['source'])
    if digest(content) != resource['sha256']:
        raise ValueError('Component metadata checksum differs')
    schema = parse_json(content)['dataSchema']
    for step in path:
        schema = schema['items'] if type(step) is int else schema['properties'][step]
    # Deliberately bounded leaf validation; full schema validation remains Shorty's job.
    # default is an annotation only. Never fill a missing target or replace invalid input.
    if set(schema) - {'type', 'enum', 'pattern', 'minimum', 'maximum', 'minLength', 'maxLength', 'description', 'title', 'default'}:
        raise ValueError('Unsupported bound leaf schema')
    kinds = {'string': lambda x:isinstance(x, str), 'integer':lambda x:type(x) is int,
             'number':lambda x:type(x) in (int, float), 'boolean':lambda x:type(x) is bool}
    kind = schema.get('type')
    if kind is not None and (kind not in kinds or not kinds[kind](value)):
        raise ValueError('Bound value does not match component field type')
    if 'enum' in schema and not any(json_bytes(value) == json_bytes(v) for v in schema['enum']):
        raise ValueError('Bound value differs from component enum')
    if 'pattern' in schema and (not isinstance(value, str) or re.search(schema['pattern'], value) is None):
        raise ValueError('Bound value differs from component pattern')
    for name, compare in [('minimum', lambda a,b:a < b), ('maximum', lambda a,b:a > b),
                          ('minLength', lambda a,b:len(a) < b), ('maxLength', lambda a,b:len(a) > b)]:
        if name in schema and compare(value, schema[name]):
            raise ValueError('Bound value violates ' + name)


def origin(node, snapshot, node_id):
    origins = node.setdefault('origins', [])
    proof = next((p for p in origins if p['snapshot'] == snapshot), None)
    if proof is None:
        origins.append({'snapshot':snapshot, 'nodes':[node_id]})
    elif node_id not in proof['nodes']:
        proof['nodes'].append(node_id)


def materialize(model, project, path, *, binding_ids=None):
    """Return a new model and audit report. Inputs and project files are never written.

    A confirmed declaration authorizes only its guarded value targets. It is not a
    release approval, and snapshot hashes are not immutable Figma revision IDs.
    """
    raw = read_file(project, path)
    contract = parse_json(raw)
    if contract.get('format') != 'shorty-confirmed-bindings' or type(contract.get('version')) is not int or contract['version'] != 1:
        raise ValueError('Unsupported confirmed binding contract')
    if set(contract) - {'format', 'version', 'sources', 'bindings', 'preserve'}:
        raise ValueError('Unsupported confirmed binding contract fields')
    if not isinstance(contract.get('bindings'), list) or not isinstance(contract.get('preserve', []), list):
        raise ValueError('Bindings and preserve must be lists')
    if len({r['path'] for r in model['resources']}) != len(model['resources']):
        raise ValueError('Ambiguous Composition resource paths')
    if binding_ids is not None:
        selected = set(binding_ids)
        available = [b.get('id') for b in contract['bindings']]
        if len(available) != len(set(available)) or selected - set(available):
            raise ValueError('Missing or ambiguous selected binding')
        contract['bindings'] = [b for b in contract['bindings'] if b['id'] in selected]
        contract['preserve'] = [p for p in contract.get('preserve', []) if p['binding'] in selected]
    allowed = {
        'text': {'instance', 'field', 'expected', 'run', 'presentation'},
        'style': {'target', 'property', 'sourcePath', 'convert', 'expected'},
        'media': {'nodeType', 'instance', 'fields', 'expected', 'expectedAssets', 'asset'},
    }
    for binding in contract['bindings']:
        if not isinstance(binding, dict):
            raise ValueError('Binding must be an object')
        if binding.get('confirmed') is True:
            kind = binding.get('kind')
            if kind not in allowed:
                raise ValueError('Unsupported confirmed binding kind: ' + str(kind))
            if set(binding) - (allowed[kind] | {'id', 'confirmed', 'kind', 'snapshot', 'nodeId'}):
                raise ValueError('Unsupported fields in binding ' + str(binding.get('id')))
            if kind == 'style':
                steps = binding.get('sourcePath')
                if not isinstance(steps, list) or not steps or any(
                        not (isinstance(step, str) or (type(step) is int and step >= 0)) for step in steps):
                    raise ValueError('Invalid sourcePath in binding ' + str(binding.get('id')))
    if model.get('version') != 1:
        raise ValueError('Materialization requires the source Composition v1 before frontend projection')
    result = deepcopy(model)
    nodes = index(result['root'])
    evidence = validate_evidence(result['evidence'])
    sources = validate_evidence(contract['sources'])
    cache = {}
    for key, proof in sources.items():
        if proof['kind'] != 'snapshot' or evidence.get(key) != proof:
            raise ValueError('Confirmed snapshot differs from Composition evidence: ' + key)
        content = read_file(project, proof['path'])
        if digest(content) != proof['sha256']:
            raise ValueError('Confirmed snapshot checksum differs: ' + key)
        source = load_snapshot(project / proof['path'])
        if source.sha256 != proof['sha256']:
            raise ValueError('Snapshot changed during materialization')
        if source.source.get('fileKey') != proof['figma']['fileKey'] or source.source.get('pageId') != proof['figma']['pageId']:
            raise ValueError('Snapshot Figma identity differs from confirmed evidence')
        cache[key] = source
    # Reuse the existing converter in one batch (its snapshot cache is per call).
    converted = {}
    for binding in contract['bindings']:
        if binding.get('confirmed') is True and binding.get('kind') == 'style':
            bid = binding.get('id')
            if bid in converted:
                raise ValueError('Duplicate binding ID: ' + str(bid))
            converted[bid] = {'origins':[]}
    specs = []
    for binding in contract['bindings']:
        if binding.get('confirmed') is True and binding.get('kind') == 'style':
            try:
                specs.append({'snapshot':sources[binding['snapshot']]['path'], 'nodeId':binding['nodeId'],
                              'target':binding['id'], 'property':binding['property'],
                              'path':binding['sourcePath'], 'convert':binding['convert']})
            except KeyError as exc:
                raise ValueError('Invalid style binding ' + str(binding.get('id'))) from exc
    try:
        apply_style_bindings(converted, project, specs)
    except (KeyError, IndexError, TypeError, ValueError, StopIteration) as exc:
        # Error path only: identify the exact binding without losing the fast batch cache.
        for spec in specs:
            try:
                apply_style_bindings({spec['target']:{'origins':[]}}, project, [spec])
            except (KeyError, IndexError, TypeError, ValueError, StopIteration) as detail:
                raise ValueError(f"Binding {spec['target']}: {detail}") from detail
        raise ValueError('Confirmed style bindings: ' + str(exc)) from exc
    exceptions = {}
    for item in contract.get('preserve', []):
        if item['binding'] in exceptions or not item.get('reason'):
            raise ValueError('Duplicate or unexplained preserved binding')
        exceptions[item['binding']] = item
    report = {'version':1, 'contract':path, 'sha256':digest(raw), 'applied':[], 'preserved':[], 'unconfirmed':[]}
    if binding_ids is not None:
        report['diagnosticSubset'] = sorted(binding_ids)
    ids, targets = set(), []
    store = AssetStore(project)

    def claim(target):
        for previous in targets:
            size = min(len(previous), len(target))
            if previous[:size] == target[:size]:
                raise ValueError('Duplicate or overlapping binding target: ' + str(target))
        targets.append(target)

    def assign(instance_id, target_path, expected, value):
        claim(('instance', instance_id, *target_path))
        instance = result['instances'][instance_id]
        schema_value(result, project, instance, target_path, value)
        container, key = field(instance['data'], target_path)
        guard(container, key, expected)
        if (key in container if isinstance(container, dict) else True):
            old = container[key]
            if old is not None and type(old) is not type(value):
                raise ValueError('Existing value type conflicts with source')
        container[key] = value

    for binding in contract['bindings']:
        bid = binding.get('id')
        if not isinstance(bid, str) or not bid or bid in ids:
            raise ValueError('Missing or duplicate binding ID')
        ids.add(bid)
        try:
            if type(binding.get('confirmed')) is not bool:
                raise ValueError('Binding must explicitly declare confirmation')
            if not binding['confirmed']:
                report['unconfirmed'].append(bid)
                continue
            sid, node_id = binding['snapshot'], binding['nodeId']
            source = cache[sid]
            node = source.nodes[node_id]
            kind = binding['kind']
            if kind == 'text':
                runs, offset = node['runs'], 0
                if node['type'] != 'TEXT' or not runs:
                    raise ValueError('Missing captured text runs')
                presentation=binding.get('presentation','legacy')
                if presentation not in ('legacy','separate-runs'):raise ValueError('Unsupported text presentation binding')
                for run in runs:
                    if run['start'] != offset or run['end'] - offset != len(run['characters'].encode('utf-16-le')) // 2:
                        raise ValueError('Invalid captured text range')
                    offset = run['end']
                    if presentation=='legacy' and (run.get('hyperlink') or run.get('textCase', 'ORIGINAL') != 'ORIGINAL'
                            or run.get('textDecoration', 'NONE') != 'NONE' or len(run['fills']) != 1):
                        raise ValueError('Unsupported captured run semantics')
                    if presentation=='legacy':paint_color(run['fills'][0], source, node_id)
                if ''.join(r['characters'] for r in runs) != node['characters']:
                    raise ValueError('Captured text runs differ from characters')
                number = binding.get('run', 0)
                if 'run' not in binding and len(runs) != 1:
                    raise ValueError('Mixed text requires an explicit run binding')
                if type(number) is not int or number < 0:
                    raise ValueError('Invalid text run index')
                value = runs[number]['characters']
                assign(binding['instance'], binding['field'], binding['expected'], value)
            elif kind == 'style':
                target, prop = binding['target'], binding['property']
                if not isinstance(prop, str) or not re.fullmatch(r'--[a-z][a-z0-9-]*|[a-z][a-z0-9-]*', prop):
                    raise ValueError('Invalid CSS property')
                claim(('style', target, prop))
                value = converted[bid]['style'][prop]
                style = nodes[target].setdefault('style', {})
                guard(style, prop, binding['expected'])
                if bid in exceptions:
                    exception = exceptions.pop(bid)
                    if value != exception['expectedSource'] or style.get(prop) != exception['value']:
                        raise ValueError('Preserved exception or captured source changed; review required')
                    report['preserved'].append({'binding':bid, 'source':value, 'value':style[prop], 'reason':exception['reason']})
                    continue
                if prop in style and not isinstance(style[prop], str):
                    raise ValueError('Existing style is not a CSS string')
                style[prop] = value
                origin(nodes[target], sid, node_id)
            elif kind == 'media':
                if node['type'] != binding['nodeType']:
                    raise ValueError('Media node type differs from confirmed export')
                asset = binding['asset']
                if set(asset) - {'source', 'sha256', 'format', 'size', 'name'}:
                    raise ValueError('Unsupported media export fields')
                content = read_file(project, asset['source'])
                target = store.stage(content, file_format=asset['format'], expected_sha256=asset['sha256'],
                                     size=asset['size'], name=asset.get('name'))
                instance = result['instances'][binding['instance']]
                if instance.get('assets', []) != binding['expectedAssets']:
                    raise ValueError('Existing instance asset references conflict')
                for prop, value in zip(('src', 'width', 'height'), (target, *asset['size'])):
                    assign(binding['instance'], binding['fields'][prop], binding['expected'][prop], value)
                instance['assets'] = [target]
                resource = next((r for r in result['resources'] if r['path'] == target), None)
                if resource is not None and (resource['sha256'] != asset['sha256'] or resource['requires']):
                    raise ValueError('Media resource target collision')
                if resource is not None and digest(read_file(project, resource['source'])) != asset['sha256']:
                    raise ValueError('Existing media resource differs from confirmed bytes')
                if resource is None:
                    resource = {'path':target, 'source':asset['source'], 'sha256':asset['sha256'],
                                'requires':[], 'state':'generated', 'origins':[]}
                    result['resources'].append(resource)
                origin(resource, sid, node_id)
                proof = {'id':'source-asset:' + asset['source'], 'kind':'source-asset',
                         'path':asset['source'], 'sha256':asset['sha256']}
                if proof['id'] in evidence and evidence[proof['id']] != proof:
                    raise ValueError('Conflicting media evidence')
                if proof['id'] not in evidence:
                    result['evidence'].append(proof); evidence[proof['id']] = proof
            else:
                raise ValueError('Unsupported confirmed binding kind: ' + str(kind))
            report['applied'].append({'binding':bid, 'kind':kind, 'snapshot':sid, 'nodeId':node_id})
        except (KeyError, IndexError, TypeError, ValueError, StopIteration) as exc:
            raise ValueError(f'Binding {bid}: {exc}') from exc
    if exceptions:
        raise ValueError('Preserved exception has no confirmed style binding: ' + ', '.join(exceptions))
    proof = {'id':'mapping:' + path, 'kind':'mapping', 'path':path, 'sha256':digest(raw), 'version':'confirmed-bindings-1'}
    if proof['id'] in evidence and evidence[proof['id']] != proof:
        raise ValueError('Conflicting materialization mapping evidence')
    if proof['id'] not in evidence:
        result['evidence'].append(proof)
    if proof['id'] not in result['mappings']:
        result['mappings'].append(proof['id'])
    for source in sources.values():
        if digest(read_file(project, source['path'])) != source['sha256']:
            raise ValueError('Source changed during materialization')
    if read_file(project, path) != raw:
        raise ValueError('Binding contract changed during materialization')
    return parse_json(json_bytes(result)), report
