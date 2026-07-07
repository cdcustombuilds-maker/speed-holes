"""Square grid preset."""

import math

from lib.spec_clipping import regular_polygon_points
from modifiers.presets.descriptor import Preset


def generate_specs(frame, params):
    cell = params['cell_size']
    size = cell - params['web_thickness']
    radius = size / math.sqrt(2.0)
    for (cx, cy), _row, _column in frame.grid_centers(cell, cell, False):
        points = regular_polygon_points(cx, cy, radius, 4, frame.tool_angle + math.pi / 4.0)
        if frame.emit({'type': 'polygon', 'points': points}, points):
            return


PRESET = Preset(
    name='Square Grid',
    slug='square_grid',
    category='Grids',
    inputs=('cell_size', 'web_thickness', 'tool_rotation'),
    generate_specs=generate_specs,
)
