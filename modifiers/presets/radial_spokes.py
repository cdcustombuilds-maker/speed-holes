"""Radial spoke preset: slot openings arranged like wheel spokes."""

import math

from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets._shared import sample_slot


def validate(params):
    if params['radial_inner_radius'] < 0:
        raise ValueError('Inner radius cannot be negative.')
    if params['radial_outer_radius'] <= params['radial_inner_radius']:
        raise ValueError('Outer radius must be greater than inner radius.')
    if params['radial_spoke_width'] <= 0:
        raise ValueError('Spoke opening width must be greater than zero.')
    if params['radial_spoke_width'] >= (
        params['radial_outer_radius'] - params['radial_inner_radius']
    ):
        raise ValueError('Spoke opening width must be smaller than its radial length.')


def generate_specs(frame, params):
    inner = params['radial_inner_radius']
    outer = params['radial_outer_radius']
    width = params['radial_spoke_width']
    count = params['radial_spoke_count']
    length = outer - inner
    center_radius = (outer + inner) * 0.5
    # Partial spokes are left whole here and split by the sketch boundary later.
    boundary_split = bool(params.get('allow_partial_cuts')) and not params['borderless']
    for index in range(count):
        spoke_angle = frame.angle + index * 2.0 * math.pi / count
        cx = frame.origin_x + center_radius * math.cos(spoke_angle)
        cy = frame.origin_y + center_radius * math.sin(spoke_angle)
        sample = sample_slot(cx, cy, length, width, spoke_angle)
        spec = {
            'type': 'slot',
            'center': (cx, cy),
            'length': length,
            'width': width,
            'angle': spoke_angle,
        }
        if boundary_split:
            done = frame.emit_boundary_split(spec, sample)
        else:
            done = frame.emit(spec, sample)
        if done:
            return


def preview_view(params):
    outer = max(params['radial_outer_radius'], 0.1)
    return (2.5 * outer, 2.3 * outer)


def preview_annotations(params, expr):
    outer = params['radial_outer_radius']
    diagonal = outer * math.cos(math.pi / 4.0)
    return {
        'construction': [
            {'t': 'circle', 'cx': 0.0, 'cy': 0.0, 'r': outer, 'dashed': True},
        ],
        'callouts': [
            {
                't': 'dim',
                'p1': [0.0, 0.0],
                'p2': [diagonal, diagonal],
                'label': expr('radial_outer_radius'),
                'side': 1,
            },
        ],
    }


PRESET = Preset(
    name='Radial Spoke Pattern',
    slug='radial_spokes',
    category='Radial',
    inputs=(
        'radial_inner_radius',
        'radial_outer_radius',
        'radial_spoke_width',
        'radial_spoke_count',
    ),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('radial_inner_radius', 'Inner radius', 'value', '25 mm', scope='pattern', group='tool'),
        InputDef('radial_outer_radius', 'Outer radius', 'value', '100 mm', scope='pattern', group='tool'),
        InputDef('radial_spoke_width', 'Spoke opening width', 'value', '12 mm', scope='tool', group='tool'),
        InputDef('radial_spoke_count', 'Spoke count', 'int_spinner', 12, min_value=3, max_value=100, step=1, scope='pattern', group='tool'),
    ),
    short_name='Radial Spoke',
    preview_view=preview_view,
    preview_annotations=preview_annotations,
)
