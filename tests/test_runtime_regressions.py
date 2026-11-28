"""Geometry and command lifecycle regression tests using a small Fusion API fake."""
import pathlib
import random
import sys
import types
import unittest
import tempfile
import json
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
adsk = sys.modules.setdefault('adsk', types.SimpleNamespace())
adsk.core = sys.modules.setdefault('adsk.core', types.SimpleNamespace())
adsk.fusion = sys.modules.setdefault('adsk.fusion', types.SimpleNamespace())
for name in ('CommandCreatedEventHandler', 'CommandEventHandler', 'HTMLEventHandler',
             'ValidateInputsEventHandler', 'InputChangedEventHandler'):
    setattr(adsk.core, name, type(name, (), {}))
adsk.core.CommandTerminationReason = types.SimpleNamespace(CompletedTerminationReason=1)

from lib.geometry_helpers import _region_has_area, merge_overlapping_polygons, polygon_area
from lib.spatial_index import BoundsIndex
from lib.material_mask import MaterialMask
from lib.cutter_geometry import Outline, spec_contours
from lib.preview_model import default_preview_params
from modifiers.presets import Frame
from modifiers.pattern_library import PatternLibraryModifier
from modifiers import pattern_library
from commands import speed_holes_command as command


class GeometryRegressions(unittest.TestCase):
    def test_custom_curves_draw_native_entities_not_sample_polylines(self):
        lines, arcs, circles = Mock(), Mock(), Mock()
        sketch = types.SimpleNamespace(sketchCurves=types.SimpleNamespace(
            sketchLines=lines, sketchArcs=arcs, sketchCircles=circles))
        curves = [{'type': 'circle', 'center': [0,0], 'radius': 2},
                  {'type': 'arc', 'center': [5,0], 'radius': 1, 'start': [6,0], 'sweep': -3.14159},
                  {'type': 'line', 'start': [4,0], 'end': [6,0]}]
        spec = {'type': 'curves', 'points': [(0,0)]*1000, 'contours': [[curves[0]], curves[1:]], 'area': 10}
        engine = PatternLibraryModifier()
        with patch.object(adsk.core, 'Point3D', types.SimpleNamespace(create=lambda x,y,z: (x,y,z)), create=True):
            engine._draw_spec(sketch, spec)
        circles.addByCenterRadius.assert_called_once_with((0,0,0), 2)
        arcs.addByCenterStartSweep.assert_called_once_with((5,0,0), (6,0,0), -3.14159)
        lines.addByTwoPoints.assert_called_once_with((4,0,0), (6,0,0))
        self.assertEqual(engine._spec_curve_count(spec), 3)
        self.assertEqual(engine._spec_area(spec), 10)

    def test_custom_islands_are_not_cut_including_borderless_mode(self):
        outer = [(0,0),(10,0),(10,10),(0,10)]
        hole = [(2,2),(8,2),(8,8),(2,8)]
        island = [(4,4),(6,4),(6,6),(4,6)]
        profiles = [types.SimpleNamespace(center=p) for p in [(1,1),(3,3),(5,5),(20,20)]]
        sketch = types.SimpleNamespace(profiles=types.SimpleNamespace(count=len(profiles), item=lambda i: profiles[i]))
        class Collection(list):
            def add(self, value):
                self.append(value)
        engine = PatternLibraryModifier()
        specs = [{'type':'polygon','points':outer,'holes':[hole]}, {'type':'polygon','points':island}]
        material = MaterialMask([[(-1,-1),(11,-1),(11,11),(-1,11)]])
        plan = dict(specs=specs, outlines=[Outline(spec_contours(s)) for s in specs],
                    boundary=None, material=material, min_web=2, gross_area=144)
        for p in profiles:
            p.areaProperties = lambda accuracy: types.SimpleNamespace(area=1)
        for borderless in (False, True):
            with patch.object(adsk.core, 'ObjectCollection', types.SimpleNamespace(create=Collection), create=True), \
                    patch.object(adsk.fusion, 'CalculationAccuracy', types.SimpleNamespace(HighCalculationAccuracy=1), create=True), \
                    patch.object(engine, '_profile_center', side_effect=lambda p: p.center):
                selected, _ = engine._solved_profiles(sketch, {}, {'borderless':borderless}, plan)
                self.assertEqual(selected, [profiles[0], profiles[2]])

    def test_explicit_preview_allows_large_curve_counts(self):
        engine = PatternLibraryModifier()
        self.assertIsNone(engine.preview_block_reason(100, 80000, manual=True))
        self.assertIsNone(engine.preview_block_reason(1500, 80000, manual=True))
        self.assertIsNone(engine.preview_block_reason(100000, 8000000, manual=True))
        self.assertIsNone(engine.preview_block_reason(100000, 8000000))

    def test_plan_counts_merged_boundary_curves_once(self):
        engine = PatternLibraryModifier()
        sketch = types.SimpleNamespace(transform=types.SimpleNamespace(asArray=lambda: [1]))
        loop = [(-8,-8), (8,-8), (8,8), (-8,8)]
        region = dict(material_loops=[loop], bounds=(-8,-8,8,8))
        params = default_preview_params()
        params.update(modifier_name='Round Hole Grid', allow_partial_cuts=True, edge_margin=0)
        for outline_only in (False, True):
            with patch.object(pattern_library, 'faces_outline_in_sketch', return_value=region):
                plan = engine._build_plan({'face': types.SimpleNamespace(area=256)}, params, sketch, outline_only)
            self.assertEqual(plan['complexity'], len(plan['specs']) + (0 if outline_only else 4))
            if not outline_only:
                self.assertIs(plan['boundary']['drawing_loops'], plan['usable'].loops)

    def test_narrow_concave_face_has_area(self):
        outer = [(0, 0), (10, 0), (10, 1), (1, 1), (1, 10), (0, 10)]
        self.assertTrue(_region_has_area({'outer': outer, 'holes': []}))

    def test_narrow_ring_has_area(self):
        outer = [(0, 0), (10, 0), (10, 10), (0, 10)]
        hole = [(0.1, 0.1), (9.9, 0.1), (9.9, 9.9), (0.1, 9.9)]
        self.assertTrue(_region_has_area({'outer': outer, 'holes': [hole]}))
        self.assertFalse(_region_has_area({'outer': outer, 'holes': [outer]}))

    def test_index_matches_brute_force_including_boundaries(self):
        rng = random.Random(19)
        bounds = [(x, y, x + w, y + h) for x, y, w, h in
                  [(rng.random()*100, rng.random()*100, rng.random()*9, rng.random()*9)
                   for _ in range(150)]]
        index = BoundsIndex(bounds)
        points = [(b[0], b[1]) for b in bounds] + [(50, 50), (-1, -1)]
        for x, y in points:
            expected = {i for i, b in enumerate(bounds) if b[0] <= x <= b[2] and b[1] <= y <= b[3]}
            self.assertEqual(set(index.at_point((x, y))), expected)

    def test_disconnected_union_preserves_every_piece(self):
        squares = [[(x*2, 0), (x*2+1, 0), (x*2+1, 1), (x*2, 1)] for x in range(100)]
        loops = merge_overlapping_polygons(squares)
        self.assertEqual(len(loops), 100)
        self.assertAlmostEqual(sum(polygon_area(loop) for loop in loops), 100, places=4)

    def test_rejected_candidates_still_hit_budget(self):
        for radial in (False, True):
            frame = Frame((-10, -10, 10, 10), (-10, -10, 10, 10), 0, 0, 0, 0,
                          lambda *_: None, stop_after=1500, candidate_limit=20)
            centers = frame.radial_centers(0.01) if radial else frame.grid_centers(.01, .01)
            with self.assertRaisesRegex(ValueError, 'Too many candidate'):
                for center, *_ in centers:
                    frame.emit({'center': center}, [])

    def test_profile_uses_interior_point_not_box_center(self):
        engine = PatternLibraryModifier()
        profile = types.SimpleNamespace(face=types.SimpleNamespace(
            pointOnFace=types.SimpleNamespace(x=.5, y=5)))
        self.assertEqual(engine._profile_center(profile), (.5, 5))

    def test_small_fragment_with_full_bounds_is_rejected(self):
        engine = PatternLibraryModifier()
        shape = [(0,0),(10,0),(10,10),(0,10)]
        spec = {'type':'polygon', 'points':shape}
        profile = types.SimpleNamespace(areaProperties=lambda accuracy: types.SimpleNamespace(area=5))
        sketch = types.SimpleNamespace(profiles=types.SimpleNamespace(count=1, item=lambda i:profile))
        mask = MaterialMask([shape])
        plan = dict(specs=[spec], outlines=[Outline(spec_contours(spec))],
                    boundary=True, usable=mask, material=mask, gross_area=100)
        with patch.object(adsk.core, 'ObjectCollection', types.SimpleNamespace(create=list), create=True), \
                patch.object(adsk.fusion, 'CalculationAccuracy', types.SimpleNamespace(HighCalculationAccuracy=1), create=True), \
                patch.object(engine, '_profile_center', return_value=(5,5)):
            profiles, stats = engine._solved_profiles(sketch, {}, {'borderless':False, 'fill_small_holes':20}, plan)
            self.assertEqual(profiles, [])
            self.assertEqual(stats['open_percent'], 0)


class LifecycleRegressions(unittest.TestCase):
    def test_library_actions_target_loaded_entry_and_detach_after_removal(self):
        settings = {'custom_name': 'Renamed', 'modifier_name': 'Custom DXF',
                    'custom_geometry': '{"version":1,"loops":[[[0,0],[2,0],[2,1],[0,1]]]}'}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(command.custom_tools, 'library_path', return_value=pathlib.Path(directory)), \
                patch.object(command, '_operation_progress', None), \
                patch.object(command, '_custom_library_id', None), \
                patch.object(command, '_settings_from_inputs', return_value=settings), \
                patch.object(command, '_tool_preview_values', return_value=({}, {})), \
                patch.object(command, 'preset_for', return_value=types.SimpleNamespace(validate=lambda _: None)), \
                patch.object(command, '_send_tool_scene'), \
                patch.object(command, '_send_custom_library'):
            tool = command.custom_tools.save_tool('Original', settings)
            other = command.custom_tools.save_tool('Other', settings)
            command._custom_library_id = tool['id']
            with self.assertRaisesRegex(ValueError, 'Load the saved tool'):
                command._custom_tool_action(object(), 'removeCustomTool', json.dumps({'id': other['id']}))
            command._custom_tool_action(object(), 'updateCustomTool', json.dumps({'id': tool['id']}))
            self.assertEqual(command.custom_tools.load_tool(tool['id'])['name'], 'Renamed')
            self.assertEqual(command._custom_library_id, tool['id'])
            command._custom_tool_action(object(), 'removeCustomTool', json.dumps({'id': tool['id']}))
            self.assertIsNone(command._custom_library_id)
            self.assertEqual(command.custom_tools.load_tool(other['id'])['name'], 'Other')
            self.assertEqual(settings['custom_name'], 'Renamed')

    def test_custom_geometry_and_name_survive_feature_settings_roundtrip(self):
        items = {}
        for definition in command.ALL_INPUT_DEFS:
            item = types.SimpleNamespace(value=definition.default, expression=str(definition.default),
                                         valueOne=definition.default)
            if definition.kind == 'dropdown':
                choices = [types.SimpleNamespace(name=name, isSelected=name == definition.default)
                           for name in definition.options]
                item.selectedItem = next(c for c in choices if c.isSelected)
                item.listItems = types.SimpleNamespace(count=len(choices), item=lambda i, choices=choices: choices[i])
            items[definition.id] = item
        items['modifier'] = types.SimpleNamespace(selectedItem=types.SimpleNamespace(name='Custom DXF'))
        geometry = '{"version":1,"loops":[[[0,0],[2,0],[2,1],[0,1]]]}'
        items['custom_geometry'].value = geometry
        items['custom_name'].value = 'One-off cutter'
        items['custom_width'].expression = '38 mm'
        with patch.object(command, '_input', side_effect=lambda _, key: items.get(key)):
            settings = command._settings_from_inputs(object())
            items['custom_geometry'].value = ''
            items['custom_name'].value = ''
            command._apply_settings_to_inputs(object(), settings)
        self.assertEqual(items['custom_geometry'].value, geometry)
        self.assertEqual(items['custom_name'].value, 'One-off cutter')
        self.assertEqual(items['custom_width'].expression, '38 mm')

    def test_editor_roundtrip_with_read_only_fusion_control_name(self):
        class Group:
            isVisible = True
            isExpanded = False

            @property
            def name(self):
                return 'Cutting Tool'

        items = {key: types.SimpleNamespace(isVisible=True) for key in
                 ('tool_preview', 'tool_editor_preview', 'modifier',
                  'preview', 'update_pattern_preview', 'preview_status') + command._GROUP_IDS}
        items['group_tool'] = Group()
        inputs = types.SimpleNamespace(command=types.SimpleNamespace(isOKButtonVisible=True))
        with patch.object(command, '_input', side_effect=lambda _, key: items.get(key)), \
                patch.object(command, '_capture_selection_inputs'), \
                patch.object(command, '_update_tool_input_visibility'), \
                patch.object(command, '_clear_selection_graphics'), \
                patch.object(command, '_send_gallery') as gallery, \
                patch.object(command, '_send_custom_library'), \
                patch.object(command, '_send_tool_scene') as scene, \
                patch.object(command, '_sync_border_inputs'), \
                patch.object(command, '_restore_selection_inputs') as restore, \
                patch.object(command, '_update_selection_graphics'), \
                patch.object(command, '_active_edit_feature', None):
            command._set_tool_editor_focus(inputs, True)
            self.assertTrue(items['tool_editor_preview'].isVisible)
            self.assertFalse(inputs.command.isOKButtonVisible)
            gallery.assert_called_once()
            scene.assert_called_once()
            args = types.SimpleNamespace(action='closeToolEditor')
            command.ToolCardHTMLHandler(inputs).notify(args)
            self.assertFalse(items['tool_editor_preview'].isVisible)
            self.assertTrue(items['tool_preview'].isVisible)
            self.assertTrue(inputs.command.isOKButtonVisible)
            restore.assert_called_once()
            self.assertEqual(scene.call_count, 2)

    def test_editor_dimensions_refresh_without_model_graphics(self):
        root = object()
        local = types.SimpleNamespace(command=types.SimpleNamespace(commandInputs=root))
        for input_id in command._modifier.tool_input_ids:
            args = types.SimpleNamespace(
                input=types.SimpleNamespace(id=input_id, commandInputs=local), inputs=local)
            with patch.object(command, '_tool_editor_active', True), \
                    patch.object(command, '_operation_progress', None), \
                    patch.object(command, '_send_tool_scene') as scene, \
                    patch.object(command, '_update_tool_input_visibility'), \
                    patch.object(command, '_update_origin_graphics') as origin, \
                    patch.object(command, '_update_selection_graphics') as selection:
                command.InputChangedHandler().notify(args)
                scene.assert_called_once_with(root)
                origin.assert_not_called()
                selection.assert_not_called()

    def test_editor_does_not_launch_geometry_previews(self):
        for handler in (command.PreviewHandler(), command.EditPreviewHandler()):
            args = types.SimpleNamespace(command=types.SimpleNamespace(commandInputs=object()))
            command._pattern_preview_requested = True
            with patch.object(command, '_tool_editor_focused', return_value=True), \
                    patch.object(command, '_read_context') as read:
                handler.notify(args)
                read.assert_not_called()
                self.assertFalse(args.isValidResult)
        command._pattern_preview_requested = False

    def test_edit_uses_saved_faces_without_reading_reference_plane(self):
        class Sketch:
            @property
            def referencePlane(self):
                raise AssertionError('referencePlane must not be read when saved faces resolve')
        face = types.SimpleNamespace(body=object())
        target = {'sketch': Sketch(), 'metadata': {'pattern_face_tokens': ['face']}}
        cast = types.SimpleNamespace(cast=lambda entity: entity)
        with patch.object(command, 'active_design', return_value=object()), \
                patch.object(command, '_resolve_selection_token', side_effect=lambda design, token: face if token == 'face' else None), \
                patch.object(adsk.fusion, 'BRepFace', cast, create=True):
            entities = command._edit_target_entities(target)
        self.assertEqual(entities['pattern_faces'], [face])
        self.assertIs(entities['body'], face.body)

    def test_legacy_reference_restores_timeline_on_success_and_error(self):
        for fail in (False, True):
            timeline = types.SimpleNamespace(markerPosition=20)
            group = types.SimpleNamespace(isCollapsed=True, isValid=True)
            old_face = types.SimpleNamespace(entityToken='face', body=types.SimpleNamespace(entityToken='body'))
            current_face = object()

            def roll(before):
                self.assertTrue(before)
                self.assertFalse(group.isCollapsed)
                timeline.markerPosition = 4
                return True

            class Sketch:
                timelineObject = types.SimpleNamespace(parentGroup=group, rollTo=roll)

                @property
                def referencePlane(self):
                    if timeline.markerPosition != 4:
                        raise AssertionError('referencePlane read at wrong timeline position')
                    if fail:
                        raise RuntimeError('reference plane unavailable')
                    return old_face

            def resolve(design, token):
                self.assertEqual(timeline.markerPosition, 20)
                self.assertTrue(group.isCollapsed)
                return current_face

            with patch.object(adsk.fusion, 'BRepFace', types.SimpleNamespace(cast=lambda x: x), create=True), \
                    patch.object(command, '_resolve_token', side_effect=resolve), \
                    patch.object(command, '_face_plane_signature', return_value={}):
                if fail:
                    with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                        command._sketch_reference_face(types.SimpleNamespace(timeline=timeline), Sketch())
                else:
                    self.assertIs(command._sketch_reference_face(types.SimpleNamespace(timeline=timeline), Sketch()), current_face)
            self.assertEqual(timeline.markerPosition, 20)
            self.assertTrue(group.isCollapsed)

    def test_only_preview_button_requests_manual_preview(self):
        for input_id, expected in [('preview', False), ('edge_margin', False), ('update_pattern_preview', True)]:
            command._pattern_preview_requested = True
            inputs = types.SimpleNamespace()
            inputs.command = types.SimpleNamespace(commandInputs=inputs)
            args = types.SimpleNamespace(input=types.SimpleNamespace(
                id=input_id, value=True, commandInputs=inputs), inputs=inputs)
            with patch.object(command, '_set_preview_status'):
                command.InputChangedHandler().notify(args)
            self.assertEqual(command._pattern_preview_requested, expected)
        command._pattern_preview_requested = False

    def test_full_preview_commit_saves_without_execute(self):
        settings = {'cell_size': '14 mm'}
        modifier = Mock(preview_hole_limit=500)
        modifier.read_inputs.return_value = {'allow_partial_cuts': False, 'borderless': False}
        modifier.estimate_hole_count.return_value = 12
        modifier.preview_block_reason.return_value = None
        context = {'pattern_plan': {'complexity': 12}, 'design': types.SimpleNamespace(
            timeline=types.SimpleNamespace(timelineGroups=types.SimpleNamespace(add=lambda *_: None)))}
        result = {'sketch': Mock(timelineObject=types.SimpleNamespace(index=1)),
                  'feature': Mock(timelineObject=types.SimpleNamespace(index=2)), 'hole_count': 12}
        modifier.generate.return_value = result
        args = types.SimpleNamespace(command=types.SimpleNamespace(commandInputs=object()))
        command._pattern_preview_requested = True
        with patch.object(command, '_modifier', modifier), \
                patch.object(command, '_read_context', return_value=context), \
                patch.object(command, '_input', return_value=types.SimpleNamespace(value=False)), \
                patch.object(command, '_native_metadata', return_value={}), \
                patch.object(command, '_settings_from_inputs', return_value=settings), \
                patch.object(command, '_set_preview_status'), \
                patch.object(command, '_update_origin_graphics'):
            command.PreviewHandler().notify(args)
        self.assertTrue(args.isValidResult)
        with patch.object(command.user_settings, 'save_last_settings') as save:
            command.DestroyHandler().notify(types.SimpleNamespace(terminationReason=1))
            save.assert_called_once_with(settings)

    def test_save_only_after_successful_completion_including_preview_commit(self):
        for reason in (1, 2, 3, 4, 5):
            command._completed_settings = {'cell_size': '12 mm'}
            with patch.object(command.user_settings, 'save_last_settings') as save:
                command.DestroyHandler().notify(types.SimpleNamespace(terminationReason=reason))
                self.assertEqual(save.call_count, 1 if reason == 1 else 0)
            self.assertIsNone(command._completed_settings)

    def test_progress_closed_on_exception(self):
        class Handler:
            @command._with_progress
            def notify(self, args):
                raise ValueError('test failure')
        operation = Mock()
        with patch.object(command, 'OperationProgress', return_value=operation):
            with self.assertRaises(ValueError):
                Handler().notify(None)
        operation.close.assert_called_once()
        self.assertIsNone(command._operation_progress)

    def test_progress_cancellation_raises(self):
        operation = command.OperationProgress()
        operation.dialog = types.SimpleNamespace(wasCancelled=True)
        with patch.object(command, '_pump_ui'):
            with self.assertRaises(command.PatternCancelled):
                operation.update('Working', 25)

    def test_edit_outline_preview_allows_ok_without_committing_preview(self):
        args = types.SimpleNamespace(inputs=object())
        command._edit_preview_active = True
        command._preview_result_valid = False
        with patch.object(command, '_modifier') as modifier, \
                patch.object(command, '_input', return_value=types.SimpleNamespace(isVisible=True)), \
                patch.object(command, '_read_context', side_effect=AssertionError('stale preview entities')):
            command.ValidateInputsHandler().notify(args)
            self.assertTrue(args.areInputsValid)
            modifier.validate.assert_called_once()
        command._edit_preview_active = False

    def test_generate_reuses_plan_but_invalidates_changed_parameters(self):
        for changed in (False, True):
            engine = PatternLibraryModifier()
            params = {'modifier_name': 'Round Hole Grid', 'cell_size': 4}
            plan = {'params': dict(params), 'transform': [1, 0, 0], 'region': {},
                    'prepared': None, 'specs': [{'type': 'circle'}], 'origin': (0, 0), 'outline_only': True}
            if changed:
                plan['params']['cell_size'] = 2
            sketch = types.SimpleNamespace(transform=types.SimpleNamespace(asArray=lambda: [1, 0, 0]),
                                           isValid=True, deleteMe=Mock())
            context = {'root_component': types.SimpleNamespace(sketches=types.SimpleNamespace(
                addWithoutEdges=lambda _: sketch)), 'face': object(), 'pattern_plan': plan}
            with patch.object(engine, '_build_plan', return_value=plan) as build, \
                    patch.object(engine, '_draw_spec'), patch.object(engine, '_draw_origin_marker'):
                engine.generate(context, params, outline_only=True)
                self.assertEqual(build.call_count, int(changed))
            self.assertNotIn('pattern_plan', context)


class UpdateCommandTests(unittest.TestCase):
    def test_toolbar_check_then_accept_update(self):
        with tempfile.TemporaryDirectory() as temporary:
            installation = pathlib.Path(temporary)
            (installation / 'Speed Holes.manifest').write_text('{"version":"2.1.0"}')
            app, ui, panel = Mock(), Mock(), Mock()
            app.userInterface = ui
            ui.commandDefinitions.itemById.return_value = None
            ui.workspaces.itemById.return_value.toolbarPanels.itemById.return_value = panel
            panel.controls.itemById.return_value = None
            definitions = {}
            def define(identifier, *args):
                definitions[identifier] = Mock()
                return definitions[identifier]
            ui.commandDefinitions.addButtonDefinition.side_effect = define
            with patch.object(adsk.core, 'Application', types.SimpleNamespace(get=lambda: app), create=True), \
                    patch.object(adsk.core, 'MessageBoxButtonTypes', types.SimpleNamespace(YesNoButtonType=1), create=True), \
                    patch.object(adsk.core, 'DialogResults', types.SimpleNamespace(DialogYes=2), create=True), \
                    patch.object(command.updates, 'latest_release', return_value=('2.2.0', 'digest')), \
                    patch.object(command.updates, 'stage_release') as stage:
                command.start(installation)
                try:
                    definition = definitions[command.UPDATE_COMMAND_ID]
                    panel.controls.addCommand.assert_any_call(definition)
                    event = Mock()
                    definition.commandCreated.add.call_args.args[0].notify(event)
                    execute = event.command.execute.add.call_args.args[0]
                    ui.messageBox.return_value = 0
                    execute.notify(Mock())
                    stage.assert_not_called()
                    ui.messageBox.return_value = 2
                    execute.notify(Mock())
                    stage.assert_called_once_with(installation, '2.2.0', 'digest')
                    self.assertIn('restart Fusion', ui.messageBox.call_args.args[0])
                finally:
                    command.stop()


if __name__ == '__main__':
    unittest.main()
