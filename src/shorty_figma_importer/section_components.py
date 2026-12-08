"""Compile explicit content boundaries from resolved composition nodes.

This is an output contract, not a layout resolver or a Figma classifier. All box
rules come from the common Fluid resolution; all leaves reuse checked templates.
"""
from copy import deepcopy
import json
import re

SLUG = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*')
FIELD = re.compile(r'[a-z][a-zA-Z0-9]*')


def index(root):
    result = {}
    def visit(node):
        if node['key'] in result:
            raise ValueError('Duplicate section node')
        result[node['key']] = node
        for child in node.get('children', []):
            visit(child)
    visit(root)
    return result


def contracts(model):
    spec = model.get('sectionComponents')
    if spec is None:
        return {}
    if spec.get('format') != 'shorty-section-components' or spec.get('version') not in (1, 2) or set(spec) != {'format', 'version', 'components'}:
        raise ValueError('Unsupported section component contract')
    nodes = index(model['root'])
    result, names, owned = {}, set(), set()
    for entry in spec['components']:
        required = {'root', 'component', 'instance', 'description', 'roles', 'fields', 'repeat', 'styleDependencies'}
        if (not required <= set(entry) or set(entry) - required - {'rootAttributes','leafModes'}
                or spec['version'] == 1 and set(entry) != required):
            raise ValueError('Invalid section component fields')
        if spec['version']==1 and set(entry['repeat']) != {'field','parent','items','fields','ordinal','ordinalField'}:
            raise ValueError('New repeat options require section contract version 2')
        key, name = entry['root'], entry['component']
        if key not in nodes or key in result or name in names or not SLUG.fullmatch(name) or not SLUG.fullmatch(entry['instance']):
            raise ValueError('Invalid section component identity')
        subtree = set(index(nodes[key]))
        if owned & subtree or nodes[key].get('tag') != 'section':
            raise ValueError('Overlapping or non-section boundary')
        if any((n.get('attrs', {}).get('id') and not (n['key']==key and 'id' in entry.get('rootAttributes',{})))
               or n.get('attrs', {}).get('data-frontend-interaction') for n in index(nodes[key]).values()):
            raise ValueError('Section boundary cannot hide reviewed interactions or anchor IDs')
        owned.update(subtree); names.add(name); result[key] = entry
    return result


def compile_section(model, root, contract, files):
    nodes = index(root)
    component = contract['component']; prefix = 'component-' + component
    repeat = contract['repeat']
    required = {'field','parent','items','fields'}
    if (not required <= set(repeat) or set(repeat) - required - {'ordinal','ordinalField','layout','variants'}
            or ('ordinal' in repeat) != ('ordinalField' in repeat) or not FIELD.fullmatch(repeat['field'])):
        raise ValueError('Invalid repeat contract')
    parent = nodes[repeat['parent']]; items = repeat['items']
    if not items or len(set(items)) != len(items) or any(k not in nodes for k in items):
        raise ValueError('Missing or ambiguous repeated section items')
    children = [n['key'] for n in parent['children']]
    start = children.index(items[0])
    if children[start:start + len(items)] != items:
        raise ValueError('Repeated section items must be contiguous in source order')
    def at(node, path):
        for offset in path:
            if type(offset) is not int or offset < 0:
                raise ValueError('Invalid repeat role path')
            try: node = node['children'][offset]
            except (IndexError, KeyError): raise ValueError('Missing repeat role')
        if node['kind'] != 'component':
            raise ValueError('Repeat data role must address a component leaf')
        return node
    layout = repeat.get('layout', 'list')
    existing_layout = layout in ('existing', 'horizontal')
    if layout not in ('list', 'existing', 'horizontal'):
        raise ValueError('Unsupported repeated layout')
    variant_spec = repeat.get('variants')
    variant_properties = set()
    if variant_spec is not None:
        if (set(variant_spec) != {'field','properties','cases'} or not FIELD.fullmatch(variant_spec['field'])
                or not variant_spec['properties'] or len(set(variant_spec['properties'])) != len(variant_spec['properties'])
                or any(not re.fullmatch(r'--[a-z][a-z0-9-]*',p) for p in variant_spec['properties'])
                or not variant_spec['cases'] or any(not SLUG.fullmatch(k) for k in variant_spec['cases'])
                or any(set(v)-set(variant_spec['properties']) for v in variant_spec['cases'].values())):
            raise ValueError('Invalid explicit repeat variants')
        variant_properties = set(variant_spec['properties'])
    def signature(n):
        # Geometry and content are intentionally excluded. Effective layout and
        # visual styles must agree; no averaging or last-item guessing.
        return (n['kind'], n.get('component'), n.get('tag', 'div'),
                {p:v for p,v in n.get('resolvedLayout', {}).get('effective', {}).items() if n['key'] not in items or p not in variant_properties},
                tuple(signature(c) for c in n.get('children', [])))
    prototype = nodes[items[0]]
    parent_css = parent.get('resolvedLayout', {}).get('effective', {})
    if layout == 'horizontal':
        # Preserve the resolved row instead of introducing a list wrapper. Item
        # widths come from intrinsic content, not per-node reference geometry.
        intrinsic = {'width':'fit-content', 'max-width':'100%', 'min-width':'0',
                     'height':'auto', 'flex':'0 1 auto'}
        if (parent_css.get('display') != 'flex' or parent_css.get('flex-direction') != 'row'
                or parent_css.get('flex-wrap') not in ('wrap', 'nowrap')
                or parent_css.get('height') != 'auto' or children != items
                or any(any(nodes[k].get('resolvedLayout', {}).get('effective', {}).get(p) != v
                           for p,v in intrinsic.items())
                       or nodes[k]['resolvedLayout']['effective'].get('position') in ('absolute', 'fixed')
                       for k in items)):
            raise ValueError('Horizontal repeat needs an intrinsic Flex row with intrinsic-width items')
    elif layout == 'existing':
        if (parent_css.get('display') != 'grid' or children != items or parent_css.get('height') != 'auto'
                or any(nodes[k].get('resolvedLayout',{}).get('effective',{}).get('height') != 'auto' for k in items)):
            raise ValueError('Existing repeat layout needs an intrinsic Grid containing exactly its items')
    elif (parent_css.get('display') != 'flex' or parent_css.get('flex-direction') != 'column'
            or parent_css.get('height') != 'auto'
            or parent_css.get('justify-content', 'start') not in ('start','flex-start')
            or any(nodes[k].get('resolvedLayout', {}).get('effective', {}).get('width') != '100%'
                   or nodes[k].get('resolvedLayout', {}).get('effective', {}).get('height') != 'auto' for k in items)):
        raise ValueError('Repeat grouping requires an intrinsic column with available-width items')
    if any(signature(nodes[k]) != signature(prototype) for k in items[1:]):
        raise ValueError('Repeated section structures or resolved styles differ')
    leafs = {k:n for k,n in nodes.items() if n['kind'] == 'component'}
    bindings, data, properties, consumed, dependencies = {}, {}, {}, set(), set()
    used_styles, included = {}, {}
    leaf_modes = contract.get('leafModes', {})
    if any(mode not in ('include', 'component') for mode in leaf_modes.values()):
        raise ValueError('Unsupported leaf reuse mode')
    def bind(leaf, expression):
        key = leaf['key']
        if key in bindings:
            raise ValueError('Duplicate section data binding')
        name = leaf['component']; base = f'components/{name}/{name}'
        template = files[base + '.tpl'].decode()
        if leaf_modes.get(name) != 'component' and re.search(r'\b(?:component\s*\(|extends\b|include\b|import\b)', template):
            raise ValueError('Only self-contained checked leaf templates may be embedded')
        if 'data-layout-key' in template or 'data-figma-node' in template:
            raise ValueError('Leaf template depends on source node identity')
        schema = json.loads(files[base + '.json'])['dataSchema']
        css = files[base + '.scss'].decode()
        if name in leaf_modes:
            included[name] = {'template':base+'.tpl','schema':base+'.json','scss':base+'.scss','css':css}
        else:
            used_styles[name] = css
        bindings[key] = (expression, template, name)
        consumed.add(leaf['instance'])
        dependencies.update(model['instances'][leaf['instance']]['assets'])
        return deepcopy(model['instances'][leaf['instance']]['data']), deepcopy(schema)
    for field, key in contract['fields'].items():
        if not FIELD.fullmatch(field) or key not in leafs:
            raise ValueError('Invalid section data field')
        data[field], properties[field] = bind(leafs[key], 'data.' + field)
    if repeat['field'] in contract['fields']:
        raise ValueError('Repeat field collides with scalar fields')
    rows, row_schema = [], None
    for number, key in enumerate(items, 1):
        row, props = {}, {}
        for field, path in repeat['fields'].items():
            if not FIELD.fullmatch(field): raise ValueError('Invalid repeated data field')
            row[field], props[field] = bind(at(nodes[key], path), 'item.' + field)
        if 'ordinal' in repeat:
            ordinal = at(nodes[key], repeat['ordinal'])
            original, _ = bind(ordinal, "{'" + repeat['ordinalField'] + "': (loop.index ~ ''), 'headingTag': 'p'}")
            if (repeat['ordinalField'] != 'text' or original != {'text': str(number), 'headingTag': 'p'}):
                raise ValueError('Ordinal projection needs explicit consecutive source numbers')
        if variant_spec is not None:
            field=variant_spec['field']
            if field in row: raise ValueError('Variant field collides with content')
            effective=nodes[key]['resolvedLayout']['effective']
            actual={p:effective[p] for p in variant_properties if p in effective}
            matches=[name for name,css in variant_spec['cases'].items() if css==actual]
            if len(matches)!=1: raise ValueError('Missing or ambiguous explicit repeat variant')
            row[field]=matches[0];props[field]={'enum':list(variant_spec['cases'])}
        if row_schema is not None and row_schema != props:
            raise ValueError('Repeated data schemas differ')
        rows.append(row); row_schema = props
    if set(included) != set(leaf_modes):
        raise ValueError('Missing or unused included leaf component')
    root_attributes = contract.get('rootAttributes', {})
    if (set(root_attributes)-{'id'} or any(not FIELD.fullmatch(f) or f in properties or f==repeat['field'] for f in root_attributes.values())):
        raise ValueError('Invalid root attribute binding')
    for attribute,field in root_attributes.items():
        if attribute in root.get('attrs',{}):data[field]=root['attrs'][attribute]
        properties[field]={'type':'string','pattern':'^[A-Za-z][A-Za-z0-9_-]*$'}
    if set(bindings) != set(leafs):
        raise ValueError('Unbound section content would be lost')
    data[repeat['field']] = rows
    properties[repeat['field']] = {'type':'array', 'minItems':1, 'items':{
        'type':'object', 'properties':row_schema, 'required':list(row_schema), 'additionalProperties':False}}
    # Collapse corresponding wrapper selectors to the prototype's local classes.
    canonical = {k:k for k in nodes}
    def correspond(a, b):
        canonical[b['key']] = a['key']
        for x,y in zip(a.get('children', []), b.get('children', [])): correspond(x,y)
    for key in items[1:]: correspond(prototype, nodes[key])
    roles = contract['roles']
    if set(roles) != {k for k,n in nodes.items() if n['kind'] != 'component'} or any(not SLUG.fullmatch(v) for v in roles.values()):
        raise ValueError('Every section wrapper needs an explicit portable role')
    unique = {}
    for key, role in roles.items():
        c = canonical[key]
        if c in unique and unique[c] != role:
            raise ValueError('Repeated role names disagree')
        unique[c] = role
    if len(set(unique.values())) != len(unique): raise ValueError('Ambiguous section CSS roles')
    def class_for(node):
        return prefix if node['key'] == root['key'] else prefix + '__' + unique[canonical[node['key']]]
    def emit(n, depth=0):
        indent = '    ' * depth
        if n['kind'] == 'component':
            expression, template, name = bindings[n['key']]
            if leaf_modes.get(name) == 'component':
                role = expression.rsplit('.', 1)[-1] if re.fullmatch(r'(?:data|item)\.[a-z][a-zA-Z0-9]*', expression) else name
                local_key = "(loop.index0 ~ ':" + role + "')" if expression.startswith('item.') or 'loop.index' in expression else "'" + role + "'"
                return [indent + "{{ component('" + name + "', " + expression + ", " + local_key + ") }}"]
            if name in included:
                return [indent + "{% include '" + included[name]['template'] + "' with {data: " + expression + "} only %}"]
            return [indent + '{% with {data: ' + expression + '} only %}',
                    *[indent + line for line in template.split('\n')], indent + '{% endwith %}']
        tag = 'li' if n['key'] in items and not existing_layout else n.get('tag','div')
        attrs = ' class="' + class_for(n) + '"'
        if n['key'] == root['key']:
            attrs += ' data-component="' + component + '"'
            for attribute,field in root_attributes.items():
                attrs += "{% if data."+field+" is defined %} "+attribute+"=\"{{ data."+field+" }}\"{% endif %}"
        if n['key'] in items and variant_spec is not None:
            attrs += ' data-appearance="{{ item.'+variant_spec['field']+' }}"'
        if n.get('attrs',{}).get('aria-hidden') == 'true': attrs += ' aria-hidden="true"'
        result = [indent + '<' + tag + attrs + '>']
        children = n.get('children', [])
        for child in children:
            if child['key'] == items[0]:
                if existing_layout:
                    result += [indent + '    {% for item in data.' + repeat['field'] + ' %}']
                    result += emit(child, depth + 2)
                    result += [indent + '    {% endfor %}']
                    continue
                result += [indent + '    <ol class="' + prefix + '__list">',
                           indent + '        {% for item in data.' + repeat['field'] + ' %}']
                result += emit(child, depth + 3)
                result += [indent + '        {% endfor %}', indent + '    </ol>']
            elif child['key'] not in items: result += emit(child, depth + 1)
        return [*result, indent + '</' + tag + '>']
    template = ('\n'.join(emit(root)) + '\n').encode()
    rules = []
    for key, role in unique.items():
        n = nodes[key]; css = deepcopy(n['resolvedLayout']['effective'])
        if n['key'] in items and existing_layout:
            css={p:v for p,v in css.items() if p not in variant_properties}
        if n['key'] in items and not existing_layout: css.update({'list-style':'none','margin':'0','padding':'0'})
        rules.append(('.' + class_for(n), css))
    list_css = {'display':'flex', 'flex-direction':'column', 'width':'100%', 'min-width':'0',
                'height':'auto', 'gap':parent['resolvedLayout']['effective'].get('gap','0'),
                'list-style':'none', 'margin':'0', 'padding':'0', 'box-sizing':'border-box'}
    if not existing_layout:rules.append(('.' + prefix + '__list',list_css))
    if variant_spec is not None:
        for name,css in variant_spec['cases'].items():
            if any(not isinstance(v,str) or any(c in v for c in ';{}\n\r') for v in css.values()):
                raise ValueError('Unsafe repeat variant declaration')
            if css:rules.append(('.'+class_for(prototype)+'[data-appearance="'+name+'"]',css))
    body = '\n'.join(selector + ' {\n' + ''.join('    ' + k + ': ' + v + ';\n' for k,v in css.items()) + '}\n' for selector,css in rules)
    # Reuse the existing managed leaf SCSS, scoped to this component. Root defaults
    # make its design profile portable; page :root and Figma selectors are not used.
    child_css = '\n'.join('.' + prefix + ' {\n' + css + '\n}\n' for css in used_styles.values())
    tokens = set(re.findall(r'var\((--[a-z0-9-]+)',body + child_css + ''.join(v['css'] for v in included.values())))
    values = model['values']; defaults = {}
    while True:
        extra = {k:values[k] for k in tokens if k in values and k not in defaults}
        if not extra: break
        defaults.update(extra)
        tokens.update(re.findall(r'var\((--[a-z0-9-]+)', ' '.join(extra.values())))
    defaults_css = '.' + prefix + ' {\n' + ''.join('    ' + k + ': ' + v + ';\n' for k,v in sorted(defaults.items())) + '}\n'
    imports=''.join("@use '../"+name+"/"+name+"';\n" for name in included if leaf_modes[name] == 'include')
    stylesheet = (imports + defaults_css + body + child_css).encode()
    if b'data-layout-key' in stylesheet or b'data-figma-node' in template:
        raise ValueError('Nonportable section output')
    schema = {'$schema':'https://json-schema.org/draft/2020-12/schema', 'type':'object',
              'properties':properties, 'required':[p for p in properties if p not in root_attributes.values()], 'additionalProperties':False}
    metadata = {'metadataVersion':1, 'name':component.replace('-',' ').title(),
                'description':contract['description'], 'category':'content', 'dataSchema':schema}
    style_dependencies = contract['styleDependencies']
    available = {r['path'] for r in model['resources']}
    if (not isinstance(style_dependencies,list) or not style_dependencies
            or len(set(style_dependencies)) != len(style_dependencies)
            or any(p not in available for p in style_dependencies)):
        raise ValueError('Missing or ambiguous shared style dependency')
    return {'template':template, 'stylesheet':stylesheet, 'metadata':metadata, 'data':data,
            'consumed':consumed, 'assets':sorted(dependencies),
            'styleDependencies':style_dependencies+[v['scss'] for name,v in included.items() if leaf_modes[name] == 'include'],
            'templateDependencies':sorted({v['template'] for v in included.values()} | {p for name,v in included.items() if leaf_modes[name] == 'component' for p in files if p in (v['scss'], f'components/{name}/{name}.js') or p.startswith(f'components/{name}/assets/')}),
            'metadataDependencies':[v['schema'] for v in included.values()]}
