"""Explicit primitive-role mappings; no page IDs, coordinate positioning or semantics inference."""
from math import isfinite,cos,sin,radians
from .captured_content import paint_color


def decorations(source, rules):
    result={}
    for rule in rules:
        if set(rule)!={'match','role','reason'} or rule['role']!='decoration' or not rule['reason'] or not {'type','name'}<=set(rule['match']) or set(rule['match'])-{'type','name','layoutSizingVertical','layoutSizingHorizontal'} or rule['match']['type']!='RECTANGLE':
            raise ValueError('Unsupported explicit primitive role mapping')
        for id,n in source.nodes.items():
            if any((n.get(k) if k in ('type','name') else source.metadata(id,k).get('value'))!=v for k,v in rule['match'].items()):continue
            f=lambda key:source.metadata(id,key)
            if any(f(k)['availability']!='captured' for k in ('reactions','effects','strokes')):
                raise ValueError('Missing decorative behavior/effects metadata')
            if f('children').get('value') or any(f(k).get('value') for k in ('reactions','effects','strokes')):
                raise ValueError('Decorative primitive must not hide behavior, effects or children')
            if f('layoutSizingHorizontal').get('value')!='FIXED' or f('layoutSizingVertical').get('value') not in ('FIXED','FILL'):
                raise ValueError('Only captured fixed decorative rectangles are supported')
            paints=f('fills').get('value');matrix=f('relativeTransform').get('value');angle=f('rotation').get('value')
            if matrix is None and angle==0:matrix=[[1,0,0],[0,1,0]]
            if not isinstance(paints,list) or len(paints)!=1 or not isinstance(matrix,list) or len(matrix)!=2 or any(len(row)!=3 for row in matrix) or type(angle) not in (int,float) or not isfinite(angle):
                raise ValueError('Missing decorative paint/rotation matrix')
            a,c,_=matrix[0];b,d,_=matrix[1]
            expected=(cos(radians(-angle)),sin(radians(-angle)),-sin(radians(-angle)),cos(radians(-angle)))
            if any(type(v) not in (int,float) or not isfinite(v) for v in (a,b,c,d)) or any(abs(x-y)>1e-6 for x,y in zip((a,b,c,d),expected)):
                raise ValueError('Only corroborated pure rotation is supported; no scale/skew')
            result[id]={'snapshotSha256':source.sha256,'matrix':[a,b,c,d],'background':paint_color(paints[0],source,id),'reason':rule['reason'],'sourceRotation':angle}
    return result
