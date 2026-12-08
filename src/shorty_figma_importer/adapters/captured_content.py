"""Read explicit text-run/asset bindings and project CSS projections from captured facts."""
import json
from pathlib import Path
import re
from math import isfinite

from ..normalize import load_snapshot
from ..output_contract import digest, read_file
from ..svg_assets import SvgAssets


def snapshot(project, path):
    raw = read_file(project, path)
    result = load_snapshot(project / path)
    if result.sha256 != digest(raw):
        raise ValueError('Captured source changed while reading')
    return result


def paint_color(value, source, node_id):
    if (value.get('type') != 'SOLID' or not value.get('visible', True)
            or value.get('opacity', 1) != 1 or value.get('blendMode', 'NORMAL') != 'NORMAL'):
        raise ValueError('Unsupported captured text/shape paint')
    def rgb(color):
        if color.get('a', 1) != 1 or any(not 0 <= color[k] <= 1 for k in 'rgb'):
            raise ValueError('Unsupported captured color')
        return '#' + ''.join(f'{round(color[k] * 255):02x}' for k in 'rgb')
    result = rgb(value['color'])
    alias = value.get('boundVariables', {}).get('color')
    if alias and result != rgb(source.resolve_variable(alias['id'], node_id)):
        raise ValueError('Paint differs from its captured variable mode')
    return result


def text_content(project, binding):
    source = snapshot(project, binding['snapshot'])
    node = source.nodes[binding['nodeId']]
    runs = node['runs']
    if node['type'] != 'TEXT' or not runs:
        raise ValueError('Missing captured formatted text')
    offset = 0
    for run in runs:
        if run['start'] != offset or run['end'] - run['start'] != len(run['characters'].encode('utf-16-le')) // 2:
            raise ValueError('Non-contiguous captured text ranges')
        offset = run['end']
        if (run.get('textCase', 'ORIGINAL') != 'ORIGINAL' or run.get('textDecoration', 'NONE') != 'NONE'
                or run.get('hyperlink') or len(run['fills']) != 1):
            raise ValueError('Unsupported captured text semantics or paint')
        paint_color(run['fills'][0], source, node['id'])
    if binding['mode'] == 'captured':
        if len(runs) != 1:
            raise ValueError('Mixed text requires an explicit runs contract')
        value = node['characters']
    elif binding['mode'] == 'runs':
        roles = binding['paintRoles']
        if not roles or any(not re.fullmatch(r'[a-z][a-z0-9-]*', role) for role in roles.values()):
            raise ValueError('Invalid explicit text paint role')
        value = []
        typography = ('fontName', 'fontSize', 'fontWeight', 'textStyleId', 'letterSpacing', 'lineHeight')
        for run in runs:
            if any(run.get(key) != runs[0].get(key) for key in typography):
                raise ValueError('Mixed typography requires another explicit component contract')
            alias = run['fills'][0].get('boundVariables', {}).get('color', {}).get('id')
            if alias not in roles:
                raise ValueError('Unmapped captured text paint role')
            value.append({'text':run['characters'], 'tone':roles[alias]})
    else:
        raise ValueError('Unsupported captured text binding mode')
    return node, value


def svg_content(project, binding):
    source = snapshot(project, binding['snapshot'])
    node = source.nodes[binding['nodeId']]
    kind = binding.get('nodeType', 'INSTANCE')
    if kind == 'INSTANCE':
        if node['type'] != 'INSTANCE' or node['main']['id'] != binding['masterId']:
            raise ValueError('SVG binding differs from captured component master')
    elif kind == 'FRAME':
        export = source.details.get('exports', {}).get(node['id'])
        if (node['type'] != 'FRAME' or binding.get('masterId') != '' or not export
                or export['file'] != binding['file'] or export['sha256'] != binding['sha256']):
            raise ValueError('SVG Frame binding differs from its exact captured export')
        owner = binding.get('owner')
        if owner:
            ancestor = node
            visited = set()
            while ancestor['id'] != owner['nodeId'] and ancestor['id'] not in visited:
                visited.add(ancestor['id'])
                ancestor = source.nodes.get(ancestor['parent'], {})
                if not ancestor:break
            if (ancestor.get('id') != owner['nodeId'] or ancestor.get('type') != 'INSTANCE'
                    or not ancestor.get('main') or ancestor['main']['id'] != owner['masterId']):
                raise ValueError('SVG Frame owner differs from its captured component reference')
    else:
        raise ValueError('Unsupported captured SVG node type')
    size = [node['properties'][key]['value'] for key in ('width', 'height')]
    dimensions = binding.get('dimensions', 'node')
    if dimensions == 'export':
        # Figma SVG exports may have an integer canvas around fractional display
        # bounds. Never alter the original asset or confuse the two geometries.
        if kind != 'FRAME' or export.get('displaySizePx') != size:
            raise ValueError('SVG export display bounds differ from captured node')
        size = export['sizePx']
    elif dimensions != 'node':
        raise ValueError('Unsupported SVG dimension source')
    payload = read_file(project, binding['file'])
    if digest(payload) != binding['sha256']:
        raise ValueError('SVG binding checksum differs from captured export')
    path = Path(binding['file'])
    target, _ = SvgAssets(project / path.parent, project).map(
        {'filename':path.name, 'format':'svg', 'sha256':binding['sha256']}, size)
    return node, target, size


def apply_style_bindings(model_nodes, project, bindings):
    """Declarative property projection only; no layout classification or CSS emitter."""
    cache = {}
    assigned = set()
    for binding in bindings:
        path = binding['snapshot']
        if path not in cache:
            cache[path] = (snapshot(project, path), json.loads(read_file(project, path)))
        source, raw = cache[path]
        node_id = binding['nodeId']
        node = next(n for n in raw['nodes'] if n['id'] == node_id)
        value = node
        for step in binding['path']:
            value = value[step]
        conversion = binding['convert']
        if conversion in ('px', 'number'):
            if type(value) not in (int, float) or not isfinite(value):
                raise ValueError('Expected a finite captured CSS value')
            css = f'{value:g}' + ('px' if conversion == 'px' else '')
        elif conversion == 'paint':
            css = paint_color(value, source, node_id)
        elif conversion == 'affine':
            from .css_projection import affine_css
            css = affine_css(value)
        elif conversion == 'linear-gradient':
            from .css_projection import linear_gradient_css
            css = linear_gradient_css(value, source, node_id)
        elif conversion in ('line-height','tracking'):
            if conversion == 'line-height' and value['unit'] == 'PIXELS':
                css = f"{value['value']:g}px"
            elif conversion == 'line-height' and value['unit'] == 'AUTO':
                css = 'normal'
            elif conversion == 'tracking' and value['unit'] == 'PERCENT':
                css = f"{value['value'] / 100:g}em"
            else:
                raise ValueError('Unsupported captured typography unit')
        elif conversion == 'family':
            if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9 -]*', value):
                raise ValueError('Unsafe captured font family')
            css = value if ' ' not in value else '"' + value + '"'
        else:
            raise ValueError('Unsupported style conversion')
        target, prop = binding['target'], binding['property']
        if (target, prop) in assigned:
            raise ValueError('Duplicate mapped style binding')
        assigned.add((target, prop))
        if target not in model_nodes:
            raise ValueError('Unknown mapped style target')
        target_node = model_nodes[target]
        origins = target_node['origins']
        proof = {'snapshot':'snapshot:' + path, 'nodes':[node_id]}
        if proof not in origins:origins.append(proof)
        style = target_node.setdefault('style', {})
        if prop in style and style[prop] != css:
            raise ValueError('Captured style would overwrite a different explicit model value')
        style[prop] = css
