"""Optional, read-only preflight decision records. No rule executor or approval CLI."""
from copy import deepcopy
import re

from .normalize import load_snapshot
from .output_contract import (DIGEST, NODE, checked, digest, json_bytes,
                              parse_json, read_file, validate_evidence)

DEFAULT_POLICY = {
    'mobileFirst': True, 'breakpoints': [768, 1024], 'additionalBreakpoints': [],
    'scaleNormalContent': False, 'containerSizing': 'flexible',
    'contentSizing': 'intrinsic', 'structuralChanges': 'evidenced-or-approved',
}
STATES = {'automatic', 'proposed', 'approved', 'unresolved'}
SLUG = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*')
PROPERTY = re.compile(r'[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z][A-Za-z0-9]*)*')


def _object(value, required, optional=()):
    if (not isinstance(value, dict) or set(value) - set(required) - set(optional)
            or set(required) - set(value)):
        raise ValueError('Invalid preflight object fields')


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Preflight requires a nonempty string')


def _list(value):
    if not isinstance(value, list):
        raise ValueError('Preflight requires a list')


def validate_decisions(spec):
    """Validate JSON structure, lifecycle and safe defaults, without changing it."""
    _object(spec, ('format', 'version', 'policy', 'evidence', 'decisions'))
    if spec['format'] != 'shorty-preflight-decisions' or type(spec['version']) is not int or spec['version'] != 1:
        raise ValueError('Unsupported preflight decision contract')
    policy = spec['policy']
    _object(policy, DEFAULT_POLICY)
    for key, value in DEFAULT_POLICY.items():
        if key != 'additionalBreakpoints' and (type(policy[key]) is not type(value) or policy[key] != value):
            raise ValueError('Unsupported preflight policy: ' + key)
    _list(policy['additionalBreakpoints'])
    widths = {768, 1024}
    for extra in policy['additionalBreakpoints']:
        _object(extra, ('width', 'decision'))
        if type(extra['width']) is not int or not 320 <= extra['width'] <= 7680 or extra['width'] in widths:
            raise ValueError('Invalid additional breakpoint')
        _text(extra['decision']); widths.add(extra['width'])
    validate_evidence(spec['evidence'])
    _list(spec['decisions'])
    seen = set()
    for item in spec['decisions']:
        _object(item, ('id', 'status', 'origin', 'scope', 'reason', 'evidence'), ('rule', 'question', 'approval'))
        if not isinstance(item['id'], str) or not SLUG.fullmatch(item['id']) or item['id'] in seen:
            raise ValueError('Duplicate or invalid preflight decision ID')
        seen.add(item['id'])
        if (not isinstance(item['status'], str) or item['status'] not in STATES
                or not isinstance(item['origin'], str) or item['origin'] not in ('figma', 'project', 'derived')):
            raise ValueError('Invalid preflight status/origin')
        _text(item['reason']); _list(item['evidence'])
        if (not item['evidence'] or any(not isinstance(x, str) for x in item['evidence'])
                or len(set(item['evidence'])) != len(item['evidence'])):
            raise ValueError('Invalid decision evidence references')
        scope = item['scope']; _object(scope, ('composition', 'snapshot', 'nodes'))
        _text(scope['composition']); _text(scope['snapshot']); _list(scope['nodes'])
        if (not scope['nodes'] or any(not isinstance(n, str) or not NODE.fullmatch(n) for n in scope['nodes'])
                or len(set(scope['nodes'])) != len(scope['nodes'])):
            raise ValueError('Invalid preflight node scope')
        if item['status'] == 'unresolved':
            if 'rule' in item or 'approval' in item or 'question' not in item:
                raise ValueError('Unresolved decision requires only a question')
            _text(item['question'])
        else:
            if 'question' in item or 'rule' not in item:
                raise ValueError('Preflight decision requires a rule')
            rule = item['rule']; _object(rule, ('property', 'value'))
            if not isinstance(rule['property'], str) or not PROPERTY.fullmatch(rule['property']):
                raise ValueError('Invalid preflight rule property')
            key = rule['property'].removeprefix('responsive.')
            if rule['property'].startswith('responsive.') and key in DEFAULT_POLICY and (type(rule['value']) is not type(policy[key]) or rule['value'] != policy[key]):
                raise ValueError('Rule contradicts preflight policy')
        if item['status'] == 'automatic' and item['origin'] != 'figma':
            raise ValueError('Automatic decisions require direct Figma facts')
        if item['status'] in ('proposed', 'approved') and item['origin'] not in ('project', 'derived'):
            raise ValueError('Project decision requires project/derived origin')
        if item['status'] == 'approved':
            _object(item.get('approval'), ('by', 'basisSha256')); _text(item['approval']['by'])
            if not isinstance(item['approval']['basisSha256'], str) or not DIGEST.fullmatch(item['approval']['basisSha256']):
                raise ValueError('Invalid preflight review basis hash')
        elif 'approval' in item:
            raise ValueError('Only explicitly approved decisions carry approval')
    # Canonical serialization also rejects non-JSON / nonfinite rule values.
    json_bytes(spec)


def _context(project, data, composition):
    if composition not in data['compositions']:
        raise ValueError('Unknown preflight composition')
    selected = data['compositions'][composition]
    paths = [selected['model']]
    if 'frontend' in selected: paths.append(selected['frontend'])
    if data['mapping']['adapter'] != 'model-v1':
        paths.append(data['mapping']['directory'] + '/provider-bindings.json')
    return {'importer': data['importer'], 'contracts': data['contracts'],
            'figma': data['figma'], 'mapping': data['mapping'], 'composition': selected,
            'configuredInputs': {path: digest(read_file(project, path)) for path in sorted(paths)}}


def decision_basis(project, data, spec, item):
    """Compute a review identity, never create an approval or change any files."""
    evidence = {entry['id']: entry for entry in spec['evidence']}
    if set(item['evidence']) - evidence.keys():
        raise ValueError('Missing preflight evidence reference')
    core = {key: item[key] for key in ('id', 'origin', 'scope', 'reason', 'evidence')}
    core.update({key: item[key] for key in ('rule', 'question') if key in item})
    return digest(json_bytes({'contractVersion': spec['version'], 'policy': spec['policy'],
        'decision': core, 'evidence': [evidence[key] for key in sorted(item['evidence'])],
        'context': _context(project, data, item['scope']['composition'])}))


def load_preflight(project, path, data):
    """Read and verify optional project decisions against their declared inputs."""
    raw = read_file(project, path); spec = parse_json(raw); validate_decisions(spec)
    evidence = {entry['id']: entry for entry in spec['evidence']}
    snapshots = {}
    for record in evidence.values():
        content = checked(read_file(project, record['path']), record)
        if record['kind'] == 'snapshot':
            capture = load_snapshot(project / record['path'], payload=content)
            if any(capture.source.get(k) != record['figma'][k] for k in ('fileKey', 'pageId')):
                raise ValueError('Preflight snapshot provenance mismatch')
            if capture.source['fileKey'] != data['figma']['fileKey']:
                raise ValueError('Preflight snapshot belongs to another Figma file')
            snapshots[record['id']] = capture
    bases = {}
    for item in spec['decisions']:
        scope = item['scope']; snapshot = scope['snapshot']
        if snapshot not in snapshots or snapshot not in item['evidence']:
            raise ValueError('Preflight scope requires captured snapshot evidence')
        capture = snapshots[snapshot]
        if set(scope['nodes']) - capture.nodes.keys():
            raise ValueError('Preflight scope contains uncaptured nodes')
        bases[item['id']] = decision_basis(project, data, spec, item)
        if item['status'] == 'approved' and item['approval']['basisSha256'] != bases[item['id']]:
            raise ValueError('Stale preflight approval: ' + item['id'])
        if item['status'] == 'automatic':
            for node in scope['nodes']:
                fact = capture.metadata(node, item['rule']['property'])
                if (fact['availability'] == 'not-captured' or fact.get('status') != 'observed'
                        or json_bytes(fact['value']) != json_bytes(item['rule']['value'])):
                    raise ValueError('Automatic rule is not backed by captured facts: ' + item['id'])
    decisions = {item['id']: item for item in spec['decisions']}
    for extra in spec['policy']['additionalBreakpoints']:
        choice = decisions.get(extra['decision'], {})
        if (choice.get('status') != 'approved' or choice.get('rule') !=
                {'property': 'responsive.breakpoint', 'value': extra['width']}):
            raise ValueError('Additional breakpoint needs an explicit current approval')
    return {'path': path, 'sha256': digest(raw), 'spec': spec, 'decisionBases': bases}


def applied_decisions(projection):
    """Executed decisions only; proposed mappings never become approvals."""
    result=[r['decision'] for r in projection.get('reflow',[])]
    trees=[s['sizingTree'] for s in projection.get('layoutScopes',[])]
    if 'sizingTree' in projection:trees.append(projection['sizingTree'])
    result.extend(p['decision'] for t in trees for p in t.get('framePolicies',[]))
    return list(dict.fromkeys(result))


def bind_preflight(model, project, path, data, composition):
    """Attach optional W evidence/review facts, without executing layout rules."""
    # Re-read at render time: a cached config does not authorize changed inputs.
    current = parse_json(read_file(project, 'shorty.figma.json'))
    if current.get('preflight') != path or _context(project, current, composition) != _context(project, data, composition):
        raise ValueError('Project configuration changed after preflight review')
    reviewed = load_preflight(project, path, current)
    result = deepcopy(model)
    proofs = {item['id']: item for item in result['evidence']}
    proof = {'id': 'mapping:' + path, 'kind': 'mapping', 'path': path,
             'sha256': reviewed['sha256'], 'version': '1'}
    for item in [*reviewed['spec']['evidence'], proof]:
        if item['id'] in proofs and proofs[item['id']] != item:
            raise ValueError('Preflight evidence collision: ' + item['id'])
        proofs[item['id']] = item
    result['evidence'] = list(proofs.values())
    result['mappings'] = list(dict.fromkeys([*result['mappings'], proof['id']]))
    # Used by render() only as manifest information; it never changes styles/markup.
    result['preflight'] = {'version': 1, 'mapping': proof, 'rulesApplied': False,
        'policy': reviewed['spec']['policy'], 'decisions': [
            {'id': item['id'], 'status': item['status'], 'scope': item['scope'],
             'basisSha256': reviewed['decisionBases'][item['id']]}
            for item in reviewed['spec']['decisions'] if item['scope']['composition'] == composition]}
    applied=applied_decisions(result.get('frontend',{}).get('containerProjection',{}))
    if applied:
        result['preflight']['rulesApplied']=True
        result['preflight']['appliedDecisions']=applied
    return result
