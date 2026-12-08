"""Small source-backed visual projections and auditable property losses."""
from math import isfinite


def number(value):
    if type(value)not in (int,float)or not isfinite(value):raise ValueError('Visual value must be finite')
    return value


def project_effects(effects):
    if not isinstance(effects,list):raise ValueError('Effects must be a captured list')
    shadows=[];losses=[]
    for i,e in enumerate(effects):
        if not isinstance(e,dict)or type(e.get('visible',True))is not bool:raise ValueError('Invalid captured effect')
        if not e.get('visible',True):continue
        kind=e.get('type')
        if kind not in ('DROP_SHADOW','INNER_SHADOW')or e.get('blendMode','NORMAL')!='NORMAL':
            losses.append({'index':i,'reason':'Unsupported effect type or blend: '+str(kind)});continue
        color=e['color'];rgba=[number(color[k])for k in ('r','g','b','a')]
        if any(not 0<=v<=1 for v in rgba):raise ValueError('Invalid shadow color/alpha')
        x,y=(number(e['offset'][k])for k in ('x','y'));blur=number(e['radius']);spread=number(e.get('spread',0))
        if blur<0:raise ValueError('Negative shadow blur')
        if e.get('showShadowBehindNode',True)is False:
            losses.append({'index':i,'reason':'Clipped shadow behind transparent node is not projected'});continue
        paint='rgba('+', '.join([*(str(round(v*255))for v in rgba[:3]),format(rgba[3],'.12g')])+')'
        shadows.append(('inset 'if kind=='INNER_SHADOW'else '')+' '.join(format(v,'.12g')+'px'for v in (x,y,blur,spread))+' '+paint)
    return ', '.join(shadows),losses


def verify_losses(model,project):
    from .normalize import load_snapshot
    from .output_contract import read_file,digest,json_bytes
    proofs={e['id']:e for e in model['evidence']if e['kind']=='snapshot'};cache={};result=[];seen=set()
    for item in model.get('visualLosses',[]):
        if set(item)!={'snapshot','nodeId','property','value','reason','severity'}or item['severity']not in ('warning','critical')or not isinstance(item['reason'],str)or not item['reason']:raise ValueError('Invalid property-loss evidence')
        sid=item['snapshot'];proof=proofs[sid]
        if sid not in cache:
            raw=read_file(project,proof['path'])
            if digest(raw)!=proof['sha256']:raise ValueError('Visual loss snapshot hash mismatch')
            cache[sid]=load_snapshot(project/proof['path'],payload=raw)
        fact=cache[sid].metadata(item['nodeId'],item['property'])
        if fact['availability']!='captured'or json_bytes(fact['value'])!=json_bytes(item['value']):raise ValueError('Visual loss differs from source property')
        identity=(sid,item['nodeId'],item['property'],item['reason'])
        if identity in seen:raise ValueError('Duplicate property-loss evidence')
        seen.add(identity);result.append(dict(item))
    return result

def primitive_presentation(source, node_id, detail):
    """A checked, empty painted primitive, never a content/frame classifier.

    Extra stroke/arc facts come from a separate pinned capture. Existing source
    facts must agree; unsupported geometry or behavior remains an error.
    """
    from .adapters.captured_content import paint_color
    from math import tau
    node=source.nodes[node_id]
    if node['type'] not in ('FRAME','RECTANGLE','ELLIPSE','LINE') or detail.get('id')!=node_id or detail.get('type')!=node['type']:
        raise ValueError('Unsupported primitive identity')
    for prop in ('width','height','fills','strokes','strokeWeight','rotation','opacity','effects'):
        fact=source.metadata(node_id,prop)
        if fact['availability']!='captured' or prop not in detail or fact['value']!=detail[prop]:raise ValueError('Primitive supplement differs from captured '+prop)
    children=source.metadata(node_id,'children')
    if (node['type']=='FRAME' and children.get('value')!=[] or children.get('value')
            or any(n['parent']==node_id for n in source.nodes.values())):raise ValueError('Primitive cannot consume descendants')
    if source.metadata(node_id,'reactions').get('value')!=[] or detail['effects'] or detail['rotation']!=0 or detail['opacity']!=1:
        raise ValueError('Primitive cannot hide behavior, transforms or effects')
    if detail.get('dashPattern')!=[] or detail.get('strokeCap')!='NONE':raise ValueError('Unsupported primitive stroke geometry')
    if node['type']=='ELLIPSE':
        arc=detail.get('arcData',{})
        if abs(arc.get('startingAngle',-1))>1e-6 or abs(arc.get('endingAngle',-1)-tau)>1e-6 or arc.get('innerRadius')!=0:raise ValueError('Only complete solid ellipses are supported')
    w,h=number(detail['width']),number(detail['height'])
    if w<=0 or h<0:raise ValueError('Invalid primitive bounds')
    fills=[p for p in detail['fills'] if p.get('visible',True) and p.get('opacity',1)>0]
    strokes=[p for p in detail['strokes'] if p.get('visible',True) and p.get('opacity',1)>0]
    if len(fills)>1 or len(strokes)>1 or not fills and not strokes:raise ValueError('Primitive needs a scalar visible paint')
    style={}
    if fills:
        if h<=0:raise ValueError('A fill needs a positive area')
        style['background-color']=paint_color(fills[0],source,node_id)
    if node['type']=='ELLIPSE':style['border-radius']='50%'
    if strokes:
        weight=number(detail['strokeWeight'])
        if weight<=0:raise ValueError('Invalid primitive stroke width')
        color=paint_color(strokes[0],source,node_id)
        if h==0:style['border-top']=format(weight,'g')+'px solid '+color
        elif detail.get('strokeAlign')=='INSIDE':style['box-shadow']='inset 0 0 0 '+format(weight,'g')+'px '+color
        else:raise ValueError('Only inside box strokes or horizontal lines are supported')
    return style


def exported_media_size(source, node_id, exported):
    """Figma SVG exports already bake node rotation into their visual bounds.

    Reusing local pre-rotation width/height would distort that export. Only
    source-backed quarter turns and the SVG exporter rounding are accepted.
    """
    w,h=(source.metadata(node_id,k).get('value') for k in ('width','height'))
    angle=source.metadata(node_id,'rotation').get('value')
    if any(type(v) not in (float,int) or not isfinite(v) for v in (w,h,angle,*exported)) or w<=0 or h<=0:
        raise ValueError('Missing finite exported media geometry')
    turn=round(angle/90)
    if abs(angle-90*turn)>1e-4:raise ValueError('Only corroborated quarter-turn exports are supported')
    expected=(h,w) if turn%2 else (w,h)
    if len(exported)!=2 or any(v<=0 or abs(v-e)>1.000001 for v,e in zip(exported,expected)):
        raise ValueError('Exported SVG bounds do not corroborate source rotation')
    return tuple(exported)


def inside_box_strokes(source,node_id,detail):
    """Non-layout inside strokes, including mixed per-edge weights."""
    from .adapters.captured_content import paint_color
    if detail.get('id')!=node_id or source.nodes[node_id]['type']not in('FRAME','INSTANCE','COMPONENT','RECTANGLE'):raise ValueError('Unsupported inside stroke identity')
    if detail.get('strokeAlign')!='INSIDE'or detail.get('dashPattern')!=[]or detail.get('strokesIncludedInLayout')is not False:raise ValueError('Unsupported stroke layout or dashes')
    if source.metadata(node_id,'strokes').get('value')!=detail.get('strokes'):raise ValueError('Stroke supplement differs from source')
    paints=[p for p in detail['strokes']if p.get('visible',True)and p.get('opacity',1)>0]
    if len(paints)!=1:raise ValueError('Inside border needs one scalar paint')
    color=paint_color(paints[0],source,node_id);weights=[number(detail.get('stroke'+side+'Weight'))for side in('Top','Right','Bottom','Left')]
    if any(w<0 for w in weights):raise ValueError('Negative stroke edge')
    offsets=[(0,weights[0]),(-weights[1],0),(0,-weights[2]),(weights[3],0)]
    return ', '.join('inset '+format(x,'g')+'px '+format(y,'g')+'px 0 '+color for x,y in offsets if x or y)
