"""Round hole grid presets (square and staggered layouts)."""

import math

from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets._shared import sample_circle


def validate(params):
    if params['hole_diameter'] <= 0:
        raise ValueError('Hole diameter must be greater than zero.')
    if params['hole_diameter'] >= params['cell_size']:
        raise ValueError('Hole diameter must be smaller than cell size.')


def _generator(stagger):
    def generate_specs(frame, params):
        radius = params['hole_diameter'] * 0.5
        cell = params['cell_size']
        pitch_y = cell * math.sqrt(3.0) * 0.5 if stagger else cell
        for (cx, cy), _row, _column in frame.grid_centers(cell, pitch_y, stagger):
            spec = {'type': 'circle', 'center': (cx, cy), 'radius': radius}
            if frame.emit(spec, sample_circle(cx, cy, radius, 48)):
                return
    return generate_specs


ROUND_GRID = Preset(
    name='Round Hole Grid',
    slug='round_grid',
    category='Grids',
    inputs=('cell_size', 'hole_diameter'),
    generate_specs=_generator(False),
    validate=validate,
    input_defs=(
        InputDef('hole_diameter', 'Hole diameter', 'value', '20 mm', scope='tool', group='tool'),
    ),
    preview_dim='hole_diameter',
)

STAGGERED_ROUND = Preset(
    name='Staggered Round Holes',
    slug='staggered_round',
    category='Grids',
    inputs=('cell_size', 'hole_diameter'),
    generate_specs=_generator(True),
    validate=validate,
    preview_dim='hole_diameter',
)
