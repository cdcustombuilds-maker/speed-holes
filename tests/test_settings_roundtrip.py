"""Settings persistence contract: old and new saved patterns must both load."""

import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modifiers import presets  # noqa: E402


def merge_like_edit_command(saved):
    """Mirror of _edit_target_settings: defaults updated by the saved dict."""
    defaults = presets.default_settings()
    defaults.update(saved)
    return defaults


class SettingsRoundTripTests(unittest.TestCase):
    def test_defaults_survive_json_round_trip(self):
        settings = presets.default_settings()
        self.assertEqual(json.loads(json.dumps(settings)), settings)

    def test_legacy_settings_gain_defaults_for_new_keys(self):
        # A pattern saved before the five new presets existed lacks their keys.
        new_keys = (
            'teardrop_length', 'hex_width', 'rect_width', 'rect_height',
            'corner_radius', 'rect_stagger', 'cross_size', 'cross_arm_width',
            'chevron_angle',
        )
        legacy = {
            key: value
            for key, value in presets.default_settings().items()
            if key not in new_keys
        }
        legacy['modifier_name'] = 'Diamond Mesh'
        legacy['cell_size'] = '55 mm'
        merged = merge_like_edit_command(legacy)
        self.assertEqual(merged['modifier_name'], 'Diamond Mesh')
        self.assertEqual(merged['cell_size'], '55 mm')
        for key in new_keys:
            self.assertIn(key, merged)

    def test_unknown_future_keys_are_preserved_harmlessly(self):
        saved = presets.default_settings()
        saved['some_future_input'] = '99 mm'
        merged = merge_like_edit_command(saved)
        # The restore loop iterates registry defs, so extra keys are ignored.
        known = {d.id for d in presets.ALL_INPUT_DEFS if d.persist}
        for definition_id in known:
            self.assertIn(definition_id, merged)

    def test_every_new_preset_round_trips_through_settings(self):
        for preset in presets.PRESETS:
            saved = presets.default_settings()
            saved['modifier_name'] = preset.name
            merged = merge_like_edit_command(json.loads(json.dumps(saved)))
            self.assertEqual(merged['modifier_name'], preset.name)
            for input_id in preset.inputs:
                definition = next(
                    d for d in presets.ALL_INPUT_DEFS if d.id == input_id
                )
                if definition.persist:
                    self.assertIn(input_id, merged, preset.name)


if __name__ == '__main__':
    unittest.main()
