"""Fast, dependency-free PNG renderer for modifier tool previews."""

import math
import os
import base64
import struct
import tempfile
import zlib


WIDTH = 320
HEIGHT = 180
_counter = 0
_generated_paths = []


def _chunk(chunk_type, data):
    return (
        struct.pack('>I', len(data))
        + chunk_type
        + data
        + struct.pack('>I', zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def _set_pixel(pixels, x, y, color):
    if 0 <= x < WIDTH and 0 <= y < HEIGHT:
        index = (y * WIDTH + x) * 4
        pixels[index:index + 4] = bytes(color)


def _disc(pixels, cx, cy, radius, color):
    radius = max(1, int(radius))
    for y in range(int(cy) - radius, int(cy) + radius + 1):
        for x in range(int(cx) - radius, int(cx) + radius + 1):
            if (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2:
                _set_pixel(pixels, x, y, color)


def _line(pixels, start, end, color, width=2, dashed=False):
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    steps = max(1, int(math.hypot(dx, dy) * 1.5))
    for step in range(steps + 1):
        distance = step * math.hypot(dx, dy) / steps
        if dashed and int(distance / 8.0) % 2:
            continue
        t = step / steps
        _disc(
            pixels,
            start[0] + dx * t,
            start[1] + dy * t,
            width * 0.5,
            color,
        )


def _polygon_points(cx, cy, radius, angle):
    return [
        (
            cx + radius * math.cos(angle + index * math.pi / 3.0),
            cy + radius * math.sin(angle + index * math.pi / 3.0),
        )
        for index in range(6)
    ]


def _fill_polygon(pixels, points, color):
    min_y = max(0, int(min(point[1] for point in points)))
    max_y = min(HEIGHT - 1, int(max(point[1] for point in points)) + 1)
    for y in range(min_y, max_y + 1):
        intersections = []
        for index, first in enumerate(points):
            second = points[(index + 1) % len(points)]
            if (first[1] <= y < second[1]) or (second[1] <= y < first[1]):
                ratio = (y - first[1]) / (second[1] - first[1])
                intersections.append(first[0] + ratio * (second[0] - first[0]))
        intersections.sort()
        for index in range(0, len(intersections) - 1, 2):
            start = max(0, int(math.ceil(intersections[index])))
            end = min(WIDTH - 1, int(math.floor(intersections[index + 1])))
            for x in range(start, end + 1):
                _set_pixel(pixels, x, y, color)


def _outline(pixels, points, color, width=3, dashed=False):
    for index, start in enumerate(points):
        _line(pixels, start, points[(index + 1) % len(points)], color, width, dashed)


def _fill_circle(pixels, cx, cy, radius, color):
    for y in range(int(cy - radius), int(cy + radius) + 1):
        span = math.sqrt(max(0.0, radius * radius - (y - cy) ** 2))
        for x in range(int(cx - span), int(cx + span) + 1):
            _set_pixel(pixels, x, y, color)


def _circle_outline(pixels, cx, cy, radius, color, width=3):
    points = [
        (cx + radius * math.cos(i * math.pi / 36), cy + radius * math.sin(i * math.pi / 36))
        for i in range(72)
    ]
    _outline(pixels, points, color, width)


def _capsule_points(cx, cy, length, width, angle):
    radius = width * 0.5
    half = max(0.0, (length - width) * 0.5)
    points = []
    for end_sign in (1, -1):
        ex = cx + end_sign * half * math.cos(angle)
        ey = cy + end_sign * half * math.sin(angle)
        base = angle if end_sign > 0 else angle + math.pi
        for index in range(13):
            theta = base - math.pi * 0.5 + index * math.pi / 12.0
            points.append((ex + radius * math.cos(theta), ey + radius * math.sin(theta)))
    return points


def _sample_centers(cx, cy, pitch_x=58.0, pitch_y=50.0, stagger=False):
    centers = []
    for row in range(-1, 2):
        for column in range(-2, 3):
            offset = pitch_x * 0.5 if stagger and row % 2 else 0.0
            centers.append((cx + column * pitch_x + offset, cy + row * pitch_y, row, column))
    return centers


def _write_png(path, pixels):
    raw = bytearray()
    row_bytes = WIDTH * 4
    for y in range(HEIGHT):
        raw.append(0)
        start = y * row_bytes
        raw.extend(pixels[start:start + row_bytes])
    png = bytearray(b'\x89PNG\r\n\x1a\n')
    png.extend(_chunk(b'IHDR', struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 6, 0, 0, 0)))
    png.extend(_chunk(b'IDAT', zlib.compress(bytes(raw), 7)))
    png.extend(_chunk(b'IEND', b''))
    with open(path, 'wb') as image_file:
        image_file.write(png)


def render_tool(values):
    """Render the selected preset as a small Photoshop-style tool card."""
    global _counter
    _counter += 1
    folder = os.path.join(tempfile.gettempdir(), 'speed_holes_tool_previews')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'tool_{}_{}.png'.format(os.getpid(), _counter))

    background = (38, 42, 48, 255)
    grid = (50, 55, 62, 255)
    material = (82, 89, 98, 255)
    construction = (91, 169, 255, 255)
    orange = (235, 126, 35, 255)
    invalid = (235, 78, 74, 255)
    pixels = bytearray(background * (WIDTH * HEIGHT))

    for x in range(0, WIDTH, 20):
        _line(pixels, (x, 0), (x, HEIGHT - 1), grid, 1)
    for y in range(0, HEIGHT, 20):
        _line(pixels, (0, y), (WIDTH - 1, y), grid, 1)

    name = values.get('modifier_name', 'Honeycomb Hex Pattern')
    cell_size = values.get('cell_size', 4.0)
    web_thickness = values.get('web_thickness', 0.6)
    pattern_rotation = values.get('rotation', 0.0)
    tool_rotation = values.get('tool_rotation', 0.0)
    adaptive_gradient = (
        name == 'Gradient Hole Pattern'
        and values.get('gradient_spacing') == 'Follow hole size'
    )
    valid = cell_size > 0 and web_thickness > 0 and (
        web_thickness < cell_size or adaptive_gradient
    )
    ratio = 0.55 if cell_size <= 0 else (cell_size - web_thickness) / cell_size
    ratio = max(0.12, min(0.94, ratio))
    cx, cy = WIDTH * 0.5, HEIGHT * 0.5
    outer_radius = 67.0
    angle = tool_rotation + math.pi / 6.0
    cut_color = orange if valid else invalid

    if name == 'Honeycomb Hex Pattern':
        for x, y, _row, _column in _sample_centers(cx, cy, 56.0, 49.0, True):
            outer = _polygon_points(x, y, 28.0, angle)
            inner = _polygon_points(x, y, 28.0 * ratio, angle)
            _fill_polygon(pixels, outer, material)
            _fill_polygon(pixels, inner, background)
            _outline(pixels, outer, construction, 2, True)
            _outline(pixels, inner, cut_color, 3, False)
    elif name == 'Radial Spoke Pattern':
        outer_value = max(values.get('radial_outer_radius', 10.0), 0.1)
        inner_value = max(0.0, values.get('radial_inner_radius', 2.5))
        width_value = max(0.1, values.get('radial_spoke_width', 1.2))
        count = max(3, min(24, int(values.get('radial_spoke_count', 12))))
        scale = outer_radius / outer_value
        _circle_outline(pixels, cx, cy, outer_radius, construction, 2)
        for index in range(count):
            spoke_angle = pattern_rotation + index * 2 * math.pi / count
            center_radius = (inner_value + outer_value) * 0.5 * scale
            points = _capsule_points(
                cx + center_radius * math.cos(spoke_angle),
                cy + center_radius * math.sin(spoke_angle),
                (outer_value - inner_value) * scale,
                width_value * scale,
                spoke_angle,
            )
            _fill_polygon(pixels, points, background)
            _outline(pixels, points, cut_color, 2)
    elif name == 'Gradient Hole Pattern':
        envelope = [(cx - 70, cy - 55), (cx + 70, cy - 55), (cx + 70, cy + 55), (cx - 70, cy + 55)]
        _outline(pixels, envelope, construction, 2, True)
        low = values.get('gradient_min_diameter', 0.8)
        high = max(low, values.get('gradient_max_diameter', 2.8))
        scale = 42.0 / max(high, 0.1)
        gradient_axis = values.get('gradient_axis', 'Horizontal')
        reverse = bool(values.get('gradient_reverse', False))
        layout = values.get('gradient_layout', 'Square grid')
        follow_size = values.get('gradient_spacing') == 'Follow hole size'
        start_size, end_size = (high, low) if reverse else (low, high)
        if layout == 'Radial rings':
            samples = [(cx, cy, start_size)]
            for ring, distance in ((1, 25), (2, 52)):
                count = 6 * ring
                ring_ratio = ring / 2.0
                diameter = start_size + ring_ratio * (end_size - start_size)
                for index in range(count):
                    sample_angle = pattern_rotation + index * 2 * math.pi / count
                    adjusted_distance = distance
                    if follow_size:
                        adjusted_distance = 20 + ring * (15 + diameter * scale * 0.35)
                    samples.append((
                        cx + adjusted_distance * math.cos(sample_angle),
                        cy + adjusted_distance * math.sin(sample_angle),
                        diameter,
                    ))
            for x, y, diameter in samples:
                radius = diameter * scale * 0.5
                _fill_circle(pixels, x, y, radius, background)
                _circle_outline(pixels, x, y, radius, cut_color, 2)
        elif gradient_axis == 'Radial':
            radial_samples = [(cx, cy, start_size)]
            for index in range(8):
                sample_angle = index * math.pi / 4.0
                radial_samples.append((
                    cx + 48 * math.cos(sample_angle),
                    cy + 48 * math.sin(sample_angle),
                    end_size,
                ))
            for x, y, diameter in radial_samples:
                radius = diameter * scale * 0.5
                _fill_circle(pixels, x, y, radius, background)
                _circle_outline(pixels, x, y, radius, cut_color, 3)
        else:
            vertical = gradient_axis == 'Vertical'
            for x, y, row, column in _sample_centers(cx, cy, 54.0, 44.0, layout != 'Square grid'):
                if vertical:
                    gradient_position = (row + 1) / 2.0
                else:
                    gradient_position = (column + 2) / 4.0
                diameter = start_size + gradient_position * (end_size - start_size)
                radius = diameter * scale * 0.5
                _fill_circle(pixels, x, y, radius, background)
                _circle_outline(pixels, x, y, radius, cut_color, 2)
    else:
        envelope = [(24, 18), (WIDTH - 24, 18), (WIDTH - 24, HEIGHT - 18), (24, HEIGHT - 18)]
        _fill_polygon(pixels, envelope, material)
        _outline(pixels, envelope, construction, 2, True)
        scale = 44.0 / max(cell_size, 0.1)
        stagger = name in ('Staggered Round Holes', 'Staggered Rounded Slots')
        centers = _sample_centers(cx, cy, 56.0, 46.0, stagger)
        if name in ('Round Hole Grid', 'Staggered Round Holes'):
            radius = max(3.0, min(21.0, values.get('hole_diameter', 2.0) * scale * 0.5))
            for x, y, _row, _column in centers:
                _fill_circle(pixels, x, y, radius, background)
                _circle_outline(pixels, x, y, radius, cut_color, 2)
        elif name in ('Rounded Slots', 'Staggered Rounded Slots'):
            length = max(8.0, min(48.0, values.get('slot_length', 3.0) * scale))
            width = max(5.0, min(24.0, values.get('slot_width', 1.0) * scale))
            for x, y, _row, _column in centers:
                points = _capsule_points(x, y, length, width, tool_rotation)
                _fill_polygon(pixels, points, background)
                _outline(pixels, points, cut_color, 2)
        elif name == 'Diamond Mesh':
            width = values.get('diamond_width', 2.8) * scale
            height = values.get('diamond_height', 2.0) * scale
            local = [(0, height * 0.5), (width * 0.5, 0), (0, -height * 0.5), (-width * 0.5, 0)]
            for center_x, center_y, _row, _column in centers:
                points = [
                    (
                        center_x + x * math.cos(tool_rotation) - y * math.sin(tool_rotation),
                        center_y + x * math.sin(tool_rotation) + y * math.cos(tool_rotation),
                    )
                    for x, y in local
                ]
                _fill_polygon(pixels, points, background)
                _outline(pixels, points, cut_color, 2)
        elif name == 'Square Grid':
            radius = 22 * ratio / math.cos(math.pi / 4)
            for x, y, _row, _column in centers:
                points = [
                    (x + radius * math.cos(tool_rotation + math.pi / 4 + i * math.pi / 2),
                     y + radius * math.sin(tool_rotation + math.pi / 4 + i * math.pi / 2))
                    for i in range(4)
                ]
                _fill_polygon(pixels, points, background)
                _outline(pixels, points, cut_color, 2)
        elif name == 'Triangle Mesh':
            for x, y, row, column in centers:
                start_angle = tool_rotation + (math.pi / 2.0 if (row + column) % 2 else -math.pi / 2.0)
                points = [
                    (
                        x + 25 * ratio * math.cos(start_angle + i * 2 * math.pi / 3),
                        y + 25 * ratio * math.sin(start_angle + i * 2 * math.pi / 3),
                    )
                    for i in range(3)
                ]
                _fill_polygon(pixels, points, background)
                _outline(pixels, points, cut_color, 2)
    _line(pixels, (cx - 8, cy), (cx + 8, cy), construction, 2)
    _line(pixels, (cx, cy - 8), (cx, cy + 8), construction, 2)

    _write_png(path, pixels)
    _generated_paths.append(path)
    return path


def render_honeycomb_tool(cell_size, web_thickness, rotation):
    return render_tool(
        {
            'modifier_name': 'Honeycomb Hex Pattern',
            'cell_size': cell_size,
            'web_thickness': web_thickness,
            'rotation': rotation,
            'tool_rotation': rotation,
        }
    )


def as_data_uri(path):
    with open(path, 'rb') as image_file:
        encoded = base64.b64encode(image_file.read()).decode('ascii')
    return 'data:image/png;base64,' + encoded


def cleanup():
    """Remove preview files after the command dialog closes."""
    while _generated_paths:
        path = _generated_paths.pop()
        try:
            os.remove(path)
        except OSError:
            pass
