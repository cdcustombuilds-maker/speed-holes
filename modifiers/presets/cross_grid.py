"""Cross / plus grid preset."""

from lib.cutter_geometry import emit_polygon
from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets._shared import cross_points


def validate(params):
    if params['cross_arm_width'] <= 0:
        raise ValueError('Cross arm width must be greater than zero.')
    if params['cross_size'] <= params['cross_arm_width']:
        raise ValueError('Cross size must be greater than the arm width.')
    if params['cross_size'] >= params['cell_size']:
        raise ValueError('Cross size must be smaller than cell size.')


def generate_specs(frame, params):
    cell = params['cell_size']
    size = params['cross_size']
    arm = params['cross_arm_width']
    for (cx, cy), _row, _column in frame.grid_centers(cell, cell, False):
        points = cross_points(cx, cy, size, arm, frame.tool_angle)
        if emit_polygon(frame, params, points):
            return


PRESET = Preset(
    name='Cross Grid',
    slug='cross_grid',
    category='Grids',
    inputs=('fillet_radius', 'cell_size', 'tool_rotation', 'cross_size', 'cross_arm_width'),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('cross_size', 'Cross size', 'value', '26 mm', scope='tool', group='tool'),
        InputDef('cross_arm_width', 'Cross arm width', 'value', '9 mm', scope='tool', group='tool'),
    ),
    preview_dim='cross_size',
)
