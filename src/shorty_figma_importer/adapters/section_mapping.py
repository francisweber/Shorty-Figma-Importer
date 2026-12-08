"""Explicit project section bindings; content extraction and model assembly stay separate.

No Twig/SCSS emitter or file writes. Layout comes from a versioned model fragment;
image bytes and placements are checked by the existing ImageFillResolver.
"""
from copy import deepcopy
from pathlib import Path

from .data_providers import (AssetReference, CompositionData, FieldValue,
                             InstanceContent, TextFact, _Capture)
from ..asset_resolver import ImageFillResolver
from ..output_contract import digest, json_bytes, parse_json, read_file


def sections(project, name, mapping_root):
    bindings = parse_json(read_file(project, (mapping_root / 'provider-bindings.json').as_posix()))
    paths = bindings.get('sections', {}).get(name, [])
    if not isinstance(paths, list) or len(set(paths)) != len(paths):
        raise ValueError('Section mappings must be a unique path list')
    result = []
    for path in paths:
        raw = read_file(project, path)
        spec = parse_json(raw)
        if spec['format'] != 'shorty-section-mapping' or spec['version'] != 1:
            raise ValueError('Unsupported section mapping version')
        result.append((path, digest(raw), spec))
    return result


def image(project, binding):
    # Validate paths through the W reader before the resolver opens its contract.
    read_file(project, binding['contract'])
    contract_path = Path(binding['contract'])
    resolver = ImageFillResolver(project / contract_path.parent, project, project / contract_path)
    data, placement = resolver.resolve(binding['nodeId'])
    return data, placement, resolver


def extract_section_data(project, name, mapping_root):
    """Return content/reference facts only, using explicit field-role bindings."""
    instances, texts, assets = [], [], []
    for _, _, spec in sections(project, name, mapping_root):
        capture = _Capture(project, spec['snapshot'])
        for instance, entry in spec['instances'].items():
            fields = []
            for field, binding in entry.get('texts', {}).items():
                if binding.get('mode') in ('captured', 'runs'):
                    from .captured_content import text_content
                    source = parse_json(read_file(project, binding['snapshot']))['source']
                    if any(source[key] != capture.raw['source'][key] for key in ('fileKey', 'pageId')):
                        raise ValueError('Text and section capture refer to different Figma sources')
                    node, value = text_content(project, binding)
                    texts.append(TextFact(
                        binding['snapshot'], node['id'], node['characters'], tuple(deepcopy(node['runs']))))
                    fields.append(FieldValue((field,), value))
                    continue
                text = capture.text(binding['nodeId'])
                peer = capture.text(binding['peerNodeId'])
                # The compact page capture preserves style/font refs, not paint or tracking.
                # Only reuse a component style when its captured peer has identical refs.
                node, peer_node = capture.nodes[text.node_id], capture.nodes[peer.node_id]
                if not text.runs or any(not isinstance(run, list) or len(run) != 7
                                        or not isinstance(run[2], str) or not run[2]
                                        for run in (*text.runs, *peer.runs)):
                    raise ValueError('Section text has no complete compact style references')
                if ([run[2:] for run in text.runs] != [run[2:] for run in peer.runs]
                        or node.get('vars') != peer_node.get('vars')):
                    raise ValueError('Section text style differs from its explicitly mapped peer')
                texts.append(text)
                fields.append(FieldValue((field,), text.characters))
            if 'image' in entry:
                binding = entry['image']
                data, _, resolver = image(project, binding)
                if any(resolver.contract['capture']['figma'][key] != capture.raw['source'][key]
                       for key in ('fileKey', 'pageId')):
                    raise ValueError('Section and image capture refer to different Figma sources')
                fields.extend(FieldValue((key,), value) for key, value in data.items())
                source = resolver.proof['sources'][resolver.proof['placements'][binding['nodeId']]['source']]
                contract_parent = Path(binding['contract']).parent
                assets.append(AssetReference((contract_parent / resolver.contract['capture']['path']).as_posix(),
                    binding['nodeId'], '', (contract_parent / source['file']).as_posix(), data['src'], source['sha256']))
            if 'svg' in entry:
                from .captured_content import svg_content
                binding = entry['svg']
                source = parse_json(read_file(project, binding['snapshot']))['source']
                if any(source[key] != capture.raw['source'][key] for key in ('fileKey', 'pageId')):
                    raise ValueError('SVG and section capture refer to different Figma sources')
                node, target, size = svg_content(project, binding)
                fields.append(FieldValue((binding['field'],), target))
                for key, value in zip(binding['dimensionFields'], size):
                    fields.append(FieldValue((key,), value))
                assets.append(AssetReference(binding['snapshot'], node['id'], binding['masterId'],
                                            binding['file'], target, binding['sha256']))
            instances.append(InstanceContent(entry['component'], instance, tuple(fields)))
    return CompositionData(tuple(instances), tuple(texts), (), tuple(assets))


def apply_sections(model, project, name, mapping_root):
    """Bind explicit model fragments, preserving existing instances/resources/values."""
    specs = sections(project, name, mapping_root)
    if not specs:
        return model
    model = deepcopy(model)
    for path, sha, spec in specs:
        capture = _Capture(project, spec['snapshot'])
        fragment = deepcopy(spec['tree'])
        mapped_nodes = {}
        def inspect(node):
            if node['key'] in mapped_nodes:
                raise ValueError('Duplicate section model node')
            mapped_nodes[node['key']] = node
            node_id = node.get('attrs', {}).get('data-figma-node')
            if node_id:
                fact = capture.nodes[node_id]
                if any(abs(node['geometry'][key] - fact[key]) > 1/64 for key in ('x','y','width','height')):
                    raise ValueError('Section geometry differs from its captured node')
                if 'layout' in node:
                    layout = node['layout']
                    if (layout['axis'] != fact['layoutMode'] or layout['gap'] != fact['itemSpacing']
                            or layout['padding'] != [fact['padding' + key] for key in ('Top','Right','Bottom','Left')]
                            or layout['align'] != fact['counterAxisAlignItems']
                            or fact['layoutWrap'] != 'NO_WRAP' or fact['primaryAxisAlignItems'] != 'MIN'):
                        raise ValueError('Section layout differs from its captured node')
            for child in node.get('children', []):inspect(child)
        inspect(fragment)
        # Explicit style-only additions to an existing active layout node. Keep
        # its children/instances intact and reject changed or ambiguous targets.
        clear_targets = []
        for target in spec.get('styleTargets', []):
            key = target['key']
            pending, matches = [model['root']], []
            while pending:
                item = pending.pop(0)
                if item['key'] == key:matches.append(item)
                pending.extend(item.get('children', []))
            if len(matches) != 1 or key in mapped_nodes:
                raise ValueError('Existing style target must resolve uniquely')
            item, = matches
            node_id = target['nodeId']
            if (item['kind'] not in ('container','stack','section')
                    or item.get('attrs',{}).get('data-figma-node') != node_id
                    or item.get('attrs',{}).get('data-import-role') == 'omitted'
                    or item['geometry'] != target['geometry']
                    or digest(json_bytes(item.get('style',{}))) != target['expectedStyleSha256']
                    or any(abs(item['geometry'][k]-capture.nodes[node_id][k]) > 1/64
                           for k in ('x','y','width','height'))):
                raise ValueError('Existing style target differs from its reviewed layout')
            if not any(b['target'] == key for b in spec.get('styleBindings', [])):
                raise ValueError('Existing style target has no captured binding')
            if 'clearsUnsupported' in target:
                if item.get('unsupported',[]) != target['clearsUnsupported']:
                    raise ValueError('Existing unsupported reasons changed')
                clear_targets.append(item)
            mapped_nodes[key] = item
        from .captured_content import apply_style_bindings
        apply_style_bindings(mapped_nodes, project, spec.get('styleBindings', []))
        for item in clear_targets:item['unsupported'] = []
        for instance, entry in spec['instances'].items():
            if instance in model['instances']:
                raise ValueError('Section would overwrite an existing instance')
            target = {key: deepcopy(entry[key]) for key in ('component','data','assets')}
            if 'image' in entry:
                binding = entry['image']
                data, placement, resolver = image(project, binding)
                wrapper = mapped_nodes[binding['wrapper']]
                expected_style = {'--figma-image-fit': placement['css']['objectFit'],
                                  '--figma-image-position': placement['css']['objectPosition'],
                                  '--figma-image-radius': f"{placement['cornerRadiusPx']:g}px"}
                if ([wrapper['geometry'][key] for key in ('width','height')] != placement['sizePx']
                        or [wrapper['geometry'][key] for key in ('x','y')] != placement['offsetPx']
                        or any(wrapper['style'].get(key) != value for key,value in expected_style.items())
                        or target['assets'] != [data['src']]):
                    raise ValueError('Section image placement differs from its verified asset mapping')
                resource, = [r for r in spec['resources'] if r['path'] == data['src']]
                source = resolver.proof['sources'][resolver.proof['placements'][binding['nodeId']]['source']]
                if resource['sha256'] != source['sha256'] or resource['source'] != str(Path(binding['contract']).parent / source['file']):
                    raise ValueError('Section image resource differs from resolver proof')
            if 'svg' in entry:
                from .captured_content import svg_content
                binding = entry['svg']
                _, output, _ = svg_content(project, binding)
                resource, = [item for item in spec['resources'] if item['path'] == output]
                if (target['assets'] != [output] or resource['source'] != binding['file']
                        or resource['sha256'] != binding['sha256']):
                    raise ValueError('SVG resource differs from its verified mapping')
            model['instances'][instance] = target
        matches = 0
        def replace(node):
            nonlocal matches
            if node['key'] == spec['replaceKey']:
                if (node['kind'] != 'container' or node.get('attrs', {}).get('data-import-role') != 'omitted'
                        or node['geometry'] != fragment['geometry']):
                    raise ValueError('Section target is no longer the expected omitted region')
                matches += 1
                return deepcopy(fragment)
            if 'children' in node:
                node['children'] = [replace(child) for child in node['children']]
            return node
        model['root'] = replace(model['root'])
        if matches != 1:
            raise ValueError('Section target must resolve exactly once')
        resources = {entry['path']: entry for entry in model['resources']}
        declared = set()
        for entry in spec['resources']:
            resource_path = entry['path']
            if resource_path in declared:
                raise ValueError('Duplicate section resource')
            declared.add(resource_path)
            if resource_path in resources:
                existing = resources[resource_path]
                if not entry.get('reuseExisting'):
                    raise ValueError('Section resource would overwrite an existing model resource')
                if any(entry.get(key, []) != existing.get(key, [])
                       for key in ('source', 'sha256', 'state', 'requires')):
                    raise ValueError('Explicit shared resource differs from existing model resource')
                continue  # Existing provenance stays intact; new instances retain their own origins.
            resource = deepcopy(entry)
            resource.pop('reuseExisting', None)
            resources[resource_path] = resource
            model['resources'].append(resource)
        evidence = {entry['id']:entry for entry in model['evidence']}
        own = {'id':'mapping:' + path, 'kind':'mapping', 'path':path, 'sha256':sha, 'version':'1'}
        for entry in [*spec['evidence'], own]:
            if entry['id'] in evidence and evidence[entry['id']] != entry:
                raise ValueError('Section evidence conflicts with an existing proof')
            evidence[entry['id']] = deepcopy(entry)
        model['evidence'] = list(evidence.values())
        model['mappings'].extend(entry['id'] for entry in [*spec['evidence'], own]
                                 if entry['kind'] == 'mapping' and entry['id'] not in model['mappings'])
        for key,value in spec.get('values', {}).items():
            if key in model['values']:
                raise ValueError('Section would overwrite an existing style value')
            model['values'][key] = value
        model['adapter'] += '+section-mapping-v1'
    return model
