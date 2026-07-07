"""Pure 2D helpers shared by spec generation, clipping, and previews.

This module must never import ``adsk`` so preset definitions and the preview
model stay unit-testable outside Fusion.
"""

import math


def point_in_bounds(point, bounds, tolerance=1.0e-7):
    return (
        bounds[0] - tolerance <= point[0] <= bounds[2] + tolerance
        and bounds[1] - tolerance <= point[1] <= bounds[3] + tolerance
    )


def polygon_area(points):
    if len(points) < 3:
        return 0.0
    area = 0.0
    for index, point in enumerate(points):
        other = points[(index + 1) % len(points)]
        area += point[0] * other[1] - other[0] * point[1]
    return area * 0.5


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


def rotate_point(x, y, origin_x, origin_y, angle):
    dx, dy = x - origin_x, y - origin_y
    return (
        origin_x + dx * math.cos(angle) - dy * math.sin(angle),
        origin_y + dx * math.sin(angle) + dy * math.cos(angle),
    )


def points_cross_bounds(points, bounds):
    return (
        max(point[0] for point in points) >= bounds[0]
        and min(point[0] for point in points) <= bounds[2]
        and max(point[1] for point in points) >= bounds[1]
        and min(point[1] for point in points) <= bounds[3]
    )


def inside_ratio(points, bounds):
    if not points:
        return 0.0
    inside = sum(1 for point in points if point_in_bounds(point, bounds))
    return inside / len(points)


def clip_polygon_to_bounds(points, bounds):
    """Sutherland-Hodgman clip of a polygon against an axis-aligned rectangle."""

    def clip_edge(vertices, inside, intersect):
        if not vertices:
            return []
        clipped = []
        previous = vertices[-1]
        previous_inside = inside(previous)
        for current in vertices:
            current_inside = inside(current)
            if current_inside:
                if not previous_inside:
                    clipped.append(intersect(previous, current))
                clipped.append(current)
            elif previous_inside:
                clipped.append(intersect(previous, current))
            previous = current
            previous_inside = current_inside
        return clipped

    def vertical(x_value):
        def intersect(start, end):
            dx = end[0] - start[0]
            if abs(dx) <= 1.0e-9:
                return (x_value, start[1])
            ratio = (x_value - start[0]) / dx
            return (x_value, start[1] + ratio * (end[1] - start[1]))
        return intersect

    def horizontal(y_value):
        def intersect(start, end):
            dy = end[1] - start[1]
            if abs(dy) <= 1.0e-9:
                return (start[0], y_value)
            ratio = (y_value - start[1]) / dy
            return (start[0] + ratio * (end[0] - start[0]), y_value)
        return intersect

    min_x, min_y, max_x, max_y = bounds
    clipped = list(points)
    clipped = clip_edge(clipped, lambda point: point[0] >= min_x, vertical(min_x))
    clipped = clip_edge(clipped, lambda point: point[0] <= max_x, vertical(max_x))
    clipped = clip_edge(clipped, lambda point: point[1] >= min_y, horizontal(min_y))
    clipped = clip_edge(clipped, lambda point: point[1] <= max_y, horizontal(max_y))
    return clipped
