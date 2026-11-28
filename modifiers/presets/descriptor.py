"""Preset and input descriptors.

Nothing in the ``modifiers.presets`` package may import ``adsk``: presets are
pure descriptions plus pure geometry generators, so they can be unit-tested
outside Fusion and rendered by the preview model without a live design.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class InputDef:
    """One dialog input that is also one key in the persisted settings JSON.

    ``id`` doubles as the Fusion command-input id and the settings-JSON key.
    Both are a frozen compatibility contract: patterns saved by older versions
    store these exact keys on their sketch/feature attributes.
    """

    id: str
    label: str
    kind: str                    # 'value' | 'bool' | 'int_spinner' | 'dropdown'
    default: object              # value: expression str; bool: persisted bool;
                                 # int_spinner: int; dropdown: item name
    unit: str = 'mm'             # value kind only ('mm' | 'deg')
    options: tuple = ()          # dropdown item names, in order
    min_value: int = 0           # int_spinner only
    max_value: int = 100
    step: int = 1
    # 'tool' inputs show in the focused tool editor; 'pattern' inputs show on
    # the main form; the rest are engine-level and never toggled per preset.
    scope: str = 'tool'          # 'tool' | 'pattern' | 'placement' | 'border' | 'output'
    group: str = ''              # dialog group id (independent of scope)
    persist: bool = True
    # The 'External border' checkbox stores the inverse of its UI state
    # ('borderless'). default/settings always hold the persisted meaning.
    invert_persisted: bool = False
    input_style: str = 'default'  # integer input: 'default' or 'slider'


@dataclass(frozen=True)
class Preset:
    """A self-contained pattern preset.

    ``name`` is the display name AND the persisted ``modifier_name`` value —
    frozen, never rename. ``generate_specs(frame, params)`` emits openings via
    the frame and must stay pure (no adsk).
    """

    name: str
    slug: str
    category: str                # 'Grids' | 'Slots' | 'Meshes' | 'Radial' | 'Gradient'
    inputs: tuple                # input ids relevant to this preset (besides 'rotation')
    generate_specs: object       # callable(frame, params)
    validate: object = None      # callable(params) raising ValueError
    input_defs: tuple = ()       # InputDefs owned (first preset to declare an id wins)
    # Optional dynamic relevance: callable(get_value) -> set of input ids.
    # Only Gradient needs this ('Follow hole size' swaps cell_size for web).
    relevant_inputs: object = None
    # callable(params) -> bool: preset tolerates web_thickness >= cell_size.
    allows_web_ge_cell: object = None
    # callable(params) -> float: borderless overrun distance (default cell_size).
    borderless_overrun: object = None
    # Keep the full opening instead of clipping to sampled points when a
    # partial opening crosses a fallback (rectangular) face region. Honeycomb
    # historically behaved this way; preserved to avoid regressions.
    keep_full_partial: bool = False
    short_name: str = ''
    # Preview scene hooks (lib/preview_model.py):
    # callable(params) -> (width, height) of the abstract preview viewport.
    preview_view: object = None
    # Input id whose value spans the origin shape; drawn as a dimension callout.
    preview_dim: str = ''
    # callable(params, expr) -> {'construction': [...], 'callouts': [...]}
    # replacing the default callout builder (expr maps input id -> display text).
    preview_annotations: object = None

    def display_short_name(self):
        return self.short_name or self.name.replace(' Pattern', '')

    def relevant_input_ids(self, get_value):
        if self.relevant_inputs:
            return set(self.relevant_inputs(get_value))
        return {'rotation'} | set(self.inputs)
