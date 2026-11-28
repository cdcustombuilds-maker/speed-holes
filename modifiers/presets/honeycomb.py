"""Honeycomb / hex mesh preset."""

import math

from lib.spec_clipping import regular_polygon_points
from lib.cutter_geometry import emit_polygon
from modifiers.presets.descriptor import Preset


def generate_specs(frame, params):
    cell = params['cell_size']
    radius = (cell - params['web_thickness']) / math.sqrt(3.0)
    if radius <= 0:
        raise ValueError('The web thickness leaves no opening.')
    pitch_y = math.sqrt(3.0) * 0.5 * cell
    for (cx, cy), _row, _column in frame.grid_centers(cell, pitch_y, True):
        points = regular_polygon_points(cx, cy, radius, 6, frame.tool_angle + math.pi / 6.0)
        if emit_polygon(frame, params, points):
            return


PRESET = Preset(
    name='Honeycomb Hex Pattern',
    slug='honeycomb',
    category='Meshes',
    inputs=('fillet_radius', 'cell_size', 'web_thickness', 'tool_rotation'),
    generate_specs=generate_specs,
    keep_full_partial=True,
    short_name='Honeycomb',
)
