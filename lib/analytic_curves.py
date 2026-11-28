"""Exact planar line/arc/circle data shared by DXF, sketch and SVG output."""
import math


def endpoint(curve):
    if curve['type'] == 'line':
        return curve['end']
    if curve['type'] == 'circle':
        return (curve['center'][0]+curve['radius'], curve['center'][1])
    cx, cy = curve['center']
    x, y = curve['start'][0]-cx, curve['start'][1]-cy
    c, s = math.cos(curve['sweep']), math.sin(curve['sweep'])
    return (cx+x*c-y*s, cy+x*s+y*c)


def reverse_curve(curve):
    result = dict(curve)
    if curve['type'] == 'line':
        result['start'], result['end'] = curve['end'], curve['start']
    elif curve['type'] == 'arc':
        result['start'], result['sweep'] = endpoint(curve), -curve['sweep']
    return result


def transform_curve(curve, scale=1, angle=0, offset=(0, 0)):
    result = dict(curve)
    c, s = math.cos(angle)*scale, math.sin(angle)*scale
    for key in ('start', 'end', 'center'):
        if key in curve:
            x, y = curve[key]
            result[key] = [offset[0]+x*c-y*s, offset[1]+x*s+y*c]
    if 'radius' in curve:
        result['radius'] = curve['radius']*scale
    return result


def contour_area(contour):
    area = 0
    for curve in contour:
        if curve['type'] == 'circle':
            area += math.pi*curve['radius']**2
            continue
        a, b = curve['start'], endpoint(curve)
        area += (a[0]*b[1]-a[1]*b[0])/2
        if curve['type'] == 'arc':
            theta = curve['sweep']
            area += curve['radius']**2*(theta-math.sin(theta))/2
    return abs(area)


def curve_bounds(curve):
    if curve['type'] == 'line':
        points = [curve['start'], curve['end']]
    else:
        cx, cy = curve['center']; r = curve['radius']
        if curve['type'] == 'circle':
            return (cx-r, cy-r, cx+r, cy+r)
        start = math.atan2(curve['start'][1]-cy, curve['start'][0]-cx)
        sweep = curve['sweep']
        points = [curve['start'], endpoint(curve)]
        for angle in (0, math.pi/2, math.pi, 3*math.pi/2):
            travel = ((angle-start) if sweep >= 0 else (start-angle)) % (2*math.pi)
            if travel <= abs(sweep)+1e-12:
                points.append((cx+r*math.cos(angle), cy+r*math.sin(angle)))
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def contours_bounds(contours):
    boxes = [curve_bounds(curve) for contour in contours for curve in contour]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def bulge_curve(a, b, bulge):
    if abs(bulge) < 1e-12:
        return {'type': 'line', 'start': a, 'end': b}
    dx, dy = b[0]-a[0], b[1]-a[1]
    chord = math.hypot(dx, dy)
    if chord <= 1e-6:
        raise ValueError('DXF contains a zero-length bulged segment.')
    return {'type': 'arc', 'start': a,
            'center': [(a[0]+b[0])/2-dy*(1-bulge*bulge)/(4*bulge),
                       (a[1]+b[1])/2+dx*(1-bulge*bulge)/(4*bulge)],
            'radius': chord*(1+bulge*bulge)/(4*abs(bulge)),
            'sweep': 4*math.atan(bulge)}
