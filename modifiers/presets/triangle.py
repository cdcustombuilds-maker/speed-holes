"""Triangle mesh preset."""

import math

from lib.spec_clipping import regular_polygon_points
from lib.cutter_geometry import emit_polygon
from modifiers.presets.descriptor import Preset


def generate_specs(frame, params):
    cell = params['cell_size']
    side = cell - params['web_thickness']
    radius = side / math.sqrt(3.0)
    for (cx, cy), row, column in frame.grid_centers(cell, cell, False):
        start_angle = frame.tool_angle + (
            math.pi / 2.0 if (row + column) % 2 else -math.pi / 2.0
        )
        points = regular_polygon_points(cx, cy, radius, 3, start_angle)
        if emit_polygon(frame, params, points):
            return


PRESET = Preset(
    name='Triangle Mesh',
    slug='triangle',
    category='Meshes',
    inputs=('fillet_radius', 'cell_size', 'web_thickness', 'tool_rotation'),
    generate_specs=generate_specs,
)
