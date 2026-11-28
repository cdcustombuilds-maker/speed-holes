"""DXF parsing, portable persistence and cutter geometry regressions."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import custom_tools, dxf_tools, preview_model
from modifiers.presets import custom_dxf
from modifiers.presets._shared import Frame
from lib.analytic_curves import contour_area, curve_bounds, endpoint


def entity(kind, *pairs):
    return [(0, kind)] + list(pairs)


def poly(points, closed=True):
    pairs = [(70, int(closed))]
    for x, y in points:
        pairs.extend([(10, x), (20, y)])
    return entity('LWPOLYLINE', *pairs)


class CustomToolsTests(unittest.TestCase):
    def read(self, entities, units=4):
        pairs = [(0, 'SECTION'), (2, 'HEADER'), (9, '$INSUNITS'), (70, units),
                 (0, 'ENDSEC'), (0, 'SECTION'), (2, 'ENTITIES')] + entities + [(0, 'ENDSEC'), (0, 'EOF')]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.dxf'
            path.write_text(''.join(f'{c}\n{v}\n' for c, v in pairs))
            return dxf_tools.read_dxf(path)

    def rectangle(self):
        return poly([(0, 0), (20, 0), (20, 10), (0, 10)])

    def test_units_centering_and_source(self):
        for units, factor in [(4, .1), (1, 2.54), (5, 1), (0, .1)]:
            geometry = self.read(self.rectangle(), units)
            self.assertAlmostEqual(geometry['width'], 20*factor)
            self.assertAlmostEqual(geometry['height'], 10*factor)
            self.assertEqual(geometry['source'], 'test.dxf')
            self.assertEqual(geometry['unitless'], units == 0)
            self.assertAlmostEqual(sum(p[0] for p in geometry['loops'][0]), 0)

    def test_unordered_reversed_lines_form_closed_loop(self):
        data = self.read(entity('LINE', (10, 0), (20, 0), (11, 10), (21, 0)) +
                         entity('LINE', (10, 10), (20, 10), (11, 10), (21, 0)) +
                         entity('LINE', (10, 0), (20, 10), (11, 0), (21, 0)) +
                         entity('LINE', (10, 0), (20, 10), (11, 10), (21, 10)))
        self.assertEqual(len(data['loops']), 1)
        self.assertEqual(len(data['loops'][0]), 4)

    def test_circle_arc_and_bulge(self):
        circle = self.read(entity('CIRCLE', (10, 0), (20, 0), (40, 10)))
        self.assertGreater(len(circle['loops'][0]), 30)
        arcs = self.read(entity('ARC', (40, 10), (50, 0), (51, 180)) +
                         entity('ARC', (40, 10), (50, 180), (51, 360)))
        self.assertAlmostEqual(arcs['width'], circle['width'])
        bulged = self.read(entity('LWPOLYLINE', (70, 1), (10, -10), (20, 0), (42, 1),
                                 (10, 10), (20, 0), (42, 1)))
        self.assertAlmostEqual(bulged['width'], circle['width'])
        self.assertAlmostEqual(bulged['height'], circle['height'])
        self.assertEqual(circle['version'], 2)
        self.assertEqual([c['type'] for c in circle['contours'][0]], ['circle'])
        self.assertEqual([c['type'] for c in arcs['contours'][0]], ['arc', 'arc'])
        self.assertEqual([c['type'] for c in bulged['contours'][0]], ['arc', 'arc'])
        for data in (circle, arcs, bulged):
            self.assertAlmostEqual(contour_area(data['contours'][0]), math.pi, places=10)
            custom_tools.decode_geometry(json.dumps(data))

    def test_open_arc_entities_form_closed_native_contour_without_added_edges(self):
        # The line is first in the chain, forcing reversal of the semicircle.
        data = self.read(entity('ARC', (40,10),(50,0),(51,180)) +
                         entity('LINE', (10,10),(20,0),(11,-10),(21,0)))
        curves = data['contours'][0]
        self.assertEqual([c['type'] for c in curves], ['line', 'arc'])
        self.assertLess(curves[1]['sweep'], 0)
        self.assertAlmostEqual(contour_area(curves), math.pi/2, places=10)
        self.assertLess(math.dist(endpoint(curves[-1]), curves[0]['start']), 1e-10)
        with self.assertRaisesRegex(ValueError, 'open'):
            self.read(entity('ARC', (40,10),(50,0),(51,180)))

    def test_native_curve_bounds_include_extrema_between_samples(self):
        curve = {'type': 'arc', 'center': [0,0], 'start': [math.cos(.2), math.sin(.2)],
                 'radius': 1, 'sweep': 2.7}
        bounds = curve_bounds(curve)
        self.assertEqual(bounds[3], 1)

    def test_circle_pattern_has_one_native_curve_per_copy(self):
        params = preview_model.default_preview_params()
        params.update(custom_geometry=json.dumps(self.read(entity('CIRCLE', (40,10)))),
                      custom_width=.2, custom_gap_x=.1, custom_gap_y=.1)
        frame = Frame((-5,-5,5,5), (-5,-5,5,5), 0,0,0,.37, lambda spec, _: spec)
        custom_dxf.generate_specs(frame, params)
        self.assertGreater(len(frame.specs), 1000)
        for spec in frame.specs:
            self.assertEqual(spec['type'], 'curves')
            self.assertEqual(len(spec['contours']), 1)
            self.assertEqual(len(spec['contours'][0]), 1)
            self.assertEqual(spec['contours'][0][0]['type'], 'circle')
            self.assertAlmostEqual(spec['area'], math.pi*.1**2)

    def test_native_ring_retains_exact_hole_and_survives_library(self):
        geometry = self.read(entity('CIRCLE', (40,10)) + entity('CIRCLE', (40,5)))
        settings = {'custom_geometry': json.dumps(geometry)}
        with tempfile.TemporaryDirectory() as directory:
            custom_tools.save_tool('Ring', settings, directory)
            data = custom_tools.decode_geometry(custom_tools.list_tools(directory)[0]['settings']['custom_geometry'])
        self.assertEqual(data['contours'], geometry['contours'])
        params = preview_model.default_preview_params()
        params['custom_geometry'] = json.dumps(data)
        frame = Frame((0,0,0,0), (0,0,0,0), 0,0,0,0, lambda spec, _: spec, stop_after=0)
        custom_dxf.generate_specs(frame, params)
        self.assertEqual(len(frame.specs[0]['contours']), 2)
        self.assertAlmostEqual(frame.specs[0]['area'], math.pi*.75)
        scene = preview_model.build_scene(custom_dxf.PRESET, params)
        self.assertTrue(scene['valid'])
        self.assertEqual(scene['shapes'][0]['t'], 'curves')

    def test_old_polyline(self):
        pairs = entity('POLYLINE', (70, 1))
        for x, y in [(0,0), (10,0), (10,10), (0,10)]:
            pairs += entity('VERTEX', (10,x), (20,y))
        pairs += entity('SEQEND')
        self.assertEqual(len(self.read(pairs)['loops'][0]), 4)

    def test_nested_islands_and_disconnected_regions(self):
        data = self.read(poly([(0,0),(30,0),(30,30),(0,30)]) +
                         poly([(5,5),(25,5),(25,25),(5,25)]) +
                         poly([(10,10),(20,10),(20,20),(10,20)]) +
                         poly([(40,0),(50,0),(50,10),(40,10)]))
        groups = dxf_tools.regions(data['loops'])
        self.assertEqual(len(groups), 3)
        self.assertEqual(sorted(len(holes) for _, holes in groups), [0,0,1])

    def test_bad_geometry_is_rejected_without_partial_import(self):
        cases = [
            (entity('LINE', (10,0),(20,0),(11,10),(21,10)), 'open'),
            (self.rectangle()+entity('SPLINE'), 'Unsupported'),
            (poly([(0,0),(10,10),(0,10),(10,0)]), 'cross'),
            (self.rectangle()+poly([(10,0),(30,0),(30,10),(10,10)]), 'cross'),
            (entity('CIRCLE', (40,10),(230,-1)), 'normal'),
            (entity('LINE', (30,1)), 'Z=0'),
        ]
        for entities, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.read(entities)

    def test_library_roundtrip_does_not_need_source_dxf(self):
        geometry = self.read(self.rectangle())
        settings = {'custom_geometry': json.dumps(geometry), 'custom_width': '35 mm', 'custom_gap_x': '4 mm'}
        with tempfile.TemporaryDirectory() as directory:
            first = custom_tools.save_tool('My cutter', settings, directory)
            second = custom_tools.save_tool('My cutter', settings, directory)
            self.assertNotEqual(first['id'], second['id'])
            restored = custom_tools.list_tools(directory)
            self.assertEqual(len(restored), 2)
            self.assertEqual(restored[0]['settings'], dict(settings, custom_name='My cutter'))
            (Path(directory)/'broken.json').write_text('{bad')
            self.assertEqual(len(custom_tools.list_tools(directory)), 2)

    def test_library_update_rename_replace_and_remove_keep_other_entries(self):
        original = {'custom_geometry': json.dumps(self.read(self.rectangle())), 'custom_width': '20 mm'}
        replacement = {'custom_geometry': json.dumps(self.read(entity('CIRCLE', (40,10)))), 'custom_width': '30 mm'}
        feature_snapshot = json.loads(json.dumps(original))
        with tempfile.TemporaryDirectory() as directory:
            tool = custom_tools.save_tool('Original', original, directory)
            other = custom_tools.save_tool('Other', original, directory)
            updated = custom_tools.update_tool(tool['id'], 'Renamed', replacement, directory)
            self.assertEqual(updated['id'], tool['id'])
            self.assertEqual(len(custom_tools.list_tools(directory)), 2)
            loaded = custom_tools.load_tool(tool['id'], directory)
            self.assertEqual(loaded['name'], 'Renamed')
            self.assertEqual(loaded['settings']['custom_name'], 'Renamed')
            self.assertEqual(loaded['settings']['custom_geometry'], replacement['custom_geometry'])
            self.assertEqual(custom_tools.load_tool(other['id'], directory)['name'], 'Other')
            custom_tools.remove_tool(tool['id'], directory)
            self.assertEqual([entry['id'] for entry in custom_tools.list_tools(directory)], [other['id']])
            with self.assertRaisesRegex(ValueError, 'no longer available'):
                custom_tools.update_tool(tool['id'], 'Resurrected', original, directory)
        self.assertEqual(original, feature_snapshot)

    def test_library_failed_update_preserves_saved_entry(self):
        settings = {'custom_geometry': json.dumps(self.read(self.rectangle()))}
        with tempfile.TemporaryDirectory() as directory:
            tool = custom_tools.save_tool('Keep me', settings, directory)
            with patch.object(custom_tools.os, 'replace', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    custom_tools.update_tool(tool['id'], 'Changed', settings, directory)
            self.assertEqual(custom_tools.load_tool(tool['id'], directory), tool)
            self.assertFalse(list(Path(directory).glob('*.tmp')))
            for bad_id in ('../outside', '', None, 'not-a-tool'):
                with self.subTest(bad_id=bad_id), self.assertRaises(ValueError):
                    custom_tools.remove_tool(bad_id, directory)
            self.assertEqual(custom_tools.load_tool(tool['id'], directory), tool)

    def test_scaling_rotation_spacing_and_live_preview(self):
        params = preview_model.default_preview_params()
        params['custom_geometry'] = json.dumps(self.read(self.rectangle()))
        params.update(custom_width=4, custom_gap_x=1, custom_gap_y=2, tool_rotation=math.pi/2)
        frame = Frame((-8,-8,8,8), (-8,-8,8,8), 0,0,0,math.pi/2, lambda spec, _: spec)
        custom_dxf.generate_specs(frame, params)
        points = frame.specs[0]['points']
        self.assertAlmostEqual(max(p[0] for p in points)-min(p[0] for p in points), 2)
        self.assertAlmostEqual(max(p[1] for p in points)-min(p[1] for p in points), 4)
        scene = preview_model.build_scene(custom_dxf.PRESET, params)
        self.assertTrue(scene['valid'], scene['message'])
        params['custom_width'] = 6
        changed = preview_model.build_scene(custom_dxf.PRESET, params)
        self.assertNotEqual(scene['shapes'], changed['shapes'])


if __name__ == '__main__':
    unittest.main()
