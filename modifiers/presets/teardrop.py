"""Teardrop hole preset: classic hot-rod speed holes."""

from lib.cutter_geometry import curved_spec, spec_contours
from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets._shared import sample_teardrop


def validate(params):
    if params['hole_diameter'] <= 0:
        raise ValueError('Hole diameter must be greater than zero.')
    if params['teardrop_length'] <= params['hole_diameter'] * 1.02:
        raise ValueError('Teardrop length must be longer than the hole diameter.')
    if params['teardrop_length'] >= params['cell_size']:
        raise ValueError('Teardrop length must be smaller than cell size.')


def generate_specs(frame, params):
    radius = params['hole_diameter'] * 0.5
    length = params['teardrop_length']
    cell = params['cell_size']
    for (cx, cy), _row, _column in frame.grid_centers(cell, cell, False):
        spec = {
            'type': 'teardrop',
            'center': (cx, cy),
            'radius': radius,
            'length': length,
            'angle': frame.tool_angle,
        }
        tip_radius = params.get('fillet_radius', 0)
        if tip_radius:
            spec = curved_spec(spec_contours(spec, tip_radius)[0])
            points = spec['points']
        else:
            points = sample_teardrop(cx, cy, radius, length, frame.tool_angle)
        if frame.emit(spec, points):
            return


PRESET = Preset(
    name='Teardrop Holes',
    slug='teardrop',
    category='Grids',
    inputs=('fillet_radius', 'cell_size', 'tool_rotation', 'hole_diameter', 'teardrop_length'),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('teardrop_length', 'Teardrop length', 'value', '35 mm', scope='tool', group='tool'),
    ),
    preview_dim='hole_diameter',
)
