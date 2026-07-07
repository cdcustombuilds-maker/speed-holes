"""Unit-agnostic 2D geometry helpers for sketch pattern generation."""

import math

import adsk.core
import adsk.fusion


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


def point_in_bounds(point, bounds, tolerance=1.0e-7):
    return (
        bounds[0] - tolerance <= point[0] <= bounds[2] + tolerance
        and bounds[1] - tolerance <= point[1] <= bounds[3] + tolerance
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


def polygon_area(points):
    if len(points) < 3:
        return 0.0
    area = 0.0
    for index, point in enumerate(points):
        other = points[(index + 1) % len(points)]
        area += point[0] * other[1] - other[0] * point[1]
    return area * 0.5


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


def _evaluator_points_in_sketch(evaluator, sketch, tolerance):
    try:
        extents = evaluator.getParameterExtents()
        if extents and extents[0]:
            strokes = evaluator.getStrokes(extents[1], extents[2], tolerance)
            if strokes and strokes[0]:
                return [
                    _point_2d(sketch.modelToSketchSpace(point))
                    for point in strokes[1]
                ]
    except Exception:
        pass
    try:
        endpoints = evaluator.getEndPoints()
        if endpoints and endpoints[0]:
            return [
                _point_2d(sketch.modelToSketchSpace(endpoints[1])),
                _point_2d(sketch.modelToSketchSpace(endpoints[2])),
            ]
    except Exception:
        pass
    return []


def _edge_points_in_sketch(edge, sketch, tolerance, reversed_order=False):
    points = _evaluator_points_in_sketch(edge.evaluator, sketch, tolerance)
    if points:
        return list(reversed(points)) if reversed_order else points
    vertices = []
    if edge.startVertex:
        vertices.append(_point_2d(sketch.modelToSketchSpace(edge.startVertex.geometry)))
    if edge.endVertex:
        vertices.append(_point_2d(sketch.modelToSketchSpace(edge.endVertex.geometry)))
    return list(reversed(vertices)) if reversed_order else vertices


def _coedge_points_in_sketch(co_edge, sketch, tolerance):
    points = _evaluator_points_in_sketch(co_edge.evaluator, sketch, tolerance)
    if points:
        return points
    return _edge_points_in_sketch(
        co_edge.edge,
        sketch,
        tolerance,
        bool(co_edge.isOpposedToEdge),
    )


def _point_2d(point):
    return (point.x, point.y)


def _close_enough(first, second, tolerance=1.0e-5):
    return math.hypot(first[0] - second[0], first[1] - second[1]) <= tolerance


def _append_ordered(points, segment):
    if not segment:
        return points
    if not points:
        return list(segment)
    if _close_enough(points[-1], segment[0]):
        points.extend(segment[1:])
    elif _close_enough(points[-1], segment[-1]):
        points.extend(reversed(segment[:-1]))
    else:
        points.extend(segment)
    return points


def _loop_points_in_sketch(loop, sketch, tolerance):
    points = []
    try:
        co_edges = loop.coEdges
        for index in range(co_edges.count):
            co_edge = co_edges.item(index)
            segment = _coedge_points_in_sketch(co_edge, sketch, tolerance)
            points = _append_ordered(points, segment)
        return points
    except Exception:
        pass

    for edge_index in range(loop.edges.count):
        edge = loop.edges.item(edge_index)
        points = _append_ordered(points, _edge_points_in_sketch(edge, sketch, tolerance))
    return points


def _rectangle_region(face, sketch):
    bounds = model_bounding_box_in_sketch(face.boundingBox, sketch)
    outer = [
        (bounds[0], bounds[1]),
        (bounds[2], bounds[1]),
        (bounds[2], bounds[3]),
        (bounds[0], bounds[3]),
    ]
    return {'outer': outer, 'holes': [], 'bounds': bounds, 'fallback': True}


def _region_has_area(region):
    bounds = region['bounds']
    for row in range(1, 4):
        y = bounds[1] + (bounds[3] - bounds[1]) * row / 4.0
        for column in range(1, 4):
            x = bounds[0] + (bounds[2] - bounds[0]) * column / 4.0
            if point_in_face_region((x, y), region, 0.0):
                return True
    return False


def face_outline_in_sketch(face, sketch, tolerance=0.05):
    """Return sampled face loops in sketch coordinates.

    The outer loop is selected by largest absolute area so this works even when
    the API's loop orientation differs between imported and native geometry.
    """
    loops = []
    for loop_index in range(face.loops.count):
        loop = face.loops.item(loop_index)
        points = _loop_points_in_sketch(loop, sketch, tolerance)
        if len(points) > 2 and _close_enough(points[0], points[-1]):
            points.pop()
        if len(points) > 2:
            loops.append({'points': points, 'is_outer': bool(loop.isOuter)})
    if not loops:
        return _rectangle_region(face, sketch)

    outer_loop = next((loop for loop in loops if loop['is_outer']), None)
    if not outer_loop:
        outer_loop = max(loops, key=lambda loop: abs(polygon_area(loop['points'])))
    outer = outer_loop['points']
    holes = [loop['points'] for loop in loops if loop is not outer_loop]
    region = {'outer': outer, 'holes': holes, 'bounds': polygon_bounds(outer), 'fallback': False}
    return region if _region_has_area(region) else _rectangle_region(face, sketch)


def point_in_face_region(
    point,
    region,
    margin=0.0,
    internal_margin=None,
    internal_borders=True,
):
    outer = region['outer']
    if not point_in_polygon(point, outer):
        return False
    if margin > 0 and distance_to_polygon(point, outer) < margin:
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
        'outer_segments': _segments(region['outer'], max(0.0, margin)),
        'holes': holes,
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
    outer = prepared_region['outer']
    if not point_in_polygon(point, outer):
        return False

    margin = prepared_region.get('margin', 0.0)
    if margin > 0 and distance_to_polygon(point, outer) < margin:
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


def regular_polygon_points(cx, cy, radius, sides, start_angle=0.0):
    return [
        (
            cx + radius * math.cos(start_angle + index * 2.0 * math.pi / sides),
            cy + radius * math.sin(start_angle + index * 2.0 * math.pi / sides),
        )
        for index in range(sides)
    ]


def rotated_grid_extents(bounds, angle, cx, cy):
    """Return axis-aligned extents after rotating a rectangle around its centre."""
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    points = []
    for x, y in (
        (bounds[0], bounds[1]),
        (bounds[2], bounds[1]),
        (bounds[2], bounds[3]),
        (bounds[0], bounds[3]),
    ):
        dx = x - cx
        dy = y - cy
        points.append((cx + dx * cos_a - dy * sin_a, cy + dx * sin_a + dy * cos_a))
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )
