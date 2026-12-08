"""Bounded raw-snapshot interpretation into the existing Composition/Fluid tree.

No section names, source node IDs, output emitter, or geometric CSS projection.
Leaf/component selection is explicitly supplied by the project's existing library.
"""
from copy import deepcopy
from hashlib import sha256
from math import isfinite

from ..normalize import Snapshot


class InterpretationError(ValueError):
    """A missing/ambiguous fact blocks this subtree; no partial silent import."""


def key_for(node_id: str) -> str:
    return 'node-' + sha256(node_id.encode()).hexdigest()[:20]


def captured_subtree(source: Snapshot,node_id: str) -> list:
    covered=[]
    def walk(id):
        if id in covered or id not in source.nodes:raise InterpretationError('Invalid atomic capture coverage')
        covered.append(id);listed=source.metadata(id,'children').get('value',[])
        actual={k for k,n in source.nodes.items() if n['parent']==id}
        if not isinstance(listed,list) or len(listed)!=len(set(listed)) or set(listed)!=actual:
            raise InterpretationError('Incomplete atomic capture coverage')
        for child in listed:walk(child)
    walk(node_id);return covered


def atomic_component(source: Snapshot,node_id: str,master: dict) -> dict:
    node=source.nodes[node_id]
    if (node['type']!='INSTANCE' or set(master)!={'id','key'} or not node['main']
            or any(node['main'].get(k)!=v for k,v in master.items())):
        raise InterpretationError('Atomic library master does not match captured instance')
    return {'master':deepcopy(master),'snapshotSha256':source.sha256,'nodes':captured_subtree(source,node_id)}


def atomic_asset(source: Snapshot,node_id: str,asset: dict) -> dict:
    export=source.details.get('exports',{}).get(node_id)
    if source.nodes[node_id]['type']!='FRAME' or not export or set(asset)!={'file','sha256'} or any(export.get(k)!=v for k,v in asset.items()):
        raise InterpretationError('Asset boundary requires an explicit captured Frame export')
    return {'asset':deepcopy(asset),'snapshotSha256':source.sha256,'nodes':captured_subtree(source,node_id)}


def atomic_slots(source,node_id,slots):
    if source.nodes[node_id]['type']!='FRAME' or not isinstance(slots,dict) or not slots:
        raise InterpretationError('Explicit frame slots required')
    covered=captured_subtree(source,node_id)
    if any(not isinstance(ids,list) or not ids or len(ids)!=len(set(ids)) or not set(ids)<=set(covered[1:]) for ids in slots.values()):
        raise InterpretationError('Invalid or incomplete frame slot references')
    return {'slots':deepcopy(slots),'snapshotSha256':source.sha256,'nodes':covered}


def checked_boundary(source,node_id,proof):
    if 'slots'in proof:return atomic_slots(source,node_id,proof['slots'])
    if 'master'in proof:return atomic_component(source,node_id,proof['master'])
    if 'asset'in proof:return atomic_asset(source,node_id,proof['asset'])
    raise InterpretationError('Unknown library boundary')


def interpret(source: Snapshot, root_id: str, snapshot_id: str, leaves: dict, profile: dict, visuals=None, omissions=None, exclusions=None, shapes=None, roles=None) -> dict:
    """Return a Composition root, Fluid node intents, values and decision evidence.

    `leaves` binds captured terminal nodes to existing component/instance/style
    contracts. It contains no parent/children/layout specifications. All ordering
    and nesting come from captured child lists and checked parent references.
    """
    required={'version','ordinaryContent','rootMaximum','equalFillColumns'}
    optional={'negativeSpacing','gridRowGap','alignCaptured','boundFrameWidthsAsMax','fixedMediaFrames','rootCenter','inlineInset','wrapHorizontalClusters','unsupportedOutput','mixedColumns','stretchSizing','componentHug','visualPolicy','hierarchyPolicy'}
    if (not required<=set(profile) or set(profile)-required-optional
            or type(profile['version']) is not int or profile['version'] != 1 or profile['ordinaryContent'] != 'available-intrinsic'):
        raise InterpretationError('Unsupported explicit hierarchy project profile')
    for name in ('alignCaptured','boundFrameWidthsAsMax','fixedMediaFrames','rootCenter'):
        if name in profile and type(profile[name]) is not bool:raise InterpretationError('Invalid project flag '+name)
    if 'negativeSpacing'in profile and profile['negativeSpacing']!='overlap-inline':
        raise InterpretationError('Unsupported negative spacing policy')
    if profile.get('visualPolicy','strict') not in ('strict','preserve-content'):raise InterpretationError('Unsupported visual loss policy')
    preserving=profile.get('visualPolicy')=='preserve-content'
    if profile.get('hierarchyPolicy','strict') not in ('strict','content'):raise InterpretationError('Unsupported hierarchy policy')
    loose=profile.get('hierarchyPolicy')=='content'
    visual_losses=[]
    visuals=deepcopy(visuals or {});omissions=omissions or {};exclusions=exclusions or {};shapes=shapes or {};roles=roles or {}
    if profile.get('unsupportedOutput','visible') not in ('visible','report-only','compact'):raise InterpretationError('Invalid unsupported output policy')
    values = {}
    def parameter(spec):
        if not isinstance(spec, dict) or set(spec) != {'token', 'value'}:
            raise InterpretationError('Expected a shared project length parameter')
        if spec['token'] in values and values[spec['token']] != spec['value']:
            raise InterpretationError('Conflicting project length parameter')
        values[spec['token']] = spec['value']
        return spec['token']
    maximum = parameter(profile['rootMaximum'])
    minimum = parameter(profile['equalFillColumns']) if profile['equalFillColumns'] is not None else None
    intents, decisions, warnings, visited, used_leaves = {}, [], [], set(), set()
    watch = ('children','layoutMode','layoutWrap','layoutSizingHorizontal','layoutSizingVertical',
             'layoutPositioning','primaryAxisAlignItems','counterAxisAlignItems','itemSpacing',
             'paddingTop','paddingRight','paddingBottom','paddingLeft','constraints',
             'minWidth','maxWidth','minHeight','maxHeight','main','componentSet',
             'variantProperties','componentProperties','reactions')
    def fact(node_id, field):
        observed = source.metadata(node_id, field)
        if observed['availability'] != 'captured':
            raise InterpretationError(f'{node_id}: {field} {observed["availability"]}')
        return observed['value']
    def number(node_id, name, signed=False):
        v = fact(node_id, name)
        if type(v) not in (float, int) or not isfinite(v) or (v < 0 and not signed):
            raise InterpretationError(f'{node_id}: invalid {name}')
        return v
    def length(value):
        key = '--hierarchy-space-' + format(value, 'g').replace('.', '-')
        values[key] = format(value, 'g') + 'px'
        return key
    def spacing(node_id,name):return length(number(node_id,name))
    def loss(node_id,prop,reason,critical=False):
        value=source.metadata(node_id,prop)
        if value['availability']!='captured':raise InterpretationError('Loss requires captured property')
        visual_losses.append({'snapshot':snapshot_id,'nodeId':node_id,'property':prop,'value':deepcopy(value['value']),'reason':reason,'severity':'critical' if critical else 'warning'})
    def build(node_id):
        if node_id not in source.nodes or node_id in visited:
            raise InterpretationError(f'{node_id}: missing/repeated/cyclic captured child')
        visited.add(node_id)
        n = source.nodes[node_id]
        if node_id in exclusions or node_id in omissions:
            covered=captured_subtree(source,node_id);key=key_for(node_id)
            geometry={k:fact(node_id,k) for k in ('x','y','width','height')}
            origin=[{'snapshot':snapshot_id,'nodes':[node_id]}]
            reason=exclusions.get(node_id) or omissions[node_id]
            if node_id in exclusions:
                decisions.append({'nodeId':node_id,'key':key,'rule':'explicit-project-exclusion','reason':reason,'coveredNodes':covered})
                return {'key':key,'kind':'excluded','geometry':geometry,'origins':origin,'reason':reason,'coverageStatus':'project-excluded'}
            if profile.get('unsupportedOutput')=='report-only':
                decisions.append({'nodeId':node_id,'key':key,'rule':'blocked-subtree-omitted','reason':reason,'coveredNodes':covered})
                return {'key':key,'kind':'excluded','geometry':geometry,'origins':origin,'reason':reason}
            message={'key':key+'-notice','kind':'message','geometry':deepcopy(geometry),'origins':origin,
                     'attrs':{},'reason':reason,'message':(n['name'] or n['type'])+' — nicht automatisch importiert: '+reason}
            if profile.get('unsupportedOutput')=='compact':
                message['message']='Nicht importiert';message['diagnostic']='compact'
                message['attrs']={'title':reason,'aria-label':reason}
            intents[key]={'role':'container','arrangement':'flow','inline':{'mode':'available'},'block':{'mode':'intrinsic'},'padding':[length(2 if profile.get('unsupportedOutput')=='compact' else 20)]*4}
            decisions.append({'nodeId':node_id,'key':key,'rule':'blocked-subtree-placeholder','reason':reason,'coveredNodes':covered})
            return {'key':key,'kind':'container','geometry':geometry,'origins':origin,'attrs':{'data-layout-key':key,'data-import-status':'unsupported'},
                    'selector':'[data-layout-key="'+key+'"]','style':{'background':'#fff8e7','color':'#713f12','font-family':'Inter, sans-serif','font-size':'12px' if profile.get('unsupportedOutput')=='compact' else '14px','overflow-wrap':'anywhere'},'children':[message]}
        leaf=leaves.get(node_id,{})
        role_hint=roles.get(node_id,{})
        local_media=role_hint.get('kind')=='local-media'
        decorative=bool(leaf.get('decoration'))
        visibility = source.metadata(node_id,'visible')
        if visibility['availability']=='captured' and visibility['value'] is not True:
            raise InterpretationError(f'{node_id}: hidden/invalid visibility requires an explicit exclusion')
        constraints = source.metadata(node_id,'constraints')
        constraint_context = None
        if constraints['availability']=='captured' and constraints['value'] != {'horizontal':'MIN','vertical':'MIN'} and not (leaf.get('media') and leaf.get('atomic')) and not local_media:
            if (not isinstance(constraints['value'],dict) or set(constraints['value'])!={'horizontal','vertical'}
                    or any(v not in ('MIN','MAX','CENTER','STRETCH','SCALE') for v in constraints['value'].values())):
                raise InterpretationError(f'{node_id}: invalid constraint value')
            parent = n['parent']
            if (parent in source.nodes and source.metadata(parent,'layoutMode').get('value') in ('HORIZONTAL','VERTICAL')
                    and source.metadata(node_id,'layoutPositioning').get('value')=='AUTO'
                    and node_id in source.metadata(parent,'children').get('value',[])):
                constraint_context={'rule':'auto-layout-flow-takes-precedence','parent':parent,'captured':deepcopy(constraints['value'])}
            else:
                raise InterpretationError(f'{node_id}: non-MIN constraints need an explicit interpretation')
        if fact(node_id, 'layoutPositioning') != 'AUTO' and not ((decorative or local_media) and fact(node_id,'layoutPositioning')=='ABSOLUTE'):
            raise InterpretationError(f'{node_id}: positioned content/decorations need an explicit mapping')
        for field in ('rotation','opacity'):
            f = source.metadata(node_id, field)
            if f['availability'] == 'captured' and f['value'] != (0 if field == 'rotation' else 1) and not (field=='rotation' and node_id in shapes):
                if preserving:
                    if type(f['value']) not in (int,float) or not isfinite(f['value']) or field=='opacity' and not 0<=f['value']<=1:raise InterpretationError('Invalid captured visual value')
                    loss(node_id,field,'Unsupported '+field+' retained as source evidence; property not applied',critical=field=='opacity')
                else:raise InterpretationError(f'{node_id}: unsupported {field}')
        for field in ('minWidth','maxWidth','minHeight','maxHeight'):
            f = source.metadata(node_id, field)
            if f['availability'] == 'captured' and not (field.startswith('min') and f['value']==0):
                raise InterpretationError(f'{node_id}: explicit {field} needs a supported bound mapping')
        for field in ('layoutSizingHorizontal','layoutSizingVertical'):
            if fact(node_id, field) not in ('FILL','HUG','FIXED'):
                raise InterpretationError(f'{node_id}: unknown sizing behavior')
        key = key_for(node_id)
        geometry = {p: number(node_id,p) for p in ('width','height')}
        # x/y may be negative canvas positions; they never become CSS offsets.
        for p in ('x','y'):
            v = fact(node_id,p)
            if type(v) not in (float,int) or not isfinite(v):raise InterpretationError('Invalid reference position')
            geometry[p] = v
        origins = [{'snapshot':snapshot_id,'nodes':[node_id]}]
        node = {'key':key,'kind':'container','geometry':geometry,'origins':origins,
                'attrs':{'data-layout-key':key,'data-figma-node':node_id},
                'selector':'[data-layout-key="'+key+'"]','style':{},'children':[]}
        node['style']=deepcopy(visuals.get(node_id,{}))
        if set(node['style'])-{'background','background-color','border-radius','box-shadow'}:
            raise InterpretationError('Visual bindings cannot provide layout geometry')
        intent = {'role':'container','arrangement':'stack','inline':{'mode':'available'},
                  'block':{'mode':'intrinsic'}}
        record = {'nodeId':node_id,'key':key,'facts':[source.metadata(node_id,p) for p in watch],
                  'componentReference':deepcopy(n['main']),'sources':['explicit-capture'],
                  'projectPolicy':profile['ordinaryContent']}
        if constraint_context:record['constraintContext']=constraint_context
        if node_id in shapes:
            shape=shapes[node_id]
            if n['type']!='RECTANGLE' or source.metadata(node_id,'children').get('value'):raise InterpretationError('Invalid decorative primitive')
            matrix=source.metadata(node_id,'relativeTransform').get('value',[[1,0,0],[0,1,0]])
            if shape.get('snapshotSha256')!=source.sha256 or shape['sourceRotation']!=fact(node_id,'rotation') or shape['matrix']!=[matrix[0][0],matrix[1][0],matrix[0][1],matrix[1][1]]:
                raise InterpretationError('Stale decorative transform binding')
            node['attrs'].update({'aria-hidden':'true','data-import-role':'decoration'})
            node['style']={'background':shape['background']}
            intent.update(role='decoration',arrangement='flow',inline={'mode':'fixed','token':length(number(node_id,'width')),'reason':shape['reason']},block={'mode':'fixed','token':length(number(node_id,'height')),'reason':shape['reason']},transform=shape['matrix'])
            if profile.get('stretchSizing') and fact(node_id,'layoutSizingVertical')=='FILL':intent['block']={'mode':'remaining'}
            if profile.get('mixedColumns') and any(abs(v)>1e-12 for v in (shape['matrix'][1],shape['matrix'][2])):intent['reserveTransform']=True
            record['rule']='explicit-decorative-rectangle';record['sourceTransform']={'matrix':shape['matrix'],'rotation':shape['sourceRotation'],'translation':'not projected'}
        elif role_hint.get('kind')=='primitive':
            if set(role_hint)!={'kind','reason','detail'} or not role_hint['reason']:raise InterpretationError('Explicit primitive role needs captured details and reason')
            from ..visual_properties import primitive_presentation
            node['style']=primitive_presentation(source,node_id,role_hint['detail'])
            node['attrs'].update({'aria-hidden':'true','data-import-role':'decoration'})
            intent.update(role='decoration',arrangement='flow')
            if fact(node_id,'layoutSizingHorizontal')!='FILL':intent['inline']={'mode':'bounded','token':length(number(node_id,'width'))}
            if number(node_id,'height')>0:intent['block']={'mode':'fixed','token':length(number(node_id,'height')),'reason':role_hint['reason']}
            record['rule']='explicit-empty-painted-primitive';record['primitiveReason']=role_hint['reason']
        elif node_id in leaves:
            leaf = leaves[node_id]
            if not {'component','instance','style'}<=set(leaf) or set(leaf)-{'component','instance','style','atomic','media','decoration'}:
                raise InterpretationError('Leaf binding cannot contain a prepared layout tree')
            captured_children = source.metadata(node_id,'children')
            if captured_children.get('value'):
                proof=leaf.get('atomic')
                if not proof:raise InterpretationError('Atomic components with captured children need a separate library contract')
                expected=checked_boundary(source,node_id,proof)
                if proof!=expected:raise InterpretationError('Stale atomic library coverage')
                record['atomicBoundary']=deepcopy(proof)
            elif 'atomic' in leaf:
                if leaf['atomic']!=checked_boundary(source,node_id,leaf['atomic']):
                    raise InterpretationError('Stale atomic library coverage')
            used_leaves.add(node_id)
            node['style'] = deepcopy(leaf['style'])
            node['children'] = [{'key':key+'-component','kind':'component','geometry':deepcopy(geometry),
                                 'origins':deepcopy(origins),'component':leaf['component'],'instance':leaf['instance']}]
            intent.update(role='content',arrangement='flow')
            if decorative:
                if not leaf.get('atomic'):raise InterpretationError('Decoration needs a checked asset boundary')
                intent.update(role='decoration',overlay=True)
                node['style'].update({'--media-block-size':'100%','--media-fit':'cover','--media-position':'50% 0%'})
            elif leaf.get('media')=='fluid':
                intent.update(role='media',aspect={'width':number(node_id,'width'),'height':number(node_id,'height'),'reason':'Captured media frame ratio'})
                node['style']['--media-block-size']='100%'
            elif leaf.get('media'):
                intent.update(role='media',inline={'mode':'fixed','token':length(number(node_id,'width')),'reason':'Verified library media'},
                              block={'mode':'fixed','token':length(number(node_id,'height')),'reason':'Verified library media'})
            elif 'atomic' in leaf:
                intent['stretch']=True
            if profile.get('componentHug') and intent['role']=='content' and fact(node_id,'layoutSizingHorizontal')=='HUG' and ('atomic'in leaf or roles.get(n['parent'],{}).get('kind')=='fixed-box'):
                intent['inline']={'mode':'intrinsic'}
            record['rule'] = 'explicit-library-leaf; parent-width / natural-height project policy'
        elif (local_media and (source.metadata(node_id,'layoutMode').get('value')=='NONE' or source.metadata(node_id,'children').get('value')==[])) or (loose and (n['type']=='GROUP' or source.metadata(node_id,'layoutMode').get('value')=='NONE')):
            children=fact(node_id,'children')
            actual={id for id,v in source.nodes.items() if v['parent']==node_id}
            if (not isinstance(children,list) or any(not isinstance(c,str) for c in children)
                    or len(children)!=len(set(children)) or set(children)!=actual):
                raise InterpretationError('Incomplete free-layout child capture')
            if not local_media:
                if len(children)!=1:raise InterpretationError('Ambiguous free-layout composition needs an explicit relation')
                if n['type'] not in ('GROUP','FRAME','INSTANCE','COMPONENT'):raise InterpretationError('Unsupported free-layout node')
                # Preserve one checked child in normal flow; reference offsets
                # are not exterior CSS dimensions. No blanket group flattening.
                child=children[0]
                exact=(number(child,'x',True)==0 and number(child,'y',True)==0
                       and number(child,'width')==number(node_id,'width') and number(child,'height')==number(node_id,'height'))
                prop='children' if n['type']=='GROUP' else 'layoutMode'
                if not exact:
                    if not preserving:raise InterpretationError('Free-layout geometry differs from child')
                    loss(node_id,prop,'Single-child content flow; captured offsets/bounds not projected')
                record['rule']='checked-single-child-content-flow'
            else:record['rule']='explicit-bounded-media-composition'
            intent['arrangement']='flow'
            node['children']=[visit(c) for c in children]
            for prop in ('fills','strokes','effects'):
                value=source.metadata(node_id,prop)
                represented=(prop=='fills' and {'background','background-color'} & set(node['style']) or prop=='strokes' and 'box-shadow'in node['style'])
                active = value.get('value')
                if isinstance(active, list):
                    # Captured hidden/transparent paints and effects have no visual output.
                    # Keep malformed entries active so they cannot silently disappear.
                    active = [entry for entry in active if not isinstance(entry, dict)
                              or (entry.get('visible', True) and entry.get('opacity', 1) != 0)]
                if active and not represented:
                    if not preserving:raise InterpretationError('Free-layout visual property requires mapping')
                    loss(node_id,prop,'Unsupported free-layout presentation; content retained')
        else:
            if n['type'] not in ('FRAME','INSTANCE','COMPONENT','SLOT'):
                raise InterpretationError(f'{node_id}: no component/asset binding for {n["type"]}')
            children = fact(node_id,'children')
            actual = {id for id,v in source.nodes.items() if v['parent']==node_id}
            if (not isinstance(children,list) or not children or any(not isinstance(c,str) for c in children)
                    or len(children)!=len(set(children)) or set(children)!=actual):
                raise InterpretationError(f'{node_id}: incomplete/ambiguous ordered child capture')
            if preserving:
                effects=source.metadata(node_id,'effects')
                if effects['availability']=='captured':
                    from ..visual_properties import project_effects
                    shadow,unsupported_effects=project_effects(effects['value'])
                    if shadow:
                        existing=node['style'].get('box-shadow')
                        node['style']['box-shadow']=', '.join(v for v in (existing,shadow) if v)
                    for item in unsupported_effects:
                        loss(node_id,'effects',str(item['index'])+': '+item['reason'],critical=any(e.get('type') in ('LAYER_BLUR','BACKGROUND_BLUR') for e in effects['value']))
            for p in ('fills','strokes','effects'):
                f = source.metadata(node_id,p)
                if (f['availability']=='captured' and any(v.get('visible',True) and v.get('opacity',1)>0 for v in f['value'])
                        and not (p=='fills' and {'background','background-color'} & set(visuals.get(node_id,{}))
                                 or p=='strokes' and 'box-shadow'in visuals.get(node_id,{}))):
                    if preserving:
                        if p!='effects':loss(node_id,p,'Unsupported visual property; descendants retained',critical=p=='fills')
                    else:raise InterpretationError(f'{node_id}: nonempty container {p} needs visual mapping')
            axis = fact(node_id,'layoutMode')
            if local_media and axis=='NONE':axis='VERTICAL'
            if axis not in ('VERTICAL','HORIZONTAL') or fact(node_id,'layoutWrap')!='NO_WRAP':
                raise InterpretationError(f'{node_id}: unsupported or missing explicit Auto Layout')
            primary=fact(node_id,'primaryAxisAlignItems')
            if primary not in (('MIN','CENTER','MAX','SPACE_BETWEEN') if profile.get('alignCaptured') else ('MIN',)):
                raise InterpretationError(f'{node_id}: unsupported primary-axis distribution')
            align = fact(node_id,'counterAxisAlignItems')
            if align not in ('MIN','CENTER'):
                raise InterpretationError(f'{node_id}: unsupported cross-axis alignment')
            if align=='CENTER' and not profile.get('alignCaptured'):warnings.append({'nodeId':node_id,'code':'alignment-not-projected',
                'detail':'Captured CENTER retained as evidence; current Fluid v1 uses its default alignment.'})
            inline = fact(node_id,'layoutSizingHorizontal')
            intent.update(axis='row' if axis=='HORIZONTAL' else 'column',
                          gap=length(0) if number(node_id,'itemSpacing',True)<0 and profile.get('negativeSpacing')=='overlap-inline' else spacing(node_id,'itemSpacing'),
                          padding=[spacing(node_id,'padding'+p) for p in ('Top','Right','Bottom','Left')])
            if profile.get('alignCaptured'):
                intent.update(align={'MIN':'start','CENTER':'center'}[align],justify={'MIN':'start','CENTER':'center','MAX':'end','SPACE_BETWEEN':'space-between'}[primary])
            gap=number(node_id,'itemSpacing',True)
            if gap<0 and profile.get('negativeSpacing')=='overlap-inline':
                if axis!='HORIZONTAL' or abs(gap)>=min(number(c,'width') for c in children):
                    raise InterpretationError('Unsupported overlap geometry')
                intent['overlap']={'token':length(abs(gap)),'reason':f'Captured horizontal itemSpacing {gap:g}px'}
                record['negativeSpacing']={'captured':gap,'projection':'inline-overlap; source unchanged'}
            if inline=='HUG':intent['inline']={'mode':'intrinsic'}
            if profile.get('fixedMediaFrames') and all(leaves.get(c,{}).get('media') for c in children):
                if inline=='FIXED' and fact(node_id,'layoutSizingVertical')=='FIXED':
                    intent.update(role='media',inline={'mode':'fixed','token':length(number(node_id,'width')),'reason':'Captured fixed media frame'},
                                  block={'mode':'fixed','token':length(number(node_id,'height')),'reason':'Captured fixed media frame'})
            if profile.get('boundFrameWidthsAsMax') and inline=='FIXED' and intent['role']=='container':
                width=source.metadata(node_id,'width')
                refs=width.get('references',[])
                if len(refs)==1 and refs[0]['kind']=='variable':
                    bound=source.resolve_variable(refs[0]['id'],node_id)
                    if bound!=width['value']:raise InterpretationError('Bound width differs from captured variable')
                    intent['inline']={'mode':'bounded','token':length(bound)}
                    record['widthInterpretation']='bound variable maximum; not fixed reference width'
            if (profile.get('boundFrameWidthsAsMax') and inline=='HUG' and len(children)==1
                    and leaves.get(children[0],{}).get('atomic',{}).get('master') and not leaves[children[0]].get('media')):
                child=children[0];width=source.metadata(child,'width');refs=width.get('references',[])
                if fact(child,'layoutSizingHorizontal')=='FIXED' and len(refs)==1 and refs[0]['kind']=='variable':
                    bound=source.resolve_variable(refs[0]['id'],child)
                    if bound!=width['value']:raise InterpretationError('Atomic bound width differs from captured variable')
                    intent['inline']={'mode':'bounded','token':length(bound)}
                    record['widthInterpretation']='sole checked master width variable as flexible wrapper maximum'
            node['kind']='stack'
            record['rule']='explicit-'+axis.lower()+'-auto-layout'
            if axis=='HORIZONTAL' and len(children)>1 and all(fact(c,'layoutSizingHorizontal')=='FILL' for c in children):
                widths = [number(c,'width') for c in children]
                if max(widths)-min(widths)>1/64:
                    raise InterpretationError(f'{node_id}: unequal FILL siblings need a distribution decision')
                if minimum is not None:
                    intent.pop('axis');intent.update(arrangement='grid',columns={'minimum':minimum})
                    if 'overlap'in intent and 'gridRowGap'in profile:intent['overlap']['rowGap']=parameter(profile['gridRowGap'])
                    if profile.get('alignCaptured') and all(fact(c,'layoutSizingVertical')=='FILL' for c in children):
                        intent['align']='stretch';record['crossAxisFill']='stretch natural grid row'
                    record.update(rule='equal-fill-siblings-with-project-grid-policy',
                                  sources=['explicit-capture','geometry-check','project-default'])
                else:
                    warnings.append({'nodeId':node_id,'code':'no-column-reflow-policy',
                                     'detail':'Horizontal stack kept; no implicit Grid or wrapping inferred.'})
            if (profile.get('wrapHorizontalClusters') and intent['arrangement']=='stack' and intent.get('axis')=='row'
                    and 'overlap'not in intent and intent['role']=='container'):
                intent.update(wrap=True,intrinsicItems=True);record['wrapOrigin']='project-profile; no inferred breakpoint'
            node['children']=[visit(c) for c in children]
        if local_media:
            if n['type'] not in ('FRAME','INSTANCE','RECTANGLE') or fact(node_id,'rotation')!=0:
                raise InterpretationError('Unsupported local media node')
            intent.update(role='media',inline={'mode':'fixed','token':length(number(node_id,'width')),'reason':'Captured bounded media scope'},
                          block={'mode':'fixed','token':length(number(node_id,'height')),'reason':'Captured bounded media scope'})
            if not role_hint.get('root'):
                intent['localMedia']={'parent':key_for(n['parent']),'x':fact(node_id,'x'),'y':fact(node_id,'y')}
            else:intent['mediaScope']=True
            if role_hint.get('fluid'):
                width,height=number(node_id,'width'),number(node_id,'height')
                if width<=0 or height<=0:raise InterpretationError('Invalid media reference dimensions')
                if role_hint.get('root'):
                    intent.update(inline={'mode':'bounded','token':length(width)},block={'mode':'intrinsic'},
                                  aspect={'width':width,'height':height,'reason':'Captured local media frame ratio'})
                else:
                    parent=roles.get(n['parent'],{})
                    if parent.get('kind')!='local-media' or not parent.get('fluid'):raise InterpretationError('Missing fluid media parent')
                    pw,ph=number(n['parent'],'width'),number(n['parent'],'height')
                    x,y=number(node_id,'x',True),number(node_id,'y',True)
                    if pw<=0 or ph<=0 or x<0 or y<0 or x+width>pw+1e-6 or y+height>ph+1e-6:raise InterpretationError('Media placement exceeds captured scope')
                    intent['inline']={'mode':'available'};intent['block']={'mode':'intrinsic'}
                    intent['localMedia'].update(referenceWidth=pw,referenceHeight=ph,width=width,height=height)
            node['style']['--media-block-size']='100%'
            if source.metadata(node_id,'clipsContent').get('value') is True:intent['mediaClip']=True
        elif role_hint.get('kind')=='fixed-box':
            intent.update(inline={'mode':'fixed','token':length(number(node_id,'width')),'reason':'Explicit internal component role'},
                          block={'mode':'fixed','token':length(number(node_id,'height')),'reason':'Explicit internal component role'})
        elif role_hint.get('kind')=='content-container' and intent['inline']['mode']!='bounded':
            intent['inline']={'mode':'bounded','token':parameter(role_hint['maximum'])}
            record['widthInterpretation']='shared project content maximum; not fixed canvas width'
        elif profile.get('stretchSizing') and node_id not in leaves and node_id not in shapes:
            parent=source.nodes.get(n['parent'])
            if fact(node_id,'layoutSizingVertical')=='FILL' and parent:
                axis=source.metadata(n['parent'],'layoutMode').get('value')
                intent['block']={'mode':'stretch' if axis=='HORIZONTAL' else 'remaining'}
            if intent.get('axis')=='row' and any(source.metadata(c['origins'][0]['nodes'][0],'layoutSizingVertical').get('value')=='FILL' for c in node['children'] if c['kind']!='excluded'):
                intent['wrap']=False;intent.pop('intrinsicItems',None)
        # All-media frames keep their explicit fixed block size, not an ordinary content height.
        if (profile.get('fixedMediaFrames') and intent['role']=='container' and node.get('children')
                and all(intents.get(c['key'],{}).get('role')=='media' for c in node['children'])
                and fact(node_id,'layoutSizingVertical')=='FIXED'):
            intent['block']={'mode':'fixed','token':length(number(node_id,'height')),'reason':'Captured media-only frame'}
        if loose and intent['inline']['mode']=='intrinsic' and len(node.get('children',[]))==1:
            child_intent=intents.get(node['children'][0]['key'],{})
            if child_intent.get('mediaScope') and child_intent.get('inline',{}).get('mode')=='bounded':
                # Percentage-sized media has no intrinsic contribution to a HUG
                # wrapper. Carry its verified preferred maximum to that wrapper,
                # retaining available width and natural aspect-driven height.
                intent['inline']=deepcopy(child_intent['inline'])
                record['widthInterpretation']='sole bounded media scope supplies HUG wrapper maximum'
        if profile.get('mixedColumns') and intent.get('axis')=='row' and not local_media:
            content=[c for c in node['children'] if intents.get(c['key'],{}).get('role')!='decoration']
            mode=[source.metadata(c['origins'][0]['nodes'][0],'layoutSizingHorizontal').get('value') for c in content]
            widths=[c['geometry']['width'] for c in content]
            if len(content)>1 and all(m in ('FILL','FIXED') for m in mode) and 'FILL'in mode and max(widths)-min(widths)<1/64 and (len(content)!=len(node['children']) or 'FIXED'in mode):
                cells=[]
                for child in node['children']:
                    if intents.get(child['key'],{}).get('role')=='decoration':
                        if not cells:raise InterpretationError('Leading decoration has no content owner')
                        cells[-1]['children'].append(child)
                    else:
                        ck=child['key']+'-cell';cell={'key':ck,'kind':'container','geometry':deepcopy(child['geometry']),'origins':deepcopy(child['origins']),
                            'attrs':{'data-layout-key':ck},'selector':'[data-layout-key="'+ck+'"]','style':{},'children':[child]}
                        intents[ck]={'role':'container','arrangement':'stack','axis':'row','inline':{'mode':'available'},'block':{'mode':'intrinsic'},'gap':intent['gap'],'align':'center'}
                        cells.append(cell)
                node['children']=cells
                if any(len(cell['children'])>1 for cell in cells):
                    intent.update(arrangement='stack',axis='row',wrap=True);intent.pop('intrinsicItems',None)
                    for cell in cells:
                        footprint=0
                        for ornament in cell['children'][1:]:
                            oi=intents[ornament['key']];w,h=ornament['geometry']['width'],ornament['geometry']['height']
                            m=oi.get('transform',[1,0,0,1]);footprint+=abs(m[0])*w+abs(m[2])*h
                        intents[cell['key']]['wrapBasis']={'minimum':minimum,'reference':length(cell['children'][0]['geometry']['width']),
                            'ornament':length(footprint),'spacing':intent['gap'] if footprint else length(0)}
                else:
                    intent.pop('axis',None);intent.pop('wrap',None);intent.pop('intrinsicItems',None)
                    intent.update(arrangement='grid',columns={'minimum':minimum,'referenceMinimum':length(min(widths))})
                record['columnPolicy']='equal captured content columns, attached local ornaments; intrinsic project reflow'
        if node_id==root_id:
            intent['inline']={'mode':'bounded','token':maximum}
            record['rootMaximumOrigin']='project-profile; not reference frame width'
            if profile.get('rootCenter'):intent['center']=True
            if 'inlineInset'in profile:
                inset=parameter(profile['inlineInset']);intent['padding'][1]=inset;intent['padding'][3]=inset
                record['inlineInsetOrigin']='project-profile'
        intents[key]=intent
        record['intent']=deepcopy(intent);decisions.append(record)
        return node
    def visit(node_id):
        try:return build(node_id)
        except InterpretationError as error:
            if not hasattr(error,'node_id'):error.node_id=node_id
            raise
    root=visit(root_id)
    if used_leaves!=set(leaves):raise InterpretationError('Unused/out-of-scope leaf bindings')
    return {'root':root,'intents':intents,'values':values,'decisions':decisions,'warnings':warnings,
            'snapshotSha256':source.sha256,'profile':deepcopy(profile),**({'visualLosses':visual_losses} if preserving else {})}
