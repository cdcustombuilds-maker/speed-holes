"""Diamond mesh preset."""

from lib.spec_clipping import rotate_point
from lib.cutter_geometry import emit_polygon
from modifiers.presets.descriptor import InputDef, Preset


def validate(params):
    if params['diamond_width'] <= 0 or params['diamond_height'] <= 0:
        raise ValueError('Diamond width and height must be greater than zero.')


def generate_specs(frame, params):
    width = params['diamond_width']
    height = params['diamond_height']
    pitch_x = width + params['web_thickness']
    pitch_y = height + params['web_thickness']
    local = [(0, height * 0.5), (width * 0.5, 0), (0, -height * 0.5), (-width * 0.5, 0)]
    for (cx, cy), _row, _column in frame.grid_centers(pitch_x, pitch_y, False):
        points = [rotate_point(cx + x, cy + y, cx, cy, frame.tool_angle) for x, y in local]
        if emit_polygon(frame, params, points):
            return


def preview_view(params):
    pitch_x = max(params['diamond_width'] + params['web_thickness'], 0.1)
    pitch_y = max(params['diamond_height'] + params['web_thickness'], 0.1)
    return (3.3 * pitch_x, 2.4 * pitch_y)


PRESET = Preset(
    name='Diamond Mesh',
    slug='diamond',
    category='Meshes',
    inputs=('fillet_radius', 'web_thickness', 'tool_rotation', 'diamond_width', 'diamond_height'),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('diamond_width', 'Diamond width', 'value', '28 mm', scope='tool', group='tool'),
        InputDef('diamond_height', 'Diamond height', 'value', '20 mm', scope='tool', group='tool'),
    ),
    preview_view=preview_view,
    preview_dim='diamond_width',
)
