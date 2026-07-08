"""Rounded slot presets (square and staggered layouts)."""

import math

from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets._shared import sample_slot


def validate(params):
    if params['slot_width'] <= 0 or params['slot_length'] <= params['slot_width']:
        raise ValueError('Slot length must be greater than slot width, and both must be positive.')
    if params['slot_length'] >= params['cell_size']:
        raise ValueError('Slot length must be smaller than cell size.')


def _generator(stagger):
    def generate_specs(frame, params):
        cell = params['cell_size']
        pitch_y = cell * math.sqrt(3.0) * 0.5 if stagger else cell
        length = params['slot_length']
        width = params['slot_width']
        for (cx, cy), _row, _column in frame.grid_centers(cell, pitch_y, stagger):
            spec = {
                'type': 'slot',
                'center': (cx, cy),
                'length': length,
                'width': width,
                'angle': frame.tool_angle,
            }
            if frame.emit(spec, sample_slot(cx, cy, length, width, frame.tool_angle)):
                return
    return generate_specs


ROUNDED_SLOTS = Preset(
    name='Rounded Slots',
    slug='rounded_slots',
    category='Slots',
    inputs=('cell_size', 'tool_rotation', 'slot_length', 'slot_width'),
    generate_specs=_generator(False),
    validate=validate,
    input_defs=(
        InputDef('slot_length', 'Slot length', 'value', '30 mm', scope='tool', group='tool'),
        InputDef('slot_width', 'Slot width', 'value', '10 mm', scope='tool', group='tool'),
    ),
    preview_dim='slot_length',
)

STAGGERED_SLOTS = Preset(
    name='Staggered Rounded Slots',
    slug='staggered_slots',
    category='Slots',
    inputs=('cell_size', 'tool_rotation', 'slot_length', 'slot_width'),
    generate_specs=_generator(True),
    validate=validate,
    preview_dim='slot_length',
)
