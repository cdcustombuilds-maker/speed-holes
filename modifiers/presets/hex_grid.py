"""Hexagon hole grid preset: independent hexagons on a plain grid."""

import math

from lib.spec_clipping import regular_polygon_points
from lib.cutter_geometry import emit_polygon
from modifiers.presets.descriptor import InputDef, Preset


def validate(params):
    if params['hex_width'] <= 0:
        raise ValueError('Hexagon width must be greater than zero.')
    if params['hex_width'] >= params['cell_size']:
        raise ValueError('Hexagon width must be smaller than cell size.')


def generate_specs(frame, params):
    cell = params['cell_size']
    # hex_width is the across-flats size; circumradius = width / sqrt(3).
    radius = params['hex_width'] / math.sqrt(3.0)
    for (cx, cy), _row, _column in frame.grid_centers(cell, cell, False):
        points = regular_polygon_points(cx, cy, radius, 6, frame.tool_angle + math.pi / 6.0)
        if emit_polygon(frame, params, points):
            return


PRESET = Preset(
    name='Hexagon Hole Grid',
    slug='hex_grid',
    category='Grids',
    inputs=('fillet_radius', 'cell_size', 'tool_rotation', 'hex_width'),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('hex_width', 'Hexagon width', 'value', '20 mm', scope='tool', group='tool'),
    ),
    preview_dim='hex_width',
)
