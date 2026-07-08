"""Chevron slot preset: staggered rows of slots at alternating angles."""

import math

from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets import slots
from modifiers.presets._shared import sample_slot


def validate(params):
    slots.validate(params)
    chevron = params['chevron_angle']
    if not 0 < chevron < math.pi * 0.5:
        raise ValueError('Chevron angle must be between 0 and 90 degrees.')


def generate_specs(frame, params):
    cell = params['cell_size']
    length = params['slot_length']
    width = params['slot_width']
    chevron = params['chevron_angle']
    for (cx, cy), row, _column in frame.grid_centers(cell, cell, True):
        angle = frame.tool_angle + (chevron if row % 2 == 0 else -chevron)
        spec = {
            'type': 'slot',
            'center': (cx, cy),
            'length': length,
            'width': width,
            'angle': angle,
        }
        if frame.emit(spec, sample_slot(cx, cy, length, width, angle)):
            return


PRESET = Preset(
    name='Chevron Slots',
    slug='chevron',
    category='Slots',
    inputs=('cell_size', 'tool_rotation', 'slot_length', 'slot_width', 'chevron_angle'),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('chevron_angle', 'Chevron angle', 'value', '30 deg', unit='deg', scope='tool', group='tool'),
    ),
)
