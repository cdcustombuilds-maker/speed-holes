"""Native planar cutter contours, tangent corner fillets and clearance measurements."""
import math

from lib.analytic_curves import contour_area, contours_bounds, curve_bounds, endpoint
from lib.spatial_index import BoundsIndex


TOL = 1e-7  # cm


def line(a, b):
    return {'type': 'line', 'start': a, 'end': b}


def arc(center, start, radius, sweep):
    return {'type': 'arc', 'center': center, 'start': start, 'radius': radius, 'sweep': sweep}


def unit(a, b):
    length = math.dist(a, b)
    if length <= TOL:
        raise ValueError('A cutter edge is too short for a fillet.')
    return ((b[0]-a[0])/length, (b[1]-a[1])/length)


def offset(p, vector, distance):
    return (p[0]+vector[0]*distance, p[1]+vector[1]*distance)


def corner(a, b, c, radius):
    incoming, outgoing = unit(a, b), unit(b, c)
    turn = math.atan2(incoming[0]*outgoing[1]-incoming[1]*outgoing[0],
                      incoming[0]*outgoing[0]+incoming[1]*outgoing[1])
    trim = radius*math.tan(abs(turn)/2)
    start, end = offset(b, incoming, -trim), offset(b, outgoing, trim)
    normal = (-incoming[1], incoming[0])
    center = offset(start, normal, math.copysign(radius, turn))
    return start, end, arc(center, start, radius, turn), trim


def polygon_contour(points, radius=0):
    if not radius:
        return [line(p, points[(i+1) % len(points)]) for i, p in enumerate(points)]
    corners = [corner(points[i-1], p, points[(i+1) % len(points)], radius)
               for i, p in enumerate(points)]
    contour = []
    for i, (start, end, fillet, trim) in enumerate(corners):
        remaining = math.dist(points[i-1], points[i])-corners[i-1][3]-trim
        if remaining < -TOL:
            raise ValueError('Fillet radius is too large for the cutter dimensions.')
        if remaining > TOL:
            contour.append(line(corners[i-1][1], start))
        contour.append(fillet)
    return contour


def sampled_contour(contour, tolerance=0.001):
    points = []
    for curve in contour:
        if curve['type'] == 'line':
            points.append(curve['start'])
            continue
        cx, cy = curve['center']
        radius = curve['radius']
        start = start_angle(curve)
        sweep = curve.get('sweep', math.tau)
        step = min(math.pi/12, 2*math.acos(max(-1, 1-tolerance/radius)))
        count = max(1, math.ceil(abs(sweep)/step))
        for i in range(count):
            angle = start+sweep*i/count
            points.append((cx+radius*math.cos(angle), cy+radius*math.sin(angle)))
    return points


def curved_spec(contour):
    return {'type': 'curves', 'contours': [contour], 'area': contour_area(contour),
            'points': sampled_contour(contour)}


def emit_polygon(frame, params, points):
    radius = params.get('fillet_radius', 0)
    spec = curved_spec(polygon_contour(points, radius)) if radius else {'type': 'polygon', 'points': points}
    return frame.emit(spec, spec['points'])


def spec_contours(spec, tip_radius=0):
    kind = spec['type']
    if kind == 'curves':
        return spec['contours']
    if kind == 'polygon':
        return [polygon_contour(loop) for loop in [spec['points'], *spec.get('holes', [])]]
    center = spec['center']
    if kind == 'circle':
        return [[{'type': 'circle', 'center': center, 'radius': spec['radius']}]]
    angle = spec['angle']
    axis = (math.cos(angle), math.sin(angle))
    side = (-axis[1], axis[0])
    if kind == 'slot':
        r = spec['width']/2
        half = spec['length']/2-r
        left, right = offset(center, axis, -half), offset(center, axis, half)
        lt, rt = offset(left, side, r), offset(right, side, r)
        lb, rb = offset(left, side, -r), offset(right, side, -r)
        return [[line(lt, rt), arc(right, rt, r, -math.pi),
                 line(rb, lb), arc(left, lb, r, -math.pi)]]
    if kind == 'rounded_rect':
        w, h = spec['width']/2, spec['height']/2
        corners = [offset(offset(center, axis, x), side, y)
                   for x, y in ((-w,-h), (w,-h), (w,h), (-w,h))]
        return [polygon_contour(corners, spec['radius'])]
    if kind != 'teardrop':
        raise ValueError('Unknown cutter shape: '+kind)
    r = spec['radius']
    d = spec['length']-r
    phi = math.acos(r/d)
    top, bottom = [offset(center, (math.cos(a), math.sin(a)), r)
                   for a in (angle+phi, angle-phi)]
    apex = offset(center, axis, d)
    contour = [arc(center, top, r, math.tau-2*phi)]
    if tip_radius:
        start, end, fillet, trim = corner(bottom, apex, top, tip_radius)
        if trim >= math.dist(bottom, apex)-TOL:
            raise ValueError('Tip fillet radius must be smaller than the teardrop base radius.')
        contour.extend([line(bottom, start), fillet, line(end, top)])
    else:
        contour.extend([line(bottom, apex), line(apex, top)])
    return [contour]


def start_angle(curve):
    if curve['type'] == 'circle':
        return 0.
    p, c = curve['start'], curve['center']
    return math.atan2(p[1]-c[1], p[0]-c[0])


def on_arc(curve, p):
    if curve['type'] == 'circle':
        return True
    c = curve['center']
    delta = math.atan2(p[1]-c[1], p[0]-c[0])-start_angle(curve)
    travel = (delta if curve['sweep'] > 0 else -delta) % math.tau
    return travel <= abs(curve['sweep'])+1e-10 or travel >= math.tau-1e-10


def closest_on_line(p, curve):
    a, b = curve['start'], curve['end']
    dx, dy = b[0]-a[0], b[1]-a[1]
    size = dx*dx+dy*dy
    t = max(0, min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/size)) if size else 0
    return (a[0]+t*dx, a[1]+t*dy)


def ends(curve):
    return [] if curve['type'] == 'circle' else [curve['start'], endpoint(curve)]


def point_gap(p, curve):
    if curve['type'] == 'line':
        return math.dist(p, closest_on_line(p, curve))
    if on_arc(curve, p):
        return abs(math.dist(p, curve['center'])-curve['radius'])
    return min(math.dist(p, end) for end in ends(curve))


def curve_gap(a, b):
    """Minimum distance between finite lines, directed arcs or circles."""
    if b['type'] == 'line' and a['type'] != 'line':
        return curve_gap(b, a)
    candidates = [point_gap(p, b) for p in ends(a)] + [point_gap(p, a) for p in ends(b)]
    if a['type'] == b['type'] == 'line':
        p, q = a['start'], b['start']
        dx, dy = a['end'][0]-p[0], a['end'][1]-p[1]
        ex, ey = b['end'][0]-q[0], b['end'][1]-q[1]
        det = dx*ey-dy*ex
        if det:
            x, y = q[0]-p[0], q[1]-p[1]
            if 0 <= (x*ey-y*ex)/det <= 1 and 0 <= (x*dy-y*dx)/det <= 1:
                return 0.
    elif a['type'] == 'line':
        p, q = a['start'], a['end']
        axis = unit(p, q)
        c, r = b['center'], b['radius']
        along = (c[0]-p[0])*axis[0]+(c[1]-p[1])*axis[1]
        foot = offset(p, axis, along)
        height = math.dist(foot, c)
        length = math.dist(p, q)
        if height <= r:
            delta = math.sqrt(max(0, r*r-height*height))
            for t in (along-delta, along+delta):
                if 0 <= t <= length and on_arc(b, offset(p, axis, t)):
                    return 0.
        for sign in (-1, 1):
            tangent = offset(c, (-axis[1], axis[0]), sign*r)
            if on_arc(b, tangent):
                candidates.append(point_gap(tangent, a))
    else:
        p, q, r, s = a['center'], b['center'], a['radius'], b['radius']
        d = math.dist(p, q)
        if a['type'] == b['type'] == 'circle':
            return max(0., d-r-s, abs(r-s)-d)
        if d > TOL:
            axis = unit(p, q)
            if abs(r-s) <= d <= r+s:
                t = (r*r-s*s+d*d)/(2*d)
                h = math.sqrt(max(0, r*r-t*t))
                for sign in (-1, 1):
                    hit = offset(offset(p, axis, t), (-axis[1], axis[0]), sign*h)
                    if on_arc(a, hit) and on_arc(b, hit):
                        return 0.
            for sign in (-1, 1):
                extremum = offset(p, axis, sign*r)
                if on_arc(a, extremum):
                    candidates.append(point_gap(extremum, b))
    return min(candidates)


def segment_contacts(edge, curve):
    """Parameters on a mask segment where it meets the cutter curve."""
    a, b = edge['start'], edge['end']
    dx, dy = b[0]-a[0], b[1]-a[1]
    size = dx*dx+dy*dy
    if curve['type'] == 'line':
        c, d = curve['start'], curve['end']
        ex, ey = d[0]-c[0], d[1]-c[1]
        x, y = c[0]-a[0], c[1]-a[1]
        det = dx*ey-dy*ex
        if abs(det) > 1e-12*math.sqrt(size)*math.hypot(ex, ey):
            t, u = (x*ey-y*ex)/det, (x*dy-y*dx)/det
            return [t] if 0 <= t <= 1 and 0 <= u <= 1 else []
        if abs(x*dy-y*dx) > TOL*math.sqrt(size):
            return []
        ts = sorted(((x*dx+y*dy)/size, ((d[0]-a[0])*dx+(d[1]-a[1])*dy)/size))
        return [max(0,ts[0]), min(1,ts[1])] if ts[0] <= 1 and ts[1] >= 0 else []
    cx, cy = curve['center']
    t = ((cx-a[0])*dx+(cy-a[1])*dy)/size
    foot = (a[0]+t*dx, a[1]+t*dy)
    square = curve['radius']**2 - ((foot[0]-cx)**2+(foot[1]-cy)**2)
    if square < -TOL*TOL:
        return []
    half = math.sqrt(max(0, square)/size)
    return [u for u in (t-half,t+half)
            if 0 <= u <= 1 and on_arc(curve, (a[0]+u*dx,a[1]+u*dy))]


def box_gap(a, b):
    return math.hypot(max(0, a[0]-b[2], b[0]-a[2]), max(0, a[1]-b[3], b[1]-a[3]))


class Outline:
    def __init__(self, contours):
        self.contours = contours
        self.bounds = contours_bounds(contours)
        self.curves = [(curve, curve_bounds(curve)) for loop in contours for curve in loop]

    def contains(self, p):
        """Even-odd ray crossing, splitting arcs at their vertical extrema."""
        x, y = p
        crossings = 0
        for curve, box in self.curves:
            if box[2] < x or not box[1] <= y < box[3]:
                continue
            if curve['type'] == 'line':
                a, b = curve['start'], curve['end']
                if (a[1] > y) != (b[1] > y):
                    crossings += x < a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1])
                continue
            cx, cy = curve['center']
            r = curve['radius']
            begin = start_angle(curve)
            finish = begin+curve.get('sweep', math.tau)
            lo, hi = sorted((begin, finish))
            angles = [lo] + [math.pi/2+k*math.pi for k in range(-4, 5)
                             if lo < math.pi/2+k*math.pi < hi] + [hi]
            for a, b in zip(angles, angles[1:]):
                ya, yb = cy+r*math.sin(a), cy+r*math.sin(b)
                if (ya > y) != (yb > y):
                    dx = math.sqrt(max(0, r*r-(y-cy)**2))
                    crossings += x < cx+math.copysign(dx, math.cos((a+b)/2))
        return bool(crossings % 2)

    def sample_point(self):
        curve = self.curves[0][0]
        return curve.get('start') or endpoint(curve)

    def interior_point(self):
        # Used when a cutter touches a boundary and its first vertex may lie
        # on either side of the even-odd ray convention.
        for curve in self.contours[0]:
            if curve['type'] == 'line':
                a, b = curve['start'], curve['end']
                middle = ((a[0]+b[0])/2, (a[1]+b[1])/2)
                dx, dy = unit(a,b)
                normal = (-dy,dx)
            else:
                angle = start_angle(curve)+curve.get('sweep', math.tau)/2
                normal = (math.cos(angle), math.sin(angle))
                middle = offset(curve['center'], normal, curve['radius'])
            for direction in (1, -1):
                point = offset(middle, normal, direction*4*TOL)
                if self.contains(point):
                    return point
        raise ValueError('An opening is too narrow to classify at modelling tolerance.')

    def gap(self, other, limit=math.inf):
        # Enclosed cutters overlap unless the smaller one sits in a retained island.
        overlapping_boxes = box_gap(self.bounds, other.bounds) == 0
        if overlapping_boxes and (self.contains(other.sample_point()) or other.contains(self.sample_point())):
            return 0.
        best = limit
        for a, abox in self.curves:
            for b, bbox in other.curves:
                if box_gap(abox, bbox) < best:
                    best = min(best, curve_gap(a, b))
                    if best <= TOL:
                        return 0.
        return best


def minimum_web(outlines, progress=None):
    if len(outlines) < 2:
        return None
    index = BoundsIndex([shape.bounds for shape in outlines])
    best = outlines[0].gap(outlines[1])
    for i, shape in enumerate(outlines):
        if best <= TOL:
            return 0.
        if progress and i % 50 == 0:
            progress('Measuring minimum web...', 22)
        x, y, u, v = shape.bounds
        for j in index.query((x-best, y-best, u+best, v+best)):
            if j > i and box_gap(shape.bounds, outlines[j].bounds) < best:
                best = shape.gap(outlines[j], best)
    return best
