"""Project-approved container sizing after validation of unchanged source geometry."""
from copy import deepcopy
from math import isfinite


def bind_projection(spec, nodes, page, *, project=None, evidence=()):
    expected_version = 3 if 'layoutScopes' in spec else 2 if 'layoutResolution' in spec else 1
    if (spec.get('format') != 'shorty-container-projection' or type(spec.get('version')) is not int
            or spec['version'] != expected_version or spec.get('origin') != 'project'):
        raise ValueError('Unsupported or unattributed container projection')
    minimum = spec['minimumViewport']
    if (type(minimum) is not int or minimum < 320 or minimum > page['referenceViewport']
            or any(w < minimum for w in page['viewports'])):
        raise ValueError('Container projection requires an explicit supported viewport range')
    rules = spec['rules']
    if not isinstance(rules, list) or not rules:
        raise ValueError('Container projection needs explicit node rules')
    seen = set(); resolved = []
    for rule in rules:
        if set(rule) != {'node', 'mode'} or rule['mode'] not in ('viewport', 'content'):
            raise ValueError('Unsupported container projection rule')
        key = rule['node']
        if key in seen or key not in nodes:
            raise ValueError('Missing or duplicate container projection node')
        seen.add(key); node = nodes[key]
        width = node['geometry']['width']
        if (node['kind'] not in ('container','stack','section')
                or type(width) not in (int,float) or not isfinite(width) or width <= 0
                or width > page['referenceViewport']
                or rule['mode'] == 'viewport' and width != page['referenceViewport']):
            raise ValueError('Container projection would alter its reference geometry')
        node['containerProjection'] = {'mode':rule['mode'], 'sourceWidth':width}
        resolved.append({**rule, 'sourceWidth':width, 'origins':deepcopy(node['origins'])})
    def layout_node(key):
        if key not in nodes or nodes[key]['kind'] not in ('container','stack','section'):
            raise ValueError('Missing layout constraint target')
        return nodes[key]
    def fit(node):
        if node.get('style',{}).get('position') in ('absolute','fixed'):
            return  # Source artwork/positioned descendants retain their captured clipping.
        if node['kind'] in ('container','stack','section'):
            node['containerConstraint'] = True
        for child in node.get('children',[]): fit(child)
    for key in spec.get('flowScopes', []): fit(layout_node(key))
    parents={child['key']:node for node in nodes.values() for child in node.get('children',[])}
    for key in spec.get('shrinkItems', []):
        node=layout_node(key);parent=parents.get(key,{})
        if not (parent.get('layout',{}).get('axis')=='HORIZONTAL' or
                parent.get('style',{}).get('display')=='flex' and parent.get('style',{}).get('flex-direction')=='row'):
            raise ValueError('Shrink item needs an explicitly mapped horizontal flex parent')
        node['containerShrink'] = True
    for key in spec.get('aspectNodes', []):
        node=layout_node(key);size=node['geometry']
        if size['width']<=0 or size['height']<=0: raise ValueError('Invalid frame aspect ratio')
        node['containerAspect'] = [size['width'],size['height']]
    resolved_scopes = None
    if 'layoutScopes' in spec:
        if any(k in spec for k in ('sizingTree','sourceSizing','layoutResolution')):
            raise ValueError('Choose multiple layoutScopes or the existing single-scope interface')
        from .layout_resolution import bind_scopes
        resolved_scopes = bind_scopes(spec['layoutScopes'], nodes, project, evidence)
    resolved_tree = None
    if 'sizingTree' in spec:
        if 'sourceSizing' in spec: raise ValueError('Choose sizingTree or sourceSizing, not both')
        from .sizing_tree import bind_tree
        resolved_tree = bind_tree(spec['sizingTree'], nodes, project, evidence)
    resolved_sizing = None
    if 'sourceSizing' in spec:
        from .source_sizing import bind_source_sizing
        resolved_sizing = bind_source_sizing(spec['sourceSizing'], nodes, project, evidence)
    for node in nodes.values():
        if any(k in node for k in ('containerProjection','containerConstraint','containerShrink','containerAspect')):
            node.setdefault('attrs',{})['data-frontend-container'] = '1'
    result = {**deepcopy(spec), 'rules':resolved}
    if resolved_sizing is not None: result['sourceSizing'] = resolved_sizing
    if resolved_tree is not None: result['sizingTree'] = resolved_tree
    if resolved_scopes is not None: result['layoutScopes'] = resolved_scopes
    return result


def declaration_layers(node):
    """Ordered legacy inputs; also consumed by the opt-in common resolver."""
    layers = []
    def add(name, css):
        if css: layers.append((name, css))
    if node.get('containerConstraint'): add('flow-limit', {'max-width':'100%','min-width':'0'})
    if node.get('containerShrink'): add('project-shrink', {'flex-shrink':'1','min-width':'0'})
    if 'containerAspect' in node:
        width,height=node['containerAspect']
        add('project-aspect', {'height':'auto','aspect-ratio':f'{width:g} / {height:g}'})
    if 'containerProjection' in node:
        rule = node['containerProjection'];width = node['geometry']['width']
        if (rule['mode'] not in ('viewport','content') or rule['sourceWidth'] != width
                or type(width) not in (int,float) or not isfinite(width) or width <= 0):
            raise ValueError('Invalid resolved container projection')
        add('project-container', {'box-sizing':'border-box', 'width':'100%', 'min-width':'0',
                    'max-width':f'{width:g}px' if rule['mode']=='content' else 'none'})
    if 'sourceSizing' in node:
        from .source_sizing import declarations as source_declarations
        add('source-sizing', source_declarations(node['sourceSizing']))
    if 'sizingTree' in node:
        from .sizing_tree import declarations as tree_declarations
        add('figma-sizing-tree', tree_declarations(node['sizingTree']))
        if 'frameAspect' in node['sizingTree']:
            width,height=node['sizingTree']['frameAspect']
            add('approved-frame-aspect', {'height':'auto','aspect-ratio':f'{width:g} / {height:g}'})
    if node.get('responsiveColumns') or node.get('responsiveColumnItem'):
        from .layout_decisions import declarations as reflow_declarations
        add('approved-reflow', reflow_declarations(node))
    return layers


def declarations(node):
    css = {}
    for _, layer in declaration_layers(node): css.update(layer)
    return css
