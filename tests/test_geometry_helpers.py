import pathlib
import math
import json
import random
import sys
import types
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.modules.setdefault('adsk', types.SimpleNamespace())
sys.modules.setdefault('adsk.core', types.SimpleNamespace())
sys.modules.setdefault('adsk.fusion', types.SimpleNamespace())

from lib.geometry_helpers import (  # noqa: E402
    buffer_polygon_outward,
    merge_overlapping_polygons,
    polygon_area,
    point_in_face_region,
    point_in_prepared_face_region,
    prepare_face_region,
)


def square(x, y, size):
    return [
        (x, y),
        (x + size, y),
        (x + size, y + size),
        (x, y + size),
    ]


class PreparedFaceRegionTests(unittest.TestCase):
    def assert_matches_original(self, region, point, margin, internal_margin, internal_borders=True):
        prepared = prepare_face_region(
            region,
            margin,
            internal_margin if internal_borders else 0.0,
            1.0,
        )
        self.assertEqual(
            point_in_face_region(
                point,
                region,
                margin,
                internal_margin if internal_borders else 0.0,
                internal_borders,
            ),
            point_in_prepared_face_region(point, prepared, internal_borders),
            point,
        )

    def test_prepared_region_matches_original_for_basic_cases(self):
        region = {
            'outer': square(0.0, 0.0, 10.0),
            'holes': [square(4.0, 4.0, 2.0)],
            'bounds': (0.0, 0.0, 10.0, 10.0),
            'fallback': False,
        }
        cases = [
            (5.0, 5.0),
            (2.0, 2.0),
            (0.25, 5.0),
            (3.8, 5.0),
            (11.0, 5.0),
        ]
        for point in cases:
            self.assert_matches_original(region, point, 0.5, 0.25)

    def test_prepared_region_matches_original_with_many_internal_loops(self):
        holes = []
        for row in range(8):
            for column in range(8):
                holes.append(square(1.0 + column, 1.0 + row, 0.25))
        region = {
            'outer': square(0.0, 0.0, 12.0),
            'holes': holes,
            'bounds': (0.0, 0.0, 12.0, 12.0),
            'fallback': False,
        }
        for point in (
            (1.1, 1.1),
            (1.3, 1.1),
            (1.5, 1.1),
            (4.6, 6.6),
            (10.0, 10.0),
            (0.2, 6.0),
        ):
            self.assert_matches_original(region, point, 0.2, 0.15)

    def test_internal_borders_disabled_still_rejects_hole_interior(self):
        region = {
            'outer': square(0.0, 0.0, 10.0),
            'holes': [square(4.0, 4.0, 2.0)],
            'bounds': (0.0, 0.0, 10.0, 10.0),
            'fallback': False,
        }
        self.assert_matches_original(region, (5.0, 5.0), 0.0, 0.5, False)
        self.assert_matches_original(region, (3.8, 5.0), 0.0, 0.5, False)

    def test_merged_keepout_preserves_material_islands(self):
        region = {
            'outer': square(-5, -5, 10),
            'holes': [],
            'hole_groups': [[square(0, 0, 4), list(reversed(square(1, 1, 2)))]],
            'bounds': (-5, -5, 5, 5),
            'fallback': False,
        }
        self.assertFalse(point_in_face_region((0.5, 0.5), region))
        self.assertTrue(point_in_face_region((2, 2), region))
        prepared = prepare_face_region(region, 0.0, 0.0, 1.0)
        self.assertFalse(point_in_prepared_face_region((0.5, 0.5), prepared))
        self.assertTrue(point_in_prepared_face_region((2, 2), prepared))


class PolygonUnionTests(unittest.TestCase):
    def test_buffer_near_coincident_intersections_under_transforms(self):
        fixture = json.loads((ROOT / 'tests/fixtures/near_coincident_buffer.json').read_text())
        for scale, angle, tx, ty, mirror in (
            (1, 0, 0, 0, 1), (1, 0, 100, -100, 1),
            (1, math.pi / 2, 0, 0, -1), (.1, .37, -12, 15, 1),
            (10, -.81, 500, 100, -1), (1, math.pi / 8, .0000002, 0, 1),
        ):
            points = [(tx + scale * (mirror*x*math.cos(angle)-y*math.sin(angle)),
                       ty + scale * (mirror*x*math.sin(angle)+y*math.cos(angle)))
                      for x, y in fixture['points']]
            for margin in (.2, .5, 1):
                with self.subTest(scale=scale, angle=angle, mirror=mirror, margin=margin):
                    loops = buffer_polygon_outward(points, margin * scale)
                    self.assertEqual(sum(polygon_area(loop) > 0 for loop in loops), 1)
                    self.assertGreater(sum(polygon_area(loop) for loop in loops), abs(polygon_area(points)))

    def test_small_real_gap_is_not_joined(self):
        for gap in (1.0e-5, 1.0e-4, .01):
            loops = merge_overlapping_polygons([square(0, 0, 1), square(1+gap, 0, 1)])
            self.assertEqual(len(loops), 2)
            self.assertAlmostEqual(sum(polygon_area(loop) for loop in loops), 2)

    def test_rectangle_unions_match_independent_area_oracle(self):
        rng = random.Random(739)
        for case in range(20):
            boxes = [(rng.randrange(10), rng.randrange(10), rng.randrange(1, 5), rng.randrange(1, 5))
                     for _ in range(12)]
            # Integer rectangles: count occupied unit cells, independently of
            # polygon clipping, winding, snapping or the union implementation.
            cells = {(x+i, y+j) for x, y, w, h in boxes for i in range(w) for j in range(h)}
            polygons = [[(x, y), (x+w, y), (x+w, y+h), (x, y+h)] for x, y, w, h in boxes]
            for reverse in (False, True):
                inputs = [list(reversed(p)) for p in reversed(polygons)] if reverse else polygons
                loops = merge_overlapping_polygons(inputs)
                self.assertAlmostEqual(sum(polygon_area(loop) for loop in loops), len(cells), places=6)

    @staticmethod
    def square(x, y, size):
        return square(x, y, size)

    def test_overlapping_loops_merge_to_one_outline(self):
        loops = merge_overlapping_polygons([
            self.square(0, 0, 2), self.square(1, 0, 2),
        ])
        self.assertEqual(len(loops), 1)
        self.assertAlmostEqual(abs(polygon_area(loops[0])), 6.0)

    def test_shared_edge_loops_merge_without_internal_seam(self):
        loops = merge_overlapping_polygons([
            self.square(0, 0, 2), self.square(2, 0, 2),
        ])
        self.assertEqual(len(loops), 1)
        self.assertAlmostEqual(abs(polygon_area(loops[0])), 8.0)

    def test_disjoint_loops_stay_separate(self):
        loops = merge_overlapping_polygons([
            self.square(0, 0, 2), self.square(4, 0, 2),
        ])
        self.assertEqual(len(loops), 2)
        self.assertAlmostEqual(sum(abs(polygon_area(loop)) for loop in loops), 8.0)

    def test_nested_loop_is_removed_from_union_boundary(self):
        loops = merge_overlapping_polygons([
            self.square(0, 0, 4), self.square(1, 1, 1),
        ])
        self.assertEqual(len(loops), 1)
        self.assertAlmostEqual(abs(polygon_area(loops[0])), 16.0)

    def test_union_of_overlapping_keepouts_preserves_enclosed_material(self):
        rectangles = [
            [(0, 0), (4, 0), (4, 1), (0, 1)],
            [(3, 1), (4, 1), (4, 3), (3, 3)],
            [(0, 3), (4, 3), (4, 4), (0, 4)],
            [(0, 1), (1, 1), (1, 3), (0, 3)],
        ]
        loops = merge_overlapping_polygons(rectangles)
        self.assertEqual(len(loops), 2)
        self.assertAlmostEqual(sum(polygon_area(loop) for loop in loops), 12.0)
        region = {
            'outer': square(-1, -1, 6),
            'holes': [],
            'hole_groups': [loops],
            'bounds': (-1, -1, 5, 5),
        }
        self.assertFalse(point_in_face_region((0.5, 0.5), region))
        self.assertTrue(point_in_face_region((2, 2), region))

    def test_self_crossing_zero_signed_area_loop_is_rejected(self):
        bow_tie = [(0, 0), (2, 2), (0, 2), (2, 0)]
        with self.assertRaisesRegex(ValueError, 'self-intersects'):
            merge_overlapping_polygons([bow_tie])

    def test_outward_buffer_of_square_is_conservative(self):
        loops = buffer_polygon_outward(self.square(0, 0, 2), 0.5)
        self.assertEqual(len(loops), 1)
        bounds = (
            min(point[0] for point in loops[0]),
            min(point[1] for point in loops[0]),
            max(point[0] for point in loops[0]),
            max(point[1] for point in loops[0]),
        )
        self.assertLessEqual(bounds[0], -0.5)
        self.assertLessEqual(bounds[1], -0.5)
        self.assertGreaterEqual(bounds[2], 2.5)
        self.assertGreaterEqual(bounds[3], 2.5)

    def test_concave_buffer_is_closed_and_preserves_the_notch(self):
        concave = [(0, 0), (4, 0), (4, 1), (1, 1), (1, 4), (0, 4)]
        loops = buffer_polygon_outward(concave, 0.25)
        self.assertEqual(len(loops), 1)
        self.assertGreater(abs(polygon_area(loops[0])), abs(polygon_area(concave)))

    def test_curved_many_vertex_boundary_buffers_as_one_closed_loop(self):
        curved_text_outline = []
        for index in range(96):
            angle = 2.0 * math.pi * index / 96
            radius = 5.0 + 0.35 * math.cos(5.0 * angle)
            curved_text_outline.append((
                radius * math.cos(angle),
                radius * 0.72 * math.sin(angle),
            ))
        loops = buffer_polygon_outward(curved_text_outline, 0.25)
        self.assertEqual(len(loops), 1)
        self.assertGreater(abs(polygon_area(loops[0])), abs(polygon_area(curved_text_outline)))

    def test_overlapping_buffers_join_into_one_keepout_boundary(self):
        loops = []
        for loop in (self.square(0, 0, 2), self.square(2.5, 0, 2)):
            loops.extend(buffer_polygon_outward(loop, 0.5))
        merged = merge_overlapping_polygons(loops)
        self.assertEqual(len(merged), 1)


if __name__ == '__main__':
    unittest.main()
