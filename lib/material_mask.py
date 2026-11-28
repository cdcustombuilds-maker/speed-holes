"""Oriented planar material boundaries and cutter/clearance queries in sketch space."""
from lib.cutter_geometry import TOL, box_gap, line, point_gap, sampled_contour, segment_contacts
from lib.geometry_helpers import clearance_pieces, merge_overlapping_polygons, point_in_polygon, polygon_bounds
from lib.spatial_index import BoundsIndex
from lib.spec_clipping import polygon_area


class MaterialMask:
    def __init__(self, loops):
        self.loops = loops
        self.areas = [polygon_area(loop) for loop in loops]
        self.rings = BoundsIndex([polygon_bounds(loop) for loop in loops])
        self.edges = [line(p, loop[(i+1) % len(loop)]) for loop in loops for i, p in enumerate(loop)]
        self.segments = BoundsIndex([polygon_bounds([edge['start'], edge['end']]) for edge in self.edges])

    def contains(self, point):
        return sum(1 if self.areas[i] > 0 else -1 for i in self.rings.at_point(point)
                   if point_in_polygon(point, self.loops[i])) > 0

    def inset(self, external, internal, exclusions, checkpoint=None):
        pieces = list(exclusions)
        for loop, area in zip(self.loops, self.areas):
            pieces.extend(clearance_pieces(loop, external if area > 0 else internal, closed=True))
        if not pieces:
            return self
        index = BoundsIndex([polygon_bounds(piece) for piece in pieces])
        def usable(p):
            return self.contains(p) and not any(point_in_polygon(p, pieces[i]) for i in index.at_point(p))
        loops = merge_overlapping_polygons(self.loops+pieces, contains=usable, checkpoint=checkpoint)
        return MaterialMask(loops)

    def relation(self, outline):
        """Classify all cutter contours, including protected boundaries entirely inside one."""
        touching = False
        for i in self.segments.query(outline.bounds):
            edge, box = self.edges[i], self.segments.bounds[i]
            a, b = edge['start'], edge['end']
            cuts = []
            nearby = []
            for curve, bounds in outline.curves:
                if box_gap(bounds, box) <= TOL:
                    nearby.append(curve)
                    cuts.extend(segment_contacts(edge, curve))
            touching = touching or bool(cuts)
            stops = sorted([0., *cuts, 1.])
            for lo, hi in zip(stops, stops[1:]):
                if hi-lo <= 1e-12:
                    continue
                t = (lo+hi)/2
                mid = (a[0]+t*(b[0]-a[0]), a[1]+t*(b[1]-a[1]))
                if outline.contains(mid) and all(point_gap(mid, c) > TOL for c in nearby):
                    return 'partial'
        point = outline.interior_point() if touching else outline.sample_point()
        return 'inside' if self.contains(point) else 'outside'

    def covered_area(self, outline, area):
        relation = self.relation(outline)
        if relation != 'partial':
            return area if relation == 'inside' else 0.
        # Borderless cuts may overrun the selected material. Only the crossing
        # profiles need a sampled planar intersection for the area estimate.
        contours = [sampled_contour(c) for c in outline.contours]
        def inside(p):
            return self.contains(p) and sum(point_in_polygon(p, c) for c in contours) % 2
        nearby = [self.loops[i] for i in self.rings.query(outline.bounds)]
        result = merge_overlapping_polygons(nearby+contours, contains=inside)
        return sum(polygon_area(loop) for loop in result)
