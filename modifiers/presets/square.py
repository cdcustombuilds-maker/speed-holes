"""Square grid preset."""

import math

from lib.spec_clipping import regular_polygon_points
from lib.cutter_geometry import emit_polygon
from modifiers.presets.descriptor import Preset


def generate_specs(frame, params):
    cell = params['cell_size']
    size = cell - params['web_thickness']
    radius = size / math.sqrt(2.0)
    for (cx, cy), _row, _column in frame.grid_centers(cell, cell, False):
        points = regular_polygon_points(cx, cy, radius, 4, frame.tool_angle + math.pi / 4.0)
        if emit_polygon(frame, params, points):
            return


PRESET = Preset(
    name='Square Grid',
    slug='square_grid',
    category='Grids',
    inputs=('fillet_radius', 'cell_size', 'web_thickness', 'tool_rotation'),
    generate_specs=generate_specs,
)
