"""Fabrication regressions in centimetres, using the same planner as Fusion."""
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from test_runtime_regressions import adsk, command, PatternLibraryModifier
from lib import geometry_helpers as geometry
from lib.analytic_curves import endpoint
from lib.cutter_geometry import Outline, curved_spec, minimum_web, polygon_contour, spec_contours
from lib.material_mask import MaterialMask
from lib.preview_model import build_scene, default_preview_params
from modifiers.presets import preset_for


def rectangle(x, y, u, v):
    return [(x,y), (u,y), (u,v), (x,v)]


def outline(points):
    return Outline([polygon_contour(points)])


def circle(center, radius):
    return Outline(spec_contours(dict(type='circle', center=center, radius=radius)))


class FabricationTests(unittest.TestCase):
    def test_fastener_inside_cutter_and_strip_crossing_without_inside_corners(self):
        mask = MaterialMask([rectangle(0,0,10,10), rectangle(4.2,4.2,4.5,4.5)[::-1]])
        self.assertEqual(mask.relation(outline(rectangle(3,3,7,7))), 'partial')
        strip = MaterialMask([rectangle(0,-.5,10,.5)])
        cutter = outline(rectangle(3,-1,5,1))
        self.assertEqual(strip.relation(cutter), 'partial')
        self.assertAlmostEqual(strip.covered_area(cutter, 4), 2)

    def test_tangent_opening_fits_without_partial_cuts(self):
        mask = MaterialMask([rectangle(-1,-1,1,1)])
        self.assertEqual(mask.relation(circle((0,0),1)), 'inside')
        self.assertEqual(mask.relation(circle((2,0),1)), 'outside')
        self.assertEqual(mask.relation(outline(rectangle(-1,-1,1,1))), 'inside')

    def test_internal_boundary_between_circle_samples(self):
        theta = math.pi/48
        p = (math.cos(theta)*.9999, math.sin(theta)*.9999)
        hole = rectangle(p[0]-.00001, p[1]-.00001, p[0]+.00001, p[1]+.00001)
        mask = MaterialMask([rectangle(-3,-3,3,3), hole[::-1]])
        self.assertEqual(mask.relation(circle((0,0),1)), 'partial')

    def test_selected_pad_fills_split_and_preserves_a_nested_hole(self):
        outer, pad, bore = rectangle(0,0,10,10), rectangle(2,2,8,8), rectangle(4,4,6,6)
        def region(loop, holes):
            return dict(outer=loop, outers=[loop], holes=holes, bounds=geometry.polygon_bounds(loop))
        with patch.object(geometry, 'face_outline_in_sketch', side_effect=[region(outer,[pad]),region(pad,[bore])]):
            combined = geometry.faces_outline_in_sketch([1,2],None)
        mask = MaterialMask(combined['material_loops'])
        self.assertTrue(mask.contains((3,3)))
        self.assertFalse(mask.contains((5,5)))
        self.assertEqual(sum(mask.areas), 96)

    def test_collapsed_neck_splits_into_two_material_regions(self):
        loop = [(0,0),(3,0),(3,1),(5,1),(5,0),(8,0),(8,3),(5,3),(5,2),(3,2),(3,3),(0,3)]
        mask = MaterialMask([loop]).inset(.6,0,[])
        self.assertEqual(len(mask.loops), 2)
        self.assertFalse(mask.contains((4,1.5)))
        self.assertTrue(mask.contains((1.5,1.5)))

    def test_keepouts_have_independent_clearance_and_rounded_ends(self):
        pieces = geometry.clearance_pieces([(0,0),(3,0)],.3)
        pieces += geometry.clearance_pieces([(4,2)],.8)
        mask = MaterialMask([rectangle(-5,-5,8,8)]).inset(0,0,pieces)
        for point in ((1,.25),(3.2,.1),(4,2.7)):
            self.assertFalse(mask.contains(point))
        self.assertTrue(mask.contains((1,.4)))

    def test_rotated_square_reports_web_and_identifies_overlap(self):
        params = default_preview_params()
        preset = preset_for('Square Grid')
        sharp = build_scene(preset, params)
        self.assertAlmostEqual(sharp['min_web'], .6)
        params['tool_rotation'] = math.pi/4
        rotated = build_scene(preset, params)
        self.assertFalse(rotated['valid'])
        self.assertIn('overlap',rotated['message'])

    def test_exact_circle_and_slot_gap(self):
        s = Outline(spec_contours(dict(type='slot',center=(0,0),length=4,width=2,angle=0)))
        self.assertAlmostEqual(minimum_web([s,circle((3,2),1)]), math.sqrt(8)-2)
        self.assertEqual(minimum_web([s,circle((1,0),.2)]), 0.)

    def test_fillet_radius_area_and_closure_with_both_windings(self):
        for points in (rectangle(0,0,3,2),rectangle(0,0,3,2)[::-1]):
            spec = curved_spec(polygon_contour(points,.2))
            self.assertAlmostEqual(spec['area'], 6-(4-math.pi)*.2**2)
            contour = spec['contours'][0]
            for i, curve in enumerate(contour):
                self.assertLess(math.dist(endpoint(curve),contour[(i+1)%len(contour)]['start']),1e-8)
            with self.assertRaisesRegex(ValueError,'too large'):
                polygon_contour(points,1.1)

    def test_fillet_previews_and_invalid_tip(self):
        names = ('Square Grid','Honeycomb Hex Pattern','Diamond Mesh','Hexagon Hole Grid',
                 'Triangle Mesh','Cross Grid','Teardrop Holes')
        for name in names:
            scene = build_scene(preset_for(name), {'fillet_radius':.1})
            self.assertTrue(scene['valid'], (name,scene['message']))
            self.assertTrue(all(s['t']=='curves' for s in scene['shapes']))
            if name=='Cross Grid':
                arcs = [c for c in scene['shapes'][0]['contours'][0] if c['type']=='arc']
                self.assertTrue(any(c['sweep'] < 0 for c in arcs))
        scene = build_scene(preset_for('Teardrop Holes'), {'fillet_radius':2})
        self.assertFalse(scene['valid'])

    def test_hidden_web_does_not_block_round_grid(self):
        params = default_preview_params()
        params.update(modifier_name='Round Hole Grid', cell_size=.5, hole_diameter=.3)
        PatternLibraryModifier().validate({},params)
        self.assertTrue(build_scene(preset_for(params['modifier_name']),params)['valid'])

    def test_sheet_metal_rule_and_dangling_edit_references(self):
        native = NS(body=NS(isSheetMetal=True, parentComponent=NS(activeSheetMetalRule=NS(thickness=NS(value=.3)))))
        self.assertEqual(PatternLibraryModifier()._wall_thickness(NS(nativeObject=native)),.3)
        face = NS(body=object())
        design = NS(findEntityByToken=lambda token: {'one':[face], 'lost':[], 'split':[face,face]}[token])
        target = {'metadata': {'pattern_face_tokens':['one','lost'], 'additional_body_tokens':['split']}}
        with patch.object(command,'active_design',return_value=design):
            restored = command._edit_target_entities(target)
        self.assertEqual(target['repair_counts'], {'pattern_faces':2,'additional_bodies':1})
        self.assertEqual(restored['pattern_faces'],[face])
