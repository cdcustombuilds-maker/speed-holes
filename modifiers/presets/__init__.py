"""Preset registry.

Adding a preset: create a module in this package exposing a ``Preset`` and
append it to ``PRESETS`` below. Everything else — dialog inputs, visibility,
settings persistence, validation and geometry dispatch, preview scenes — is
derived from the registry.
"""

from modifiers.presets.descriptor import InputDef, Preset  # noqa: F401
from modifiers.presets._shared import SHARED_INPUT_DEFS, Frame  # noqa: F401
from modifiers.presets import custom_dxf
from modifiers.presets import (
    chevron,
    cross_grid,
    diamond,
    gradient,
    hex_grid,
    honeycomb,
    radial_spokes,
    round_holes,
    rounded_rect,
    slots,
    square,
    teardrop,
    triangle,
)

# Registry order defines the modifier dropdown / gallery order. Display names
# are persisted in saved designs; never rename an existing preset.
PRESETS = (
    honeycomb.PRESET,
    round_holes.ROUND_GRID,
    round_holes.STAGGERED_ROUND,
    slots.ROUNDED_SLOTS,
    slots.STAGGERED_SLOTS,
    diamond.PRESET,
    square.PRESET,
    triangle.PRESET,
    radial_spokes.PRESET,
    gradient.PRESET,
    teardrop.PRESET,
    hex_grid.PRESET,
    rounded_rect.PRESET,
    cross_grid.PRESET,
    chevron.PRESET,
    custom_dxf.PRESET,
)

REGISTRY = {preset.name: preset for preset in PRESETS}


def _collect_input_defs():
    defs = list(SHARED_INPUT_DEFS)
    seen = {definition.id for definition in defs}
    for preset in PRESETS:
        for definition in preset.input_defs:
            if definition.id in seen:
                raise ValueError(
                    'Duplicate input definition {!r} in preset {!r}.'.format(
                        definition.id, preset.name
                    )
                )
            seen.add(definition.id)
            defs.append(definition)
    return tuple(defs)


ALL_INPUT_DEFS = _collect_input_defs()

TOOL_SCOPE_IDS = frozenset(d.id for d in ALL_INPUT_DEFS if d.scope == 'tool')
PATTERN_SCOPE_IDS = frozenset(d.id for d in ALL_INPUT_DEFS if d.scope == 'pattern')
# Every id whose change should refresh the tool card / per-preset visibility.
TOOL_INPUT_IDS = tuple(d.id for d in ALL_INPUT_DEFS if d.scope in ('tool', 'pattern'))


def preset_for(name):
    """Return the named preset, falling back to the first registered one."""
    return REGISTRY.get(name, PRESETS[0])


def default_settings():
    """Fresh-dialog defaults; also the merge base for older saved settings."""
    settings = {'modifier_name': PRESETS[0].name}
    for definition in ALL_INPUT_DEFS:
        if definition.persist:
            settings[definition.id] = definition.default
    return settings
