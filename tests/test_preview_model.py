"""Tests for the SVG preview scene builder."""

import json
import math
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib import preview_model  # noqa: E402
from modifiers import presets  # noqa: E402


class PreviewSceneTests(unittest.TestCase):
    def test_every_preset_builds_a_valid_default_scene(self):
        params = preview_model.default_preview_params()
        for preset in presets.PRESETS:
            with self.subTest(preset=preset.name):
                values = dict(params)
                values['modifier_name'] = preset.name
                scene = preview_model.build_scene(preset, values)
                if preset.slug == 'custom_dxf':
                    self.assertFalse(scene['valid'])
                    self.assertIn('Import', scene['message'])
                    continue
                self.assertTrue(scene['valid'], scene['message'])
                self.assertTrue(scene['shapes'], preset.name)
                self.assertGreater(scene['view']['w'], 0)
                self.assertGreater(scene['view']['h'], 0)

    def test_scene_is_json_serializable_and_small(self):
        params = preview_model.default_preview_params()
        for preset in presets.PRESETS:
            values = dict(params)
            values['modifier_name'] = preset.name
            payload = json.dumps(preview_model.build_scene(preset, values))
            self.assertLess(len(payload), 32000, preset.name)

    def test_invalid_params_flag_the_scene(self):
        preset = presets.REGISTRY['Round Hole Grid']
        params = preview_model.default_preview_params()
        params['hole_diameter'] = params['cell_size'] * 2
        scene = preview_model.build_scene(preset, params)
        self.assertFalse(scene['valid'])
        self.assertIn('Hole diameter', scene['message'])

    def test_default_callouts_reference_expressions(self):
        preset = presets.REGISTRY['Round Hole Grid']
        params = preview_model.default_preview_params()
        scene = preview_model.build_scene(preset, params)
        labels = [callout['label'] for callout in scene['callouts']]
        self.assertIn('40 mm', labels)   # cell pitch
        self.assertIn('20 mm', labels)   # hole diameter

    def test_radial_annotations_add_construction_circle(self):
        preset = presets.REGISTRY['Radial Spoke Pattern']
        params = preview_model.default_preview_params()
        scene = preview_model.build_scene(preset, params)
        kinds = [item['t'] for item in scene['construction']]
        self.assertIn('circle', kinds)
        self.assertTrue(scene['callouts'])

    def test_gallery_covers_every_preset(self):
        items = preview_model.build_gallery()
        self.assertEqual(
            [item['name'] for item in items],
            [preset.name for preset in presets.PRESETS if preset.slug != 'custom_dxf'],
        )
        for item in items:
            self.assertTrue(item['category'])
            self.assertTrue(item['scene']['shapes'], item['name'])
        payload = json.dumps({'selected': items[0]['name'], 'items': items})
        self.assertLess(len(payload), 300000)

    def test_expression_parsing(self):
        self.assertAlmostEqual(preview_model._expression_to_internal('40 mm', 'mm'), 4.0)
        self.assertAlmostEqual(
            preview_model._expression_to_internal('30 deg', 'deg'), math.radians(30.0)
        )


if __name__ == '__main__':
    unittest.main()
