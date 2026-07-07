"""Pure smoke and geometry tests for every preset's spec generator."""

import math
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modifiers import presets  # noqa: E402
from modifiers.presets import Frame  # noqa: E402
from modifiers.presets._shared import sample_circle, sample_slot  # noqa: E402


BOUNDS = (-10.0, -10.0, 10.0, 10.0)

# Internal-unit (cm) equivalents of the registry defaults.
DEFAULT_PARAMS = {
    'cell_size': 4.0,
    'web_thickness': 0.6,
    'origin_offset_x': 0.0,
    'origin_offset_y': 0.0,
    'edge_margin': 2.0,
    'internal_borders': True,
    'internal_border_margin': 0.5,
    'rotation': 0.0,
    'tool_rotation': 0.0,
    'borderless': False,
    'allow_partial_cuts': False,
    'fill_small_holes': 20,
    'cut_depth': 'Selected wall',
    'hole_diameter': 2.0,
    'slot_length': 3.0,
    'slot_width': 1.0,
    'diamond_width': 2.8,
    'diamond_height': 2.0,
    'radial_inner_radius': 2.5,
    'radial_outer_radius': 10.0,
    'radial_spoke_width': 1.2,
    'radial_spoke_count': 12,
    'gradient_min_diameter': 0.8,
    'gradient_max_diameter': 2.8,
    'gradient_axis': 'Horizontal',
    'gradient_reverse': False,
    'gradient_layout': 'Square grid',
    'gradient_spacing': 'Fixed centres',
}


def make_frame(stop_after=500):
    return Frame(
        BOUNDS,
        BOUNDS,
        0.0,
        0.0,
        0.0,
        0.0,
        accept=lambda spec, sample: spec,
        stop_after=stop_after,
        candidate_limit=100000,
    )


def spec_sample_points(spec):
    if spec['type'] == 'circle':
        return sample_circle(spec['center'][0], spec['center'][1], spec['radius'], 24)
    if spec['type'] == 'slot':
        return sample_slot(
            spec['center'][0], spec['center'][1], spec['length'], spec['width'], spec['angle']
        )
    return spec['points']


def run_preset(name, overrides=None, stop_after=500):
    params = dict(DEFAULT_PARAMS)
    params['modifier_name'] = name
    if overrides:
        params.update(overrides)
    frame = make_frame(stop_after)
    presets.REGISTRY[name].generate_specs(frame, params)
    return frame.specs


class SpecGeneratorSmokeTests(unittest.TestCase):
    def test_every_preset_emits_finite_closed_shapes(self):
        for preset in presets.PRESETS:
            with self.subTest(preset=preset.name):
                specs = run_preset(preset.name)
                self.assertTrue(specs, preset.name)
                for spec in specs:
                    points = spec_sample_points(spec)
                    self.assertGreaterEqual(len(points), 3)
                    for x, y in points:
                        self.assertTrue(math.isfinite(x) and math.isfinite(y))

    def test_stop_after_caps_generation(self):
        specs = run_preset('Round Hole Grid', {'cell_size': 0.5}, stop_after=10)
        self.assertLessEqual(len(specs), 11)


class HoneycombEquivalenceTests(unittest.TestCase):
    """The unified pipeline must reproduce the retired _layout() geometry."""

    def test_hexagon_radius_and_staggered_pitch(self):
        specs = run_preset('Honeycomb Hex Pattern')
        cell = DEFAULT_PARAMS['cell_size']
        radius = (cell - DEFAULT_PARAMS['web_thickness']) / math.sqrt(3.0)
        row_pitch = math.sqrt(3.0) * 0.5 * cell
        centers = set()
        for spec in specs:
            self.assertEqual(spec['type'], 'polygon')
            points = spec['points']
            self.assertEqual(len(points), 6)
            cx = sum(p[0] for p in points) / 6.0
            cy = sum(p[1] for p in points) / 6.0
            for x, y in points:
                self.assertAlmostEqual(math.hypot(x - cx, y - cy), radius, places=9)
            centers.add((round(cx, 6), round(cy, 6)))
        # Origin-centred hexagon plus the offset first staggered row.
        self.assertIn((0.0, 0.0), centers)
        self.assertIn((round(cell * 0.5, 6), round(row_pitch, 6)), centers)

    def test_first_vertex_matches_legacy_start_angle(self):
        specs = run_preset('Honeycomb Hex Pattern')
        cell = DEFAULT_PARAMS['cell_size']
        radius = (cell - DEFAULT_PARAMS['web_thickness']) / math.sqrt(3.0)
        origin_spec = next(
            spec for spec in specs
            if abs(sum(p[0] for p in spec['points'])) < 1.0e-6
            and abs(sum(p[1] for p in spec['points'])) < 1.0e-6
        )
        first = origin_spec['points'][0]
        expected = (radius * math.cos(math.pi / 6.0), radius * math.sin(math.pi / 6.0))
        self.assertAlmostEqual(first[0], expected[0], places=9)
        self.assertAlmostEqual(first[1], expected[1], places=9)


class RadialAndGradientTests(unittest.TestCase):
    def test_radial_spokes_emit_requested_count(self):
        specs = run_preset('Radial Spoke Pattern')
        self.assertEqual(len(specs), DEFAULT_PARAMS['radial_spoke_count'])
        for spec in specs:
            self.assertEqual(spec['type'], 'slot')
            self.assertAlmostEqual(
                spec['length'],
                DEFAULT_PARAMS['radial_outer_radius'] - DEFAULT_PARAMS['radial_inner_radius'],
            )

    def test_gradient_sizes_follow_horizontal_axis(self):
        specs = run_preset('Gradient Hole Pattern')
        leftmost = min(specs, key=lambda spec: spec['center'][0])
        rightmost = max(specs, key=lambda spec: spec['center'][0])
        self.assertLess(leftmost['radius'], rightmost['radius'])

    def test_gradient_reverse_flips_the_ramp(self):
        specs = run_preset('Gradient Hole Pattern', {'gradient_reverse': True})
        leftmost = min(specs, key=lambda spec: spec['center'][0])
        rightmost = max(specs, key=lambda spec: spec['center'][0])
        self.assertGreater(leftmost['radius'], rightmost['radius'])

    def test_adaptive_gradient_respects_web_gap(self):
        specs = run_preset(
            'Gradient Hole Pattern', {'gradient_spacing': 'Follow hole size'}
        )
        self.assertTrue(specs)
        web = DEFAULT_PARAMS['web_thickness']
        circles = [spec for spec in specs if spec['type'] == 'circle']
        for index, first in enumerate(circles):
            for second in circles[index + 1:]:
                distance = math.hypot(
                    first['center'][0] - second['center'][0],
                    first['center'][1] - second['center'][1],
                )
                self.assertGreaterEqual(
                    distance,
                    first['radius'] + second['radius'] + web - 1.0e-6,
                )


if __name__ == '__main__':
    unittest.main()
