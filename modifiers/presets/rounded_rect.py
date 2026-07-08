"""Rounded rectangle grid preset with optional brick stagger."""

import math

from lib.spec_clipping import rotate_point
from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets._shared import sample_rounded_rect

_TOL = 1.0e-6


def validate(params):
    if params['rect_width'] <= 0 or params['rect_height'] <= 0:
        raise ValueError('Rectangle width and height must be greater than zero.')
    if params['corner_radius'] < 0:
        raise ValueError('Corner radius cannot be negative.')
    if params['corner_radius'] > min(params['rect_width'], params['rect_height']) * 0.5 + _TOL:
        raise ValueError('Corner radius cannot exceed half the smaller rectangle side.')
    if max(params['rect_width'], params['rect_height']) >= params['cell_size']:
        raise ValueError('Rectangle size must be smaller than cell size.')


def _spec_for(cx, cy, width, height, radius, angle):
    """Degenerate radii reuse the proven circle/slot/polygon drawers."""
    half_w, half_h = width * 0.5, height * 0.5
    if radius <= _TOL:
        local = [(half_w, half_h), (-half_w, half_h), (-half_w, -half_h), (half_w, -half_h)]
        points = [rotate_point(cx + x, cy + y, cx, cy, angle) for x, y in local]
        return {'type': 'polygon', 'points': points}
    if abs(radius - half_w) <= _TOL and abs(radius - half_h) <= _TOL:
        return {'type': 'circle', 'center': (cx, cy), 'radius': radius}
    if abs(radius - half_h) <= _TOL and half_w > half_h:
        return {'type': 'slot', 'center': (cx, cy), 'length': width, 'width': height, 'angle': angle}
    if abs(radius - half_w) <= _TOL and half_h > half_w:
        return {
            'type': 'slot',
            'center': (cx, cy),
            'length': height,
            'width': width,
            'angle': angle + math.pi * 0.5,
        }
    return {
        'type': 'rounded_rect',
        'center': (cx, cy),
        'width': width,
        'height': height,
        'radius': radius,
        'angle': angle,
    }


def generate_specs(frame, params):
    cell = params['cell_size']
    width = params['rect_width']
    height = params['rect_height']
    radius = max(0.0, min(params['corner_radius'], width * 0.5, height * 0.5))
    stagger = bool(params.get('rect_stagger'))
    for (cx, cy), _row, _column in frame.grid_centers(cell, cell, stagger):
        spec = _spec_for(cx, cy, width, height, radius, frame.tool_angle)
        sample = sample_rounded_rect(cx, cy, width, height, radius, frame.tool_angle)
        if frame.emit(spec, sample):
            return


PRESET = Preset(
    name='Rounded Rectangle Grid',
    slug='rounded_rect',
    category='Grids',
    inputs=(
        'cell_size',
        'tool_rotation',
        'rect_width',
        'rect_height',
        'corner_radius',
        'rect_stagger',
    ),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('rect_width', 'Rectangle width', 'value', '26 mm', scope='tool', group='tool'),
        InputDef('rect_height', 'Rectangle height', 'value', '16 mm', scope='tool', group='tool'),
        InputDef('corner_radius', 'Corner radius', 'value', '4 mm', scope='tool', group='tool'),
        InputDef('rect_stagger', 'Brick stagger', 'bool', False, scope='pattern', group='tool'),
    ),
    preview_dim='rect_width',
    short_name='Rounded Rectangle',
)
