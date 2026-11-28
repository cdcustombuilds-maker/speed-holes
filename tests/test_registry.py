"""Registry integrity and backward-compatibility snapshot tests.

These pin the persisted-settings contract: input ids, preset display names,
defaults, and per-preset input relevance must keep matching what shipped
before the registry refactor, or older saved patterns would break.
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modifiers import presets  # noqa: E402


# Frozen: shipped preset display names, in dropdown/gallery order.
LEGACY_PRESET_NAMES = (
    'Honeycomb Hex Pattern',
    'Round Hole Grid',
    'Staggered Round Holes',
    'Rounded Slots',
    'Staggered Rounded Slots',
    'Diamond Mesh',
    'Square Grid',
    'Triangle Mesh',
    'Radial Spoke Pattern',
    'Gradient Hole Pattern',
)

# Frozen: the exact _default_settings() literal from before the refactor.
LEGACY_DEFAULT_SETTINGS = {
    'modifier_name': 'Honeycomb Hex Pattern',
    'cell_size': '40 mm',
    'web_thickness': '6 mm',
    'origin_offset_x': '0 mm',
    'origin_offset_y': '0 mm',
    'edge_margin': '20 mm',
    'internal_borders': True,
    'internal_border_margin': '5 mm',
    'rotation': '0 deg',
    'tool_rotation': '0 deg',
    'borderless': False,
    'allow_partial_cuts': False,
    'fill_small_holes': 20,
    'cut_depth': 'Selected wall',
    'hole_diameter': '20 mm',
    'slot_length': '30 mm',
    'slot_width': '10 mm',
    'diamond_width': '28 mm',
    'diamond_height': '20 mm',
    'radial_inner_radius': '25 mm',
    'radial_outer_radius': '100 mm',
    'radial_spoke_width': '12 mm',
    'radial_spoke_count': 12,
    'gradient_min_diameter': '8 mm',
    'gradient_max_diameter': '28 mm',
    'gradient_axis': 'Horizontal',
    'gradient_reverse': False,
    'gradient_layout': 'Square grid',
    'gradient_spacing': 'Fixed centres',
}

LEGACY_TOOL_SHAPE_IDS = {
    'cell_size', 'web_thickness', 'tool_rotation', 'hole_diameter',
    'slot_length', 'slot_width', 'diamond_width', 'diamond_height',
    'radial_spoke_width', 'gradient_min_diameter', 'gradient_max_diameter',
}

LEGACY_PATTERN_IDS = {
    'rotation', 'radial_inner_radius', 'radial_outer_radius',
    'radial_spoke_count', 'gradient_axis', 'gradient_reverse',
    'gradient_layout', 'gradient_spacing',
}

# The pre-refactor _relevant_modifier_inputs() table.
LEGACY_RELEVANT = {
    'Honeycomb Hex Pattern': {'rotation', 'cell_size', 'tool_rotation', 'web_thickness'},
    'Round Hole Grid': {'rotation', 'cell_size', 'hole_diameter'},
    'Staggered Round Holes': {'rotation', 'cell_size', 'hole_diameter'},
    'Rounded Slots': {'rotation', 'cell_size', 'tool_rotation', 'slot_length', 'slot_width'},
    'Staggered Rounded Slots': {'rotation', 'cell_size', 'tool_rotation', 'slot_length', 'slot_width'},
    'Diamond Mesh': {'rotation', 'tool_rotation', 'web_thickness', 'diamond_width', 'diamond_height'},
    'Square Grid': {'rotation', 'cell_size', 'tool_rotation', 'web_thickness'},
    'Triangle Mesh': {'rotation', 'cell_size', 'tool_rotation', 'web_thickness'},
    'Radial Spoke Pattern': {
        'rotation', 'radial_inner_radius', 'radial_outer_radius',
        'radial_spoke_width', 'radial_spoke_count',
    },
    'Gradient Hole Pattern': {
        'rotation', 'cell_size', 'gradient_min_diameter', 'gradient_max_diameter',
        'gradient_axis', 'gradient_reverse', 'gradient_layout', 'gradient_spacing',
    },
}


NEW_PRESET_NAMES = (
    'Teardrop Holes',
    'Hexagon Hole Grid',
    'Rounded Rectangle Grid',
    'Cross Grid',
    'Chevron Slots',
)


class RegistrySnapshotTests(unittest.TestCase):
    def test_preset_names_and_order_are_frozen(self):
        names = tuple(preset.name for preset in presets.PRESETS)
        self.assertEqual(names[:len(LEGACY_PRESET_NAMES)], LEGACY_PRESET_NAMES)
        self.assertEqual(names, LEGACY_PRESET_NAMES + NEW_PRESET_NAMES + ('Custom DXF',))
        self.assertEqual(tuple(presets.REGISTRY), names)

    def test_default_settings_keep_every_legacy_key_and_value(self):
        settings = presets.default_settings()
        for key, value in LEGACY_DEFAULT_SETTINGS.items():
            self.assertEqual(settings[key], value, key)

    def test_scope_derivations_include_legacy_id_sets(self):
        self.assertTrue(LEGACY_TOOL_SHAPE_IDS <= set(presets.TOOL_SCOPE_IDS))
        self.assertTrue(LEGACY_PATTERN_IDS <= set(presets.PATTERN_SCOPE_IDS))
        self.assertEqual(
            set(presets.TOOL_INPUT_IDS),
            set(presets.TOOL_SCOPE_IDS) | set(presets.PATTERN_SCOPE_IDS),
        )

    def test_relevant_inputs_match_legacy_table(self):
        get_default = lambda input_id: None
        for name, expected in LEGACY_RELEVANT.items():
            preset = presets.REGISTRY[name]
            self.assertEqual(
                preset.relevant_input_ids(get_default),
                expected | ({'fillet_radius'} if preset.slug in ('square_grid', 'triangle', 'honeycomb', 'diamond') else set()), name
            )

    def test_gradient_follow_hole_size_swaps_cell_for_web(self):
        preset = presets.REGISTRY['Gradient Hole Pattern']
        get_value = lambda input_id: (
            'Follow hole size' if input_id == 'gradient_spacing' else None
        )
        relevant = preset.relevant_input_ids(get_value)
        self.assertIn('web_thickness', relevant)
        self.assertNotIn('cell_size', relevant)


class RegistryIntegrityTests(unittest.TestCase):
    def test_input_ids_are_unique(self):
        ids = [definition.id for definition in presets.ALL_INPUT_DEFS]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_preset_input_id_is_defined(self):
        defined = {definition.id for definition in presets.ALL_INPUT_DEFS}
        for preset in presets.PRESETS:
            for input_id in preset.inputs:
                self.assertIn(input_id, defined, preset.name)

    def test_every_preset_is_well_formed(self):
        categories = {'Grids', 'Slots', 'Meshes', 'Radial', 'Gradient', 'Custom'}
        slugs = set()
        for preset in presets.PRESETS:
            self.assertTrue(callable(preset.generate_specs), preset.name)
            self.assertIn(preset.category, categories, preset.name)
            self.assertTrue(preset.slug, preset.name)
            self.assertNotIn(preset.slug, slugs, preset.name)
            slugs.add(preset.slug)
            self.assertTrue(preset.display_short_name(), preset.name)

    def test_input_defs_have_valid_kinds(self):
        kinds = {'value', 'bool', 'int_spinner', 'dropdown', 'string'}
        for definition in presets.ALL_INPUT_DEFS:
            self.assertIn(definition.kind, kinds, definition.id)
            if definition.kind == 'dropdown':
                self.assertIn(definition.default, definition.options, definition.id)
            if definition.kind == 'value':
                self.assertIsInstance(definition.default, str, definition.id)

    def test_unknown_preset_falls_back_to_first(self):
        self.assertIs(presets.preset_for('Nonexistent Pattern'), presets.PRESETS[0])


if __name__ == '__main__':
    unittest.main()
