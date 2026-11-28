"""Read planar ASCII DXF outlines without changing a Fusion document.

Curves remain analytic; sampled loops are only for boundary tests. Unsupported entities are rejected
as a whole, never silently dropped from a cutting tool.
"""
import math
from pathlib import Path
from lib.spec_clipping import polygon_area
from lib.analytic_curves import bulge_curve, reverse_curve, transform_curve, contours_bounds

TOLERANCE = 0.001  # Fusion centimetres: 0.01 mm
JOIN_TOLERANCE = 1e-6


def contains(point, loop):
    x, y = point
    inside = False
    for a, b in zip(loop, loop[1:] + loop[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:
            inside = not inside
    return inside


def regions(loops):
    """Even/odd fill: outlines cut, their children remain, grandchildren cut."""
    depths = [sum(contains(loop[0], other) for other in loops if other is not loop)
              for loop in loops]
    return [(loop, [other for j, other in enumerate(loops)
                    if depths[j] == depths[i] + 1 and contains(other[0], loop)])
            for i, loop in enumerate(loops) if depths[i] % 2 == 0]


def _arc(cx, cy, radius, start, sweep):
    if radius <= 0 or not all(math.isfinite(v) for v in (cx, cy, radius, start, sweep)):
        raise ValueError('DXF contains an invalid arc or circle.')
    step = min(math.pi/18, 2*math.acos(max(-1, 1-TOLERANCE/radius)))
    count = max(2, math.ceil(abs(sweep)/max(step, 1e-8)))
    count = 4*math.ceil(count/4)  # Preserve quadrant extrema on circles/semicircles.
    return [(cx + radius*math.cos(start+sweep*i/count),
             cy + radius*math.sin(start+sweep*i/count)) for i in range(count+1)]


def _bulge(a, b, bulge):
    if abs(bulge) < 1e-12:
        return [a, b]
    dx, dy = b[0]-a[0], b[1]-a[1]
    chord = math.hypot(dx, dy)
    if chord <= JOIN_TOLERANCE:
        raise ValueError('DXF contains a zero-length bulged segment.')
    cx = (a[0]+b[0])/2 - dy*(1-bulge*bulge)/(4*bulge)
    cy = (a[1]+b[1])/2 + dx*(1-bulge*bulge)/(4*bulge)
    points = _arc(cx, cy, chord*(1+bulge*bulge)/(4*abs(bulge)),
                  math.atan2(a[1]-cy, a[0]-cx), 4*math.atan(bulge))
    points[0], points[-1] = a, b
    return points


def _validate_loops(loops, checkpoint=None):
    # Reject crossings, touching contours and self intersections. These are
    # ambiguous as cut/keep islands, so do not guess the user's intent.
    from lib.spatial_index import BoundsIndex
    edges = [(a, b, li, i, len(loop)) for li, loop in enumerate(loops)
             for i, (a, b) in enumerate(zip(loop, loop[1:]+loop[:1]))]
    bounds = [(min(a[0], b[0])-JOIN_TOLERANCE, min(a[1], b[1])-JOIN_TOLERANCE,
               max(a[0], b[0])+JOIN_TOLERANCE, max(a[1], b[1])+JOIN_TOLERANCE)
              for a, b, *_ in edges]
    def orient(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    index = BoundsIndex(bounds)
    for i, (a, b, li, ei, n) in enumerate(edges):
        if checkpoint and i % 256 == 0:
            checkpoint('Validating DXF contours...', 70)
        for j in index.query(bounds[i]):
            if j <= i:
                continue
            c, d, lj, ej, _ = edges[j]
            if li == lj and ((ei-ej) % n in (1, n-1)):
                continue
            if (orient(a,b,c)*orient(a,b,d) <= 0 and
                    orient(c,d,a)*orient(c,d,b) <= 0):
                raise ValueError('DXF contours cross or touch. Separate overlapping contours before importing.')
    if any(abs(polygon_area(loop)) < 1e-10 for loop in loops):
        raise ValueError('DXF contains a zero-area contour.')


def read_dxf(path, checkpoint=None):
    source_name = Path(path).name
    raw = Path(path).read_bytes()
    if raw.startswith(b'AutoCAD Binary DXF'):
        raise ValueError('Export an ASCII DXF; binary DXF is not supported.')
    lines = raw.decode('utf-8-sig', errors='replace').splitlines()
    if len(lines) % 2:
        raise ValueError('Invalid DXF: incomplete group-code pair.')
    try:
        pairs = [(int(lines[i].strip()), lines[i+1].strip()) for i in range(0, len(lines), 2)]
    except ValueError as error:
        raise ValueError('Invalid ASCII DXF group codes.') from error
    units = 0
    for i, pair in enumerate(pairs[:-1]):
        if pair == (9, '$INSUNITS'):
            units = int(pairs[i+1][1])
    factors = {0: .1, 1: 2.54, 2: 30.48, 4: .1, 5: 1, 6: 100, 8: 2.54e-6,
               9: .00254, 10: 91.44, 11: 1e-8, 12: 1e-7, 13: .0001, 14: 10}
    if units not in factors:
        raise ValueError('Unsupported DXF units. Export in millimetres, centimetres or inches.')
    scale = factors[units]
    entities, section, current = [], '', None
    for i, (code, value) in enumerate(pairs):
        if code == 0 and value == 'SECTION':
            section = pairs[i+1][1]
            current = None
            continue
        if code == 0 and value == 'ENDSEC':
            section = ''
            current = None
            continue
        if section != 'ENTITIES':
            continue
        if code == 0:
            current = [value, []]
            entities.append(current)
        elif current is not None:
            current[1].append((code, value))
    paths, curve_paths, unsupported = [], [], set()
    i = 0
    while i < len(entities):
        kind, fields = entities[i]; i += 1
        if checkpoint:
            checkpoint('Reading DXF outlines...', 10)
        def num(code, default=0):
            return float(next((v for c, v in fields if c == code), default))
        if abs(num(210)) > 1e-9 or abs(num(220)) > 1e-9 or abs(num(230, 1)-1) > 1e-9:
            raise ValueError('DXF must contain XY-plane geometry with a +Z normal.')
        if any(c in (30, 31, 38, 39) and abs(float(v)) > 1e-9 for c, v in fields):
            raise ValueError('DXF must be flat at Z=0, without thickness.')
        if kind == 'LINE':
            a, b = (num(10)*scale, num(20)*scale), (num(11)*scale, num(21)*scale)
            paths.append([a, b])
            curve_paths.append([{'type': 'line', 'start': a, 'end': b}])
        elif kind in ('CIRCLE', 'ARC'):
            start = math.radians(num(50)) if kind == 'ARC' else 0
            sweep = (math.radians(num(51))-start) % (2*math.pi) if kind == 'ARC' else 2*math.pi
            cx, cy, radius = num(10)*scale, num(20)*scale, num(40)*scale
            points = _arc(cx, cy, radius, start, sweep)
            paths.append(points)
            curve = {'type': kind.lower(), 'center': [cx, cy], 'radius': radius}
            if kind == 'ARC':
                curve.update(start=points[0], sweep=sweep)
            curve_paths.append([curve])
        elif kind in ('LWPOLYLINE', 'POLYLINE'):
            flags = int(num(70)); closed = flags & 1
            if flags & (2|4|8|16|32|64):
                raise ValueError('Export fitted/3D polylines as plain 2D polylines.')
            vertices = []
            if kind == 'POLYLINE':
                while i < len(entities) and entities[i][0] == 'VERTEX':
                    vf = dict(entities[i][1]); i += 1
                    if abs(float(vf.get(30, 0))) > 1e-9:
                        raise ValueError('DXF vertices must lie at Z=0.')
                    vertices.append([float(vf.get(10, 0))*scale, float(vf.get(20, 0))*scale, float(vf.get(42, 0))])
                if i < len(entities) and entities[i][0] == 'SEQEND':
                    i += 1
            else:
                for code, value in fields:
                    if code == 10:
                        vertices.append([float(value)*scale, 0, 0])
                    elif code == 20 and vertices:
                        vertices[-1][1] = float(value)*scale
                    elif code == 42 and vertices:
                        vertices[-1][2] = float(value)
            if len(vertices) < 2:
                raise ValueError('DXF contains an empty polyline.')
            points, curves = [], []
            for j in range(len(vertices) if closed else len(vertices)-1):
                a, b = vertices[j], vertices[(j+1) % len(vertices)]
                points.extend(_bulge(tuple(a[:2]), tuple(b[:2]), a[2])[:-1])
                curves.append(bulge_curve(tuple(a[:2]), tuple(b[:2]), a[2]))
            points.append(tuple(vertices[0 if closed else -1][:2]))
            paths.append(points)
            curve_paths.append(curves)
        else:
            unsupported.add(kind)
    if unsupported:
        raise ValueError('Unsupported DXF entities: {}. Explode blocks/text and convert splines or ellipses to 2D polylines before exporting.'.format(', '.join(sorted(unsupported))))
    if not paths:
        raise ValueError('DXF has no cutting outlines in its ENTITIES section.')
    if any(not all(math.isfinite(v) for v in p) for path in paths for p in path):
        raise ValueError('DXF contains non-finite coordinates.')
    loops, contours = [], []
    near = lambda a, b: math.dist(a, b) <= JOIN_TOLERANCE
    while paths:
        if checkpoint:
            checkpoint('Joining DXF outlines...', 40)
        chain = paths.pop()
        curves = curve_paths.pop()
        while not near(chain[0], chain[-1]):
            matches = [(j, reverse) for j, path in enumerate(paths)
                       for reverse, p in ((False, path[0]), (True, path[-1])) if near(chain[-1], p)]
            if len(matches) != 1:
                raise ValueError('DXF has open or branching outlines. Join all endpoints into closed, non-touching contours.')
            j, reverse = matches[0]
            path = paths.pop(j)
            joined_curves = curve_paths.pop(j)
            if reverse:
                path.reverse()
                joined_curves = [reverse_curve(curve) for curve in reversed(joined_curves)]
            curves.extend(joined_curves)
            chain.extend(path[1:])
        loop = []
        for p in chain[:-1]:
            if not loop or not near(p, loop[-1]):
                loop.append(p)
        if len(loop) < 3:
            raise ValueError('DXF has a degenerate closed contour.')
        loops.append(loop)
        contours.append(curves)
    _validate_loops(loops, checkpoint)
    bounds = contours_bounds(contours)
    width, height = bounds[2]-bounds[0], bounds[3]-bounds[1]
    if min(width, height) <= JOIN_TOLERANCE:
        raise ValueError('DXF outline has no usable width or height.')
    cx, cy = (bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2
    return {'version': 2, 'loops': [[[x-cx, y-cy] for x, y in loop] for loop in loops],
            'contours': [[transform_curve(curve, offset=(-cx, -cy)) for curve in contour]
                         for contour in contours],
            'width': width, 'height': height, 'unitless': units == 0,
            'source': source_name}
