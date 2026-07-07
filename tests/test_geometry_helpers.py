import pathlib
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


if __name__ == '__main__':
    unittest.main()
