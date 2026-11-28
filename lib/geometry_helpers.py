"""Unit-agnostic 2D geometry helpers for sketch pattern generation."""

import math

import adsk.core
import adsk.fusion
from lib.spatial_index import BoundsIndex

from lib.spec_clipping import (  # noqa: F401  (re-exported for existing importers)
    point_in_bounds,
    polygon_area,
    regular_polygon_points,
    rotated_grid_extents,
)


def model_bounding_box_in_sketch(bounding_box, sketch):
    """Transform all eight model-space box corners and return sketch XY bounds."""
    minimum = bounding_box.minPoint
    maximum = bounding_box.maxPoint
    xs = []
    ys = []
    for x in (minimum.x, maximum.x):
        for y in (minimum.y, maximum.y):
            for z in (minimum.z, maximum.z):
                point = sketch.modelToSketchSpace(adsk.core.Point3D.create(x, y, z))
                xs.append(point.x)
                ys.append(point.y)
    return min(xs), min(ys), max(xs), max(ys)


def model_bounding_boxes_in_sketch(bounding_boxes, sketch):
    """Return the union of several model-space boxes in sketch coordinates."""
    bounds = [model_bounding_box_in_sketch(box, sketch) for box in bounding_boxes]
    if not bounds:
        raise ValueError('At least one bounding box is required.')
    return (
        min(item[0] for item in bounds),
        min(item[1] for item in bounds),
        max(item[2] for item in bounds),
        max(item[3] for item in bounds),
    )


def inset_bounds(bounds, amount):
    return (
        bounds[0] + amount,
        bounds[1] + amount,
        bounds[2] - amount,
        bounds[3] - amount,
    )


def bounds_contains_point(bounds, point, tolerance=1.0e-7):
    return point_in_bounds(point, bounds, tolerance)


def expand_bounds(bounds, amount):
    return (
        bounds[0] - amount,
        bounds[1] - amount,
        bounds[2] + amount,
        bounds[3] + amount,
    )


def polygon_bounds(points):
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )


def offset_polygon(points, amount):
    if abs(amount) <= 1.0e-9 or len(points) < 3:
        return list(points)

    area = polygon_area(points)
    if abs(area) <= 1.0e-9:
        return []
    orientation = 1.0 if area > 0 else -1.0

    def unit(vector):
        length = math.hypot(vector[0], vector[1])
        if length <= 1.0e-9:
            return (0.0, 0.0)
        return (vector[0] / length, vector[1] / length)

    def inward_normal(edge):
        direction = unit(edge)
        if orientation > 0:
            return (-direction[1], direction[0])
        return (direction[1], -direction[0])

    def line_intersection(point, direction, other_point, other_direction):
        cross = direction[0] * other_direction[1] - direction[1] * other_direction[0]
        if abs(cross) <= 1.0e-9:
            return None
        delta = (other_point[0] - point[0], other_point[1] - point[1])
        ratio = (delta[0] * other_direction[1] - delta[1] * other_direction[0]) / cross
        return (point[0] + direction[0] * ratio, point[1] + direction[1] * ratio)

    offset = []
    count = len(points)
    for index, current in enumerate(points):
        previous = points[index - 1]
        following = points[(index + 1) % count]
        previous_direction = unit((current[0] - previous[0], current[1] - previous[1]))
        next_direction = unit((following[0] - current[0], following[1] - current[1]))
        previous_normal = inward_normal(previous_direction)
        next_normal = inward_normal(next_direction)
        previous_point = (
            current[0] + previous_normal[0] * amount,
            current[1] + previous_normal[1] * amount,
        )
        next_point = (
            current[0] + next_normal[0] * amount,
            current[1] + next_normal[1] * amount,
        )
        intersection = line_intersection(
            previous_point,
            previous_direction,
            next_point,
            next_direction,
        )
        if intersection:
            offset.append(intersection)
        else:
            offset.append((
                current[0] + (previous_normal[0] + next_normal[0]) * amount * 0.5,
                current[1] + (previous_normal[1] + next_normal[1]) * amount * 0.5,
            ))
    return offset


def offset_polygon_by_area(points, amount, expand=False):
    """Offset a polygon and choose the result by area change.

    Face loop orientation is not fully consistent across native/imported
    geometry. Choosing the smaller or larger absolute area keeps external and
    internal borders predictable without depending on loop winding.
    """
    if amount <= 0 or len(points) < 3:
        return list(points)
    candidates = [
        offset_polygon(points, amount),
        offset_polygon(points, -amount),
    ]
    candidates = [candidate for candidate in candidates if len(candidate) >= 3]
    if not candidates:
        return []
    key = lambda candidate: abs(polygon_area(candidate))
    return max(candidates, key=key) if expand else min(candidates, key=key)


def buffer_polygon_outward(points, distance, circle_sides=16):
    """Build a robust outward polygon buffer from a union of edge capsules.

    Unlike intersecting miter-offset lines, this construction stays simple at
    concave corners and narrow necks. Circumscribed vertex circles make the
    sampled buffer conservative, so it never leaves a gap smaller than the
    requested keep-out distance. Returned loops are oriented by union winding.
    """
    if len(points) < 3:
        return []
    if distance <= 1.0e-9:
        return merge_overlapping_polygons([points])

    pieces = [list(points), *clearance_pieces(points, distance, True, circle_sides)]
    loops = merge_overlapping_polygons(pieces)
    if not loops:
        raise ValueError('Fusion could not construct a closed internal border offset.')
    outer_loops = [loop for loop in loops if polygon_area(loop) > 0]
    inner_loops = [loop for loop in loops if polygon_area(loop) < 0]
    for piece in pieces[1:]:
        center = tuple(sum(p[axis] for p in piece)/len(piece) for axis in (0, 1))
        if (not any(point_in_polygon(center, loop) for loop in outer_loops)
                or any(point_in_polygon(center, loop) for loop in inner_loops)):
            raise ValueError('Fusion could not preserve all parts of an internal border offset.')
    return loops


def clearance_pieces(points, distance, closed=False, circle_sides=32):
    """Conservative round-ended buffer around a point, polyline or closed boundary."""
    if distance <= 0:
        return []
    sides = max(8, int(circle_sides))
    circle_radius = distance / math.cos(math.pi / sides)
    pieces = []
    # Only end caps require complete discs. At a turn the adjacent strips
    # already cover the inside corner, leaving a single round sector outside.
    for i, (x, y) in enumerate(points):
        if not closed and i in (0, len(points)-1):
            pieces.append([(x+circle_radius*math.cos(math.tau*j/sides),
                            y+circle_radius*math.sin(math.tau*j/sides)) for j in range(sides)])
            continue
        prev, after = points[i-1], points[(i+1) % len(points)]
        a = math.atan2(y-prev[1], x-prev[0])
        b = math.atan2(after[1]-y, after[0]-x)
        turn = math.atan2(math.sin(b-a), math.cos(b-a))
        if abs(turn) < 1e-8:
            continue
        start = a-math.copysign(math.pi/2, turn)
        count = max(1, math.ceil(abs(turn)*sides/math.tau))
        step = turn/count
        # Tangent intersections circumscribe the arc, retaining the requested
        # clearance without faceting a large disc around every sampled vertex.
        tangent_radius = distance/math.cos(step/2)
        sector = [(x,y), (x+distance*math.cos(start), y+distance*math.sin(start))]
        for j in range(count):
            angle = start+(j+.5)*step
            sector.append((x+tangent_radius*math.cos(angle), y+tangent_radius*math.sin(angle)))
        end = start+turn
        sector.append((x+distance*math.cos(end), y+distance*math.sin(end)))
        pieces.append(sector)
    for start, end in zip(points, points[1:] + (points[:1] if closed else [])):
        dx, dy = end[0]-start[0], end[1]-start[1]
        length = math.hypot(dx, dy)
        if length > 1e-9:
            nx, ny = -dy*distance/length, dx*distance/length
            pieces.append([(start[0]+nx, start[1]+ny), (end[0]+nx, end[1]+ny),
                           (end[0]-nx, end[1]-ny), (start[0]-nx, start[1]-ny)])
    return pieces


def merge_overlapping_polygons(polygons, tolerance=1.0e-7, contains=None, checkpoint=None):
    """Return oriented boundary loops of a union of overlapping polygons.

    Inputs are sampled boundary loops, so a small arrangement-based union is
    sufficient here and avoids requiring third-party packages in Fusion's
    embedded Python. Edges are split at crossings; sub-edges are kept only
    when the union interior lies to their left. Outer loops are CCW and
    enclosed gaps are clockwise.

    The routine is intended for simple polygon loops such as face boundaries
    and the convex pieces created by :func:`buffer_polygon_outward`. Degenerate
    loops are discarded. Self-crossing input loops are rejected because their
    intended fill rule is ambiguous and silently accepting one can lose area.
    """
    def clean(loop, normalize=True):
        result = []
        for point in loop:
            point = (float(point[0]), float(point[1]))
            if not result or math.hypot(point[0] - result[-1][0], point[1] - result[-1][1]) > tolerance:
                result.append(point)
        if len(result) > 1 and math.hypot(
            result[0][0] - result[-1][0], result[0][1] - result[-1][1]
        ) <= tolerance:
            result.pop()
        if len(result) < 3:
            return []
        anchor = result[0]
        has_area = any(
            abs(
                (result[first][0] - anchor[0]) * (result[second][1] - anchor[1])
                - (result[first][1] - anchor[1]) * (result[second][0] - anchor[0])
            ) > tolerance * tolerance
            for first in range(1, len(result) - 1)
            for second in range(first + 1, len(result))
        )
        if not has_area:
            return []
        if normalize and polygon_area(result) < 0:
            result.reverse()
        return result

    def segments_intersect(a, b, c, d):
        def orient(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

        def on_segment(p, q, r):
            return (
                min(p[0], r[0]) - tolerance <= q[0] <= max(p[0], r[0]) + tolerance
                and min(p[1], r[1]) - tolerance <= q[1] <= max(p[1], r[1]) + tolerance
            )

        first = orient(a, b, c)
        second = orient(a, b, d)
        third = orient(c, d, a)
        fourth = orient(c, d, b)
        if ((first > tolerance and second < -tolerance)
                or (first < -tolerance and second > tolerance)) and (
                (third > tolerance and fourth < -tolerance)
                or (third < -tolerance and fourth > tolerance)):
            return True
        return (
            abs(first) <= tolerance and on_segment(a, c, b)
            or abs(second) <= tolerance and on_segment(a, d, b)
            or abs(third) <= tolerance and on_segment(c, a, d)
            or abs(fourth) <= tolerance and on_segment(c, b, d)
        )

    rings = []
    for loop in polygons:
        ring = clean(loop)
        if not ring:
            continue
        ring_edges = []
        for index, start in enumerate(ring):
            end = ring[(index + 1) % len(ring)]
            ring_edges.append({
                'index': index,
                'a': start,
                'b': end,
                'bounds': (
                    min(start[0], end[0]), min(start[1], end[1]),
                    max(start[0], end[0]), max(start[1], end[1]),
                ),
            })
        active_ring_edges = []
        for edge in sorted(ring_edges, key=lambda item: item['bounds'][0]):
            bounds = edge['bounds']
            active_ring_edges = [
                other for other in active_ring_edges
                if other['bounds'][2] >= bounds[0] - tolerance
            ]
            for other in active_ring_edges:
                if (
                    other['bounds'][1] > bounds[3] + tolerance
                    or other['bounds'][3] < bounds[1] - tolerance
                ):
                    continue
                edge_gap = abs(edge['index'] - other['index'])
                if edge_gap == 1 or edge_gap == len(ring) - 1:
                    continue
                if segments_intersect(edge['a'], edge['b'], other['a'], other['b']):
                    raise ValueError(
                        'An internal boundary self-intersects and cannot be safely joined.'
                    )
            active_ring_edges.append(edge)
        rings.append(ring)
    if not rings:
        return rings

    all_x = [point[0] for ring in rings for point in ring]
    all_y = [point[1] for ring in rings for point in ring]
    scale = max(max(all_x) - min(all_x), max(all_y) - min(all_y), 1.0)
    epsilon = max(tolerance * 4.0, scale * 1.0e-8)
    snap = max(tolerance * 4.0, scale * 1.0e-9)

    edges = []
    for ring_index, ring in enumerate(rings):
        for index, start in enumerate(ring):
            end = ring[(index + 1) % len(ring)]
            edges.append({
                'ring': ring_index,
                'index': index,
                'ring_size': len(ring),
                'a': start,
                'b': end,
                'bounds': (
                    min(start[0], end[0]), min(start[1], end[1]),
                    max(start[0], end[0]), max(start[1], end[1]),
                ),
                'cuts': [0.0, 1.0],
            })

    def cross(ax, ay, bx, by):
        return ax * by - ay * bx

    def add_cut(edge, t):
        if -1.0e-9 <= t <= 1.0 + 1.0e-9:
            edge['cuts'].append(max(0.0, min(1.0, t)))

    # Pairwise segment intersection. Include collinear endpoints so shared
    # edges are split into matching pieces before classifying them.
    sorted_edges = sorted(edges, key=lambda edge: edge['bounds'][0])
    active_edges = []
    for i, first in enumerate(sorted_edges):
        if checkpoint and i % 256 == 0:
            checkpoint()
        first_min_x = first['bounds'][0]
        # Sweep left-to-right and discard edges that can no longer overlap.
        # This avoids repeatedly copying the entire suffix of the edge list,
        # which made curved lettering offsets grow quadratically in memory.
        active_edges = [
            edge for edge in active_edges
            if edge['bounds'][2] >= first_min_x - tolerance
        ]
        p = first['a']
        rx, ry = first['b'][0] - p[0], first['b'][1] - p[1]
        rr = rx * rx + ry * ry
        if rr <= tolerance * tolerance:
            active_edges.append(first)
            continue
        for second in active_edges:
            if (
                second['bounds'][1] > first['bounds'][3] + tolerance
                or second['bounds'][3] < first['bounds'][1] - tolerance
            ):
                continue
            if first['ring'] == second['ring']:
                distance = abs(first['index'] - second['index'])
                if distance <= 1 or distance == first['ring_size'] - 1:
                    continue
            q = second['a']
            sx, sy = second['b'][0] - q[0], second['b'][1] - q[1]
            ss = sx * sx + sy * sy
            if ss <= tolerance * tolerance:
                continue
            qpx, qpy = q[0] - p[0], q[1] - p[1]
            denominator = cross(rx, ry, sx, sy)
            # Parallelism is angular, not a fixed model-length threshold.
            # The old max(..., 1 cm) classified short crossing segments as
            # parallel when otherwise identical geometry was scaled down.
            if abs(denominator) > 1.0e-12 * math.sqrt(rr * ss):
                t = cross(qpx, qpy, sx, sy) / denominator
                u = cross(qpx, qpy, rx, ry) / denominator
                if -1.0e-9 <= t <= 1.0 + 1.0e-9 and -1.0e-9 <= u <= 1.0 + 1.0e-9:
                    add_cut(first, t)
                    add_cut(second, u)
            elif abs(cross(qpx, qpy, rx, ry)) <= tolerance * math.sqrt(rr):
                add_cut(first, ((q[0] - p[0]) * rx + (q[1] - p[1]) * ry) / rr)
                add_cut(first, ((second['b'][0] - p[0]) * rx + (second['b'][1] - p[1]) * ry) / rr)
                add_cut(second, ((p[0] - q[0]) * sx + (p[1] - q[1]) * sy) / ss)
                add_cut(second, ((first['b'][0] - q[0]) * sx + (first['b'][1] - q[1]) * sy) / ss)
        active_edges.append(first)

    ring_index = BoundsIndex([polygon_bounds(ring) for ring in rings])
    edge_index = BoundsIndex([edge['bounds'] for edge in edges])
    numeric_floor = max(math.ulp(max(abs(x) for x in all_x + all_y)), math.ulp(scale)) * 16

    def covered(point):
        return any(point_in_polygon(point, rings[i]) for i in ring_index.at_point(point))

    # Match geometrically coincident vertices across neighbouring cells. Rounding
    # each endpoint independently can put two evaluations of the same crossing
    # on opposite sides of a cell boundary, leaving an open chain one cell wide.
    vertex_buckets = {}

    def canonical_point(point):
        bucket = (math.floor(point[0] / snap), math.floor(point[1] / snap))
        nearby = []
        for x in range(bucket[0] - 1, bucket[0] + 2):
            for y in range(bucket[1] - 1, bucket[1] + 2):
                for candidate in vertex_buckets.get((x, y), ()):
                    distance = math.hypot(point[0] - candidate[0], point[1] - candidate[1])
                    if distance <= snap:
                        nearby.append((distance, candidate))
        if nearby:
            return min(nearby)[1]
        vertex_buckets.setdefault(bucket, []).append(point)
        return point

    kept = {}
    inside = contains or covered
    for i, edge in enumerate(edges):
        if checkpoint and i % 256 == 0:
            checkpoint()
        a, b = edge['a'], edge['b']
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length <= tolerance:
            continue
        cuts = sorted(edge['cuts'])
        unique = []
        for value in cuts:
            if not unique or value - unique[-1] > 1.0e-9:
                unique.append(value)
        for low, high in zip(unique, unique[1:]):
            if high - low <= 1.0e-9:
                continue
            start = (a[0] + dx * low, a[1] + dy * low)
            end = (a[0] + dx * high, a[1] + dy * high)
            middle = ((start[0] + end[0]) * 0.5, (start[1] + end[1]) * 0.5)
            # Side probes must stay inside the local arrangement cell. A fixed
            # offset jumps across narrow wedges and drops a genuine boundary
            # segment, particularly in small/rotated lettering. Limit the probe
            # by nearby non-coincident edges, not by enlarging the join tolerance.
            probe = min(epsilon, length * (high - low) * .01)
            near_box = (middle[0]-epsilon, middle[1]-epsilon,
                        middle[0]+epsilon, middle[1]+epsilon)
            for candidate_index in edge_index.query(near_box):
                candidate = edges[candidate_index]
                distance = distance_to_segment(middle, candidate['a'], candidate['b'])
                if distance > numeric_floor:
                    probe = min(probe, distance * .25)
            probe = max(probe, numeric_floor)
            normal = (-dy / length * probe, dx / length * probe)
            left = (middle[0] + normal[0], middle[1] + normal[1])
            right = (middle[0] - normal[0], middle[1] - normal[1])
            left_inside, right_inside = inside(left), inside(right)
            if left_inside != right_inside:
                if right_inside:
                    start, end = end, start
                start = canonical_point(start)
                end = canonical_point(end)
                if start != end:
                    kept[(start, end)] = (start, end)

    remaining = {}
    for start, end in kept.values():
        remaining.setdefault(start, []).append((start, end))
    remaining_count = len(kept)
    loops = []
    while remaining_count:
        first_key = next(iter(remaining))
        start, end = remaining[first_key].pop()
        remaining_count -= 1
        if not remaining[first_key]:
            del remaining[first_key]
        loop = [start, end]
        start_key = start
        current_key = end
        while current_key != start_key:
            candidates = remaining.get(current_key)
            if not candidates:
                break
            previous = loop[-2]
            incoming = math.atan2(
                loop[-1][1] - previous[1], loop[-1][0] - previous[0]
            )
            def turn(segment):
                outgoing = math.atan2(segment[1][1] - segment[0][1], segment[1][0] - segment[0][0])
                return (outgoing - incoming) % (2.0 * math.pi)
            choice = min(candidates, key=turn)
            _next_start, next_end = choice
            candidates.remove(choice)
            remaining_count -= 1
            if not candidates:
                del remaining[current_key]
            loop.append(next_end)
            current_key = next_end
            if len(loop) > len(kept) + 2:
                break
        if current_key != start_key:
            raise ValueError(
                'Overlapping internal boundaries could not be joined into closed loops.'
            )
        if len(loop) >= 4:
            ring = clean(loop[:-1], normalize=False)
            if ring:
                loops.append(ring)
    return loops


def point_in_polygon(point, polygon):
    if len(polygon) < 3:
        return False
    inside = False
    x, y = point
    previous = polygon[-1]
    for current in polygon:
        y_crosses = (current[1] > y) != (previous[1] > y)
        if y_crosses:
            x_intersection = (
                (previous[0] - current[0]) * (y - current[1])
                / (previous[1] - current[1])
                + current[0]
            )
            if x < x_intersection:
                inside = not inside
        previous = current
    return inside


def distance_to_segment(point, start, end):
    px, py = point
    sx, sy = start
    ex, ey = end
    dx = ex - sx
    dy = ey - sy
    length_squared = dx * dx + dy * dy
    if length_squared <= 1.0e-12:
        return math.hypot(px - sx, py - sy)
    ratio = max(0.0, min(1.0, ((px - sx) * dx + (py - sy) * dy) / length_squared))
    cx = sx + ratio * dx
    cy = sy + ratio * dy
    return math.hypot(px - cx, py - cy)


def distance_to_polygon(point, polygon):
    if len(polygon) < 2:
        return 0.0
    return min(
        distance_to_segment(point, polygon[index], polygon[(index + 1) % len(polygon)])
        for index in range(len(polygon))
    )


def _segments(points, margin=0.0):
    segments = []
    if len(points) < 2:
        return segments
    for index, start in enumerate(points):
        end = points[(index + 1) % len(points)]
        bounds = (
            min(start[0], end[0]) - margin,
            min(start[1], end[1]) - margin,
            max(start[0], end[0]) + margin,
            max(start[1], end[1]) + margin,
        )
        segments.append({'start': start, 'end': end, 'bounds': bounds})
    return segments


def _distance_to_prepared_segments(point, segments):
    distances = [
        distance_to_segment(point, segment['start'], segment['end'])
        for segment in segments
        if bounds_contains_point(segment['bounds'], point)
    ]
    if not distances:
        return None
    return min(distances)


def _bucket_range(bounds, bucket_size):
    return (
        int(math.floor(bounds[0] / bucket_size)),
        int(math.floor(bounds[1] / bucket_size)),
        int(math.floor(bounds[2] / bucket_size)),
        int(math.floor(bounds[3] / bucket_size)),
    )


def _bucket_key(point, bucket_size):
    return (
        int(math.floor(point[0] / bucket_size)),
        int(math.floor(point[1] / bucket_size)),
    )


def _coedge_points_in_sketch(co_edge, sketch, tolerance):
    # Co-edge evaluators return surface UVs. Use the bounded 3D edge evaluator
    # and orient its strokes according to the co-edge's traversal.
    evaluator = co_edge.edge.evaluator
    ok, lo, hi = evaluator.getParameterExtents()
    if not ok:
        raise ValueError('Fusion could not read a face edge.')
    ok, strokes = evaluator.getStrokes(lo, hi, tolerance)
    if not ok or len(strokes) < 2:
        raise ValueError('Fusion could not sample a complete face edge.')
    points = [_point_2d(sketch.modelToSketchSpace(p)) for p in strokes]
    return list(reversed(points)) if co_edge.isOpposedToEdge else points


def _point_2d(point):
    return (point.x, point.y)


def _close_enough(first, second, tolerance=1.0e-5):
    return math.hypot(first[0] - second[0], first[1] - second[1]) <= tolerance


def _append_ordered(points, segment):
    """Join exported diagnostic edge strokes in either traversal direction."""
    if not segment:
        return points
    if not points:
        return list(segment)
    if _close_enough(points[-1], segment[0]):
        points.extend(segment[1:])
    elif _close_enough(points[-1], segment[-1]):
        points.extend(reversed(segment[:-1]))
    else:
        raise ValueError('Disconnected edge segments in a face boundary.')
    return points


def _loop_points_in_sketch(loop, sketch, tolerance):
    points = []
    for i in range(loop.coEdges.count):
        segment = _coedge_points_in_sketch(loop.coEdges.item(i), sketch, tolerance)
        if points and not _close_enough(points[-1], segment[0]):
            raise ValueError('Fusion returned disconnected segments in a face boundary.')
        points.extend(segment[1:] if points else segment)
    return points


def _rectangle_region(face, sketch):
    bounds = model_bounding_box_in_sketch(face.boundingBox, sketch)
    outer = [
        (bounds[0], bounds[1]),
        (bounds[2], bounds[1]),
        (bounds[2], bounds[3]),
        (bounds[0], bounds[3]),
    ]
    return {
        'outer': outer, 'outers': [outer], 'holes': [],
        'bounds': bounds, 'fallback': True,
    }


def _region_has_area(region):
    # A sparse probe grid misses thin, concave and annular faces. Face loops
    # already describe topology; validate their net area instead.
    outer_area = sum(abs(polygon_area(loop)) for loop in region.get('outers', [region['outer']]))
    hole_area = sum(abs(polygon_area(loop)) for loop in region.get('holes', []))
    return outer_area - hole_area > max(1.0e-12, outer_area * 1.0e-10)


def face_outline_in_sketch(face, sketch, tolerance=0.01):
    """Return sampled face loops in sketch coordinates.

    The outer loop is selected by largest absolute area so this works even when
    the API's loop orientation differs between imported and native geometry.
    """
    loops = []
    for loop_index in range(face.loops.count):
        loop = face.loops.item(loop_index)
        points = _loop_points_in_sketch(loop, sketch, tolerance)
        if len(points) < 4 or not _close_enough(points[0], points[-1]):
            raise ValueError('Fusion could not read a complete, closed boundary on a selected face.')
        loops.append({'points': points[:-1], 'is_outer': bool(loop.isOuter)})
    if not loops:
        return _rectangle_region(face, sketch)

    outer_loop = next((loop for loop in loops if loop['is_outer']), None)
    if not outer_loop:
        outer_loop = max(loops, key=lambda loop: abs(polygon_area(loop['points'])))
    outer = outer_loop['points']
    holes = [loop['points'] for loop in loops if loop is not outer_loop]
    region = {
        'outer': outer,
        'outers': [outer],
        'holes': holes,
        'bounds': polygon_bounds(outer),
        'fallback': False,
    }
    return region if _region_has_area(region) else _rectangle_region(face, sketch)


def faces_outline_in_sketch(faces, sketch, tolerance=0.01):
    """Return the union region for coplanar faces on one sketch plane.

    The caller validates that the faces are coplanar. Shared face seams
    disappear in the polygon union, leaving only the perimeter of the
    selected face set and any internal cutouts.
    """
    regions = [face_outline_in_sketch(face, sketch, tolerance) for face in faces]
    if not regions:
        raise ValueError('Select at least one planar pattern face.')
    if any(region.get('fallback') for region in regions):
        raise ValueError(
            'Fusion could not read every selected face boundary. Clear the face selection '
            'and select faces whose outlines can be read.'
        )
    face_index = BoundsIndex([region['bounds'] for region in regions])
    def selected_material(point):
        return any(point_in_face_region(point, regions[i]) for i in face_index.at_point(point))

    combined_boundaries = merge_overlapping_polygons(
        [loop for region in regions for loop in [region['outer'], *region['holes']]],
        contains=selected_material,
    )
    outers = [loop for loop in combined_boundaries if polygon_area(loop) > 0]
    enclosed_gaps = [loop for loop in combined_boundaries if polygon_area(loop) < 0]
    if not outers:
        raise ValueError('The selected face boundaries could not be combined.')
    bounds_list = [polygon_bounds(loop) for loop in outers]
    bounds = (
        min(item[0] for item in bounds_list),
        min(item[1] for item in bounds_list),
        max(item[2] for item in bounds_list),
        max(item[3] for item in bounds_list),
    )
    return {
        'outer': max(outers, key=lambda loop: abs(polygon_area(loop))),
        'outers': outers,
        'holes': enclosed_gaps,
        'material_loops': combined_boundaries,
        'bounds': bounds,
        'fallback': False,
    }


def point_in_face_region(
    point,
    region,
    margin=0.0,
    internal_margin=None,
    internal_borders=True,
):
    outers = region.get('outers', [region['outer']])
    containing_outer = [outer for outer in outers if point_in_polygon(point, outer)]
    if not containing_outer:
        return False
    if margin > 0 and min(distance_to_polygon(point, outer) for outer in containing_outer) < margin:
        return False
    for boundary_group in region.get('hole_groups', []):
        if _inside_oriented_loop_group(point, boundary_group):
            return False
    if internal_margin is None:
        internal_margin = margin
    for hole in region.get('holes', []):
        if point_in_polygon(point, hole):
            return False
        if (
            internal_borders
            and internal_margin > 0
            and distance_to_polygon(point, hole) < internal_margin
        ):
            return False
    return True


def _inside_oriented_loop_group(point, loops):
    """Return whether an oriented union boundary contains a point.

    Union output uses counterclockwise exteriors and clockwise voids. Summing
    their signed containment preserves material islands inside merged loops.
    """
    winding = sum(
        1 if polygon_area(loop) > 0 else -1
        for loop in loops
        if polygon_area(loop) != 0 and point_in_polygon(point, loop)
    )
    return winding != 0


def prepare_face_region(region, margin=0.0, internal_margin=None, bucket_size=None):
    """Cache face-loop bounds and an internal-loop spatial index.

    The prepared form keeps the same geometric rules as point_in_face_region(),
    but avoids scanning every internal cutout for every candidate point.
    """
    if internal_margin is None:
        internal_margin = margin
    active_internal_margin = max(0.0, internal_margin)
    if bucket_size is None or bucket_size <= 0:
        bucket_size = max(active_internal_margin * 2.0, margin * 2.0, 1.0)

    holes = []
    buckets = {}
    for hole in region.get('holes', []):
        if len(hole) < 3:
            continue
        bounds = polygon_bounds(hole)
        expanded = expand_bounds(bounds, active_internal_margin)
        prepared_hole = {
            'points': hole,
            'bounds': bounds,
            'expanded_bounds': expanded,
            'segments': _segments(hole, active_internal_margin),
        }
        holes.append(prepared_hole)
        hole_index = len(holes) - 1
        min_x, min_y, max_x, max_y = _bucket_range(expanded, bucket_size)
        for bucket_x in range(min_x, max_x + 1):
            for bucket_y in range(min_y, max_y + 1):
                buckets.setdefault((bucket_x, bucket_y), []).append(hole_index)

    return {
        'region': region,
        'outer': region['outer'],
        'outers': region.get('outers', [region['outer']]),
        'outer_segments': [
            _segments(outer, max(0.0, margin))
            for outer in region.get('outers', [region['outer']])
        ],
        'holes': holes,
        'hole_groups': region.get('hole_groups', []),
        'buckets': buckets,
        'bucket_size': bucket_size,
        'margin': margin,
        'internal_margin': internal_margin,
        'internal_borders': True,
        'bounds': region['bounds'],
        'fallback': region.get('fallback', False),
    }


def _prepared_hole_candidates(point, prepared_region):
    holes = prepared_region.get('holes', [])
    if not holes:
        return []
    bucket_size = prepared_region['bucket_size']
    indexes = prepared_region.get('buckets', {}).get(_bucket_key(point, bucket_size), ())
    return [holes[index] for index in indexes]


def point_in_prepared_face_region(point, prepared_region, internal_borders=True):
    outers = prepared_region.get('outers', [prepared_region['outer']])
    containing_outer = [outer for outer in outers if point_in_polygon(point, outer)]
    if not containing_outer:
        return False

    margin = prepared_region.get('margin', 0.0)
    if margin > 0 and min(distance_to_polygon(point, outer) for outer in containing_outer) < margin:
        return False

    for boundary_group in prepared_region.get('hole_groups', []):
        if _inside_oriented_loop_group(point, boundary_group):
            return False

    internal_margin = prepared_region.get('internal_margin', margin)
    for hole in _prepared_hole_candidates(point, prepared_region):
        if not bounds_contains_point(hole['expanded_bounds'], point):
            continue
        if bounds_contains_point(hole['bounds'], point) and point_in_polygon(
            point, hole['points']
        ):
            return False
        if internal_borders and internal_margin > 0:
            distance = _distance_to_prepared_segments(point, hole['segments'])
            if distance is not None and distance < internal_margin:
                return False
    return True
