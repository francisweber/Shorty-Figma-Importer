"""Explicit navigation master/slots -> existing library data, assets and values.

No Agency IDs, coordinates, page rendering, event inference or breakpoint logic.
"""
from hashlib import sha256
from ..component_behavior import plan_behavior
from ..output_contract import read_file, parse_json
from ..frontend_contract import confirmed_target
from .captured_content import svg_content, text_content, paint_color, apply_style_bindings
from .hierarchy import atomic_component, captured_subtree


def read_navigation(project, source, snapshot_path, mapping, svg_bindings):
    if mapping.get('format')!='shorty-navigation-mapping' or mapping.get('version')!=1:
        raise ValueError('Unsupported navigation mapping')
    if mapping.get('wrapPolicy')!='project-fluid-cluster; source order; no breakpoint or hidden content':
        raise ValueError('Navigation requires an explicit supported flow policy')
    roots=[id for id,n in source.nodes.items() if n.get('main') and all(n['main'].get(k)==v for k,v in mapping['master'].items())]
    if len(roots)!=1:raise ValueError('Missing or ambiguous navigation master instance')
    root,=roots; proof=atomic_component(source,root,mapping['master'])
    for id in proof['nodes']:
        reactions=source.metadata(id,'reactions')
        if reactions.get('value'):
            raise ValueError('Captured navigation reactions require an explicit supported interaction contract')
    def children(id):return source.metadata(id,'children')['value']
    def slot(path):
        id=root
        for index in path:
            if type(index) is not int or index<0:raise ValueError('Invalid navigation slot path')
            try:id=children(id)[index]
            except (IndexError,TypeError):raise ValueError('Missing navigation slot')
        return id
    slots={k:slot(v) for k,v in mapping['slots'].items()}
    if set(slots)!={'container','brand','menu','items','actions'}:raise ValueError('Incomplete navigation slots')
    if children(root)!=[slots['container']] or children(slots['container'])!=[slots['brand'],slots['menu']] or children(slots['menu'])!=[slots['items'],slots['actions']]:
        raise ValueError('Navigation structure differs from explicit master/slot contract')
    values={};assets={};interactions=[];checks=[]
    def raw(id):
        return source.nodes[id]['raw'] if 'raw'in source.nodes[id] else raw_nodes[id]
    raw_nodes={n['id']:n for n in parse_json(read_file(project,snapshot_path))['nodes']}
    def number(id,key):
        f=source.metadata(id,key)
        if f['availability']!='captured' or type(f['value']) not in (int,float) or f['value']<0:raise ValueError('Missing/nonpositive navigation metric '+key)
        return f['value']
    def px(n):return f'{n:g}px'
    def padding(id):return ' '.join(px(number(id,'padding'+s)) for s in ('Top','Right','Bottom','Left'))
    def asset(id):
        if id not in svg_bindings:raise ValueError('Missing original navigation SVG binding')
        b=svg_bindings[id]['svg'];_,target,size=svg_content(project,b)
        assets[target]={'source':b['file'],'nodeId':id}
        return target,size
    logo,dimensions=asset(slots['brand'])
    data={'label':mapping['label'],'brand':{'src':logo,'alt':mapping['brandAlt'],'width':dimensions[0],'height':dimensions[1]},'items':[],'actions':[],'iconSize':1}
    unknown_targets=set(mapping.get('targets',{}));reference_style=None;icon_size=None;icon_frame=None;item_padding=None;item_gap=None
    for role in ('items','actions'):
        for id in children(slots[role]):
            covered=captured_subtree(source,id)
            texts=[n for n in covered if source.nodes[n]['type']=='TEXT']
            if len(texts)!=1:raise ValueError('Navigation item needs exactly one explicit text slot')
            text_id,=texts;text_node,label=text_content(project,{'snapshot':snapshot_path,'nodeId':text_id,'mode':'captured'})
            interaction_id='navigation-'+sha256(text_id.encode()).hexdigest()[:20]
            item={'role':'link','label':label,'status':'unknown','interactionId':interaction_id}
            # Existing evidenced-link contract; no URL can be inferred from a label.
            if text_id in mapping.get('targets',{}):
                target=mapping['targets'][text_id];confirmed_target(project,{'kind':'link',**target})
                item.update(status='confirmed',url=target['target']);unknown_targets.remove(text_id)
            interactions.append({'id':interaction_id,'nodeId':text_id,'label':label,'kind':'link','status':item['status'],'target':item.get('url'),
                                 'reason':'No captured hyperlink/prototype destination' if item['status']=='unknown' else 'Explicit hash-checked project target'})
            parent=text_node['parent'];parents=[]
            while parent!=id and parent in source.nodes:parents.append(parent);parent=source.nodes[parent]['parent']
            if role=='items':
                if not parents:raise ValueError('Missing Auto Layout label context')
                context=parents[-1]
                if source.metadata(context,'layoutMode').get('value')!='HORIZONTAL':raise ValueError('Unsupported navigation item flow')
                pad=padding(context);gap=number(context,'itemSpacing')
                if item_padding is not None and (pad,gap)!=(item_padding,item_gap):raise ValueError('Different navigation item layout needs a variant contract')
                item_padding,item_gap=pad,gap
                constraints=source.metadata(text_id,'constraints')
                if source.metadata(text_node['parent'],'layoutMode').get('value') not in ('HORIZONTAL','VERTICAL') or source.metadata(text_id,'layoutPositioning').get('value')!='AUTO':raise ValueError('Navigation text requires explicit flow context')
                checks.append({'nodeId':text_id,'parent':text_node['parent'],'captured':constraints['value'],'rule':'auto-layout-flow-takes-precedence'})
                icons=[n for n in covered if n in svg_bindings]
                if len(icons)>1:raise ValueError('Ambiguous navigation icon slot')
                if icons:
                    icon,=icons;target,size=asset(icon)
                    frame=source.nodes[icon]['parent'];size_frame=(number(frame,'width'),number(frame,'height'))
                    if size[0]!=size[1] or size_frame[0]!=size_frame[1] or (icon_size is not None and (size[0],size_frame[0])!=(icon_size,icon_frame)):raise ValueError('Unsupported navigation icon sizing variation')
                    icon_size,icon_frame=size[0],size_frame[0];item['icon']=target
            # All text styles must be captured and uniform within each supported role.
            run=text_node['runs'][0]
            if run['fontName']['family']!='Inter':raise ValueError('Navigation font is not in the supported library')
            box={'style':{},'origins':[]}
            for name,path,convert in [('size',['fontSize'],'px'),('weight',['fontWeight'],'number'),('line',['lineHeight'],'line-height'),('tracking',['letterSpacing'],'tracking')]:
                if path==['fontWeight'] and 'fontWeight'not in run:path=['fontName','variationSettings','wght']
                apply_style_bindings({'text':box},project,[{'target':'text','property':'--navigation-'+name,'snapshot':snapshot_path,'nodeId':text_id,'path':['segments',0,*path],'convert':convert}])
            style={**box['style'],'--navigation-color':paint_color(run['fills'][0],source,text_id)}
            if role=='items':
                if reference_style is not None and style!=reference_style:raise ValueError('Different link typography requires an explicit variant contract')
                reference_style=style;values.update(style)
            else:
                if reference_style is None or any(style[k]!=reference_style[k] for k in style if k!='--navigation-color'):raise ValueError('Action typography differs from the supported shared contract')
                fills=[v for v in raw(id).get('fills',[]) if v.get('visible',True)]
                # Outer action wrappers may forward appearance to one component child.
                paint_owner=id
                while not fills and len(children(paint_owner))==1:
                    paint_owner=children(paint_owner)[0];fills=[v for v in raw(paint_owner).get('fills',[]) if v.get('visible',True)]
                if len(fills)!=1:raise ValueError('Missing/unmapped action appearance')
                appearance={'--navigation-action-background':paint_color(fills[0],source,paint_owner),'--navigation-action-color':style['--navigation-color'],
                            '--navigation-action-radius':px(number(paint_owner,'cornerRadius')),'--navigation-action-padding':padding(paint_owner)}
                if any(k in values and values[k]!=v for k,v in appearance.items()):raise ValueError('Different action appearance requires a variant contract')
                values.update(appearance)
            data[role].append(item)
    if unknown_targets:raise ValueError('Out-of-scope navigation target binding')
    if not data['items'] or len(data['actions'])!=1:raise ValueError('This navigation contract requires links and one action')
    data['iconSize']=icon_size or 1
    root_raw=raw(root);strokes=[v for v in root_raw.get('strokes',[]) if v.get('visible',True)]
    if len(strokes)!=1 or root_raw.get('strokeAlign')!='INSIDE':raise ValueError('Unsupported navigation boundary appearance')
    values.update({'--navigation-padding':padding(slots['container']),'--navigation-container-gap':px(number(slots['container'],'itemSpacing')),
                   '--navigation-menu-gap':px(number(slots['menu'],'itemSpacing')),'--navigation-list-gap':px(number(slots['items'],'itemSpacing')),
                   '--navigation-item-padding':item_padding,'--navigation-item-gap':px(item_gap),'--navigation-icon-frame':px(icon_frame or 0),
                   '--navigation-radius':px(number(root,'cornerRadius')),'--navigation-stroke':px(number(root,'strokeWeight')),
                   '--navigation-border':paint_color(strokes[0],source,root)})
    behavior=plan_behavior(mapping['component'],'navigation',mapping['behaviorReason'])
    return {'nodeId':root,'component':mapping['component'],'data':data,'values':values,'assets':assets,'atomic':proof,
            'behavior':behavior,'interactions':interactions,'constraintChecks':checks,'wrapPolicy':mapping['wrapPolicy']}
