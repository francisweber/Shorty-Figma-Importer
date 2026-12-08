"""Explicit finite Figma affine/opaque linear-paint projections, independent of sections."""
from math import atan2, degrees, hypot, isfinite


def number(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError('Expected a finite affine/gradient value')
    return value


def matrix(value):
    if (not isinstance(value, list) or len(value) != 2
            or any(not isinstance(row, list) or len(row) != 3 for row in value)):
        raise ValueError('Expected a captured 2 by 3 matrix')
    return [[number(v) for v in row] for row in value]


def affine_css(value):
    (a, c, tx), (b, d, ty) = matrix(value)
    return 'matrix(' + ', '.join(f'{v:.12g}' for v in (a,b,c,d,tx,ty)) + ')'


def gradient_geometry(transform, size):
    (a,b,c), (d,e,f) = matrix(transform)
    width, height = (number(v) for v in size)
    determinant = a*e-b*d
    if width <= 0 or height <= 0 or determinant == 0:
        raise ValueError('Degenerate gradient geometry')
    # Figma maps normalized layer coordinates into the canonical gradient.
    # Invert (0, .5) and (1, .5), then convert to layer pixels.
    result = tuple(((e*(t-c)-b*(.5-f))/determinant*width,
                    (-d*(t-c)+a*(.5-f))/determinant*height) for t in (0,1))
    if any(not isfinite(v) for point in result for v in point):
        raise ValueError('Non-finite gradient geometry')
    axis = (result[1][0]-result[0][0], result[1][1]-result[0][1])
    across = (-b/determinant*width, a/determinant*height)
    dot = sum(x*y for x,y in zip(axis,across))
    if not isfinite(dot) or abs(dot) > 1e-6*hypot(*axis)*hypot(*across):
        raise ValueError('Skewed linear gradient is not supported')
    return result


def linear_gradient_css(paint, source, node_id):
    from .captured_content import paint_color
    if (paint.get('type') != 'GRADIENT_LINEAR' or not paint.get('visible',True)
            or paint.get('opacity',1) != 1 or paint.get('blendMode','NORMAL') != 'NORMAL'):
        raise ValueError('Unsupported captured linear gradient paint')
    size = [source.nodes[node_id]['properties'][k]['value'] for k in ('width','height')]
    start, end = gradient_geometry(paint['gradientTransform'], size)
    dx,dy=end[0]-start[0],end[1]-start[1]
    length=hypot(dx,dy)
    if not isfinite(length) or length == 0:
        raise ValueError('Degenerate linear gradient axis')
    ux,uy=dx/length,dy/length
    css_length=abs(ux)*size[0]+abs(uy)*size[1]
    offset=(start[0]-size[0]/2)*ux+(start[1]-size[1]/2)*uy+css_length/2
    angle=degrees(atan2(ux,-uy)) % 360
    stops=paint.get('gradientStops',[])
    if len(stops)<2:
        raise ValueError('Linear gradient needs at least two captured stops')
    result=[];previous=-1
    for stop in stops:
        position=number(stop['position'])
        if not previous <= position <= 1 or position < 0:
            raise ValueError('Unordered or invalid captured gradient stops')
        previous=position
        color=paint_color({'type':'SOLID','color':stop['color'],
                           'boundVariables':stop.get('boundVariables',{})},source,node_id)
        distance=offset+position*length
        if not isfinite(distance):
            raise ValueError('Non-finite linear gradient stop')
        result.append(f'{color} {distance:.12g}px')
    return f'linear-gradient({angle:.12g}deg, ' + ', '.join(result) + ')'
