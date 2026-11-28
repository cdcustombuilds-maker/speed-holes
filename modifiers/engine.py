"""Shared pattern engine: dialog inputs, region checks, sketching, and cuts.

Preset-specific geometry lives in ``modifiers/presets``; this module owns
everything that touches the Fusion API on the way from accepted specs to a
finished sketch + extrude-cut feature.
"""

import math

import adsk.core
import adsk.fusion

from lib.cutter_geometry import Outline, minimum_web, polygon_contour
from lib.geometry_helpers import clearance_pieces, _loop_points_in_sketch
from lib.spatial_index import BoundsIndex
from lib.spec_clipping import polygon_area
from modifiers.base_modifier import BaseModifier
from modifiers.presets import SHARED_INPUT_DEFS
from modifiers.presets._shared import validate_shared_params


def create_input_from_def(command_inputs, definition):
    """Create one Fusion command input from an InputDef."""
    if definition.kind == 'string':
        return command_inputs.addStringValueInput(definition.id, definition.label, definition.default)
    if definition.kind == 'value':
        return command_inputs.addValueInput(
            definition.id,
            definition.label,
            definition.unit,
            adsk.core.ValueInput.createByString(definition.default),
        )
    if definition.kind == 'bool':
        value = bool(definition.default)
        if definition.invert_persisted:
            value = not value
        return command_inputs.addBoolValueInput(definition.id, definition.label, True, '', value)
    if definition.kind == 'int_spinner':
        if definition.input_style == 'slider':
            slider = command_inputs.addIntegerSliderCommandInput(
                definition.id,
                definition.label,
                definition.min_value,
                definition.max_value,
            )
            slider.valueOne = int(definition.default)
            slider.setText(
                '{}%'.format(definition.min_value),
                '{}%'.format(definition.max_value),
            )
            slider.tooltip = (
                'Keep partial cut fragments only when they retain at least this '
                'percentage of the original opening area.'
            )
            return slider
        return command_inputs.addIntegerSpinnerCommandInput(
            definition.id,
            definition.label,
            definition.min_value,
            definition.max_value,
            definition.step,
            int(definition.default),
        )
    if definition.kind == 'dropdown':
        dropdown = command_inputs.addDropDownCommandInput(
            definition.id, definition.label, adsk.core.DropDownStyles.TextListDropDownStyle
        )
        for option in definition.options:
            dropdown.listItems.add(option, option == definition.default, '')
        return dropdown
    raise ValueError('Unknown input kind {!r}.'.format(definition.kind))


def read_input_from_def(command_inputs, definition, item=None):
    """Read one InputDef's current value in persisted/param semantics."""
    if item is None:
        item = command_inputs.itemById(definition.id)
    if definition.kind == 'string':
        return item.value
    if definition.kind == 'value':
        return item.value
    if definition.kind == 'bool':
        value = bool(item.value)
        return (not value) if definition.invert_persisted else value
    if definition.kind == 'int_spinner':
        return item.valueOne if definition.input_style == 'slider' else item.value
    if definition.kind == 'dropdown':
        selected = item.selectedItem
        return selected.name if selected else definition.default
    raise ValueError('Unknown input kind {!r}.'.format(definition.kind))


class PatternEngineModifier(BaseModifier):
    name = 'Pattern Engine'
    def preview_block_reason(self, count, complexity, manual=False):
        # Full model previews are explicitly unbounded; progress remains cancellable.
        return None

    def create_inputs(self, command_inputs, groups=None):
        """Create shared inputs; ``groups`` maps InputDef.group ids to the
        CommandInputs collection (e.g. a GroupCommandInput's children) each
        input should be created in. Without groups everything goes flat."""
        def target(group_id):
            return (groups or {}).get(group_id, command_inputs)

        placement = target('placement')
        origin = placement.addSelectionInput(
            'pattern_origin',
            'Pattern origin (optional)',
            'Select a vertex, sketch point, or construction point',
        )
        origin.addSelectionFilter('Vertices')
        origin.addSelectionFilter('SketchPoints')
        origin.addSelectionFilter('ConstructionPoints')
        origin.setSelectionLimits(0, 1)

        alignment = placement.addSelectionInput(
            'alignment_edge',
            'Alignment edge (optional)',
            'Select a straight edge to define the zero-degree direction',
        )
        alignment.addSelectionFilter('LinearEdges')
        alignment.setSelectionLimits(0, 1)

        for definition in SHARED_INPUT_DEFS:
            create_input_from_def(target(definition.group), definition)

    def validate_shared(self, context, params, allow_web_ge_cell=False):
        validate_shared_params(params, allow_web_ge_cell, context)

    @staticmethod
    def _apply_origin_offset(origin_x, origin_y, params):
        return (
            origin_x + params.get('origin_offset_x', 0.0),
            origin_y + params.get('origin_offset_y', 0.0),
        )

    @staticmethod
    def _internal_margin(params):
        return (
            params.get('internal_border_margin', 0.0)
            if params.get('internal_borders', True)
            else 0.0
        )

    def _keepout_pieces(self, context, sketch, params):
        def project(point):
            local = sketch.modelToSketchSpace(point)
            if abs(local.z) > 1e-4:
                raise ValueError('Keep-out references must lie on the pattern plane.')
            return (local.x, local.y)

        pieces = []
        for edge in context.get('bend_edges', []):
            if not adsk.core.Line3D.cast(edge.geometry):
                raise ValueError('Select a straight bend edge.')
            ends = [project(edge.startVertex.geometry), project(edge.endVertex.geometry)]
            pieces.extend(clearance_pieces(ends, params['bend_clearance']))
        for entity in context.get('fasteners', []):
            edge = adsk.fusion.BRepEdge.cast(entity)
            radius = params['fastener_clearance']
            if edge:
                circle = adsk.core.Circle3D.cast(edge.geometry)
                if not circle:
                    raise ValueError('Select a complete circular fastener edge or a centre point.')
                normal = sketch.xDirection.crossProduct(sketch.yDirection)
                if not normal.isParallelTo(circle.normal):
                    raise ValueError('Fastener circles must be parallel to the pattern plane.')
                point = project(circle.center)
                radius += circle.radius
            else:
                point = project(self._entity_point(entity))
            pieces.extend(clearance_pieces([point], radius, circle_sides=64))
        return pieces

    @staticmethod
    def _entity_point(entity):
        vertex = adsk.fusion.BRepVertex.cast(entity)
        if vertex:
            return vertex.geometry
        sketch_point = adsk.fusion.SketchPoint.cast(entity)
        if sketch_point:
            return sketch_point.worldGeometry
        construction_point = adsk.fusion.ConstructionPoint.cast(entity)
        if construction_point:
            return construction_point.geometry
        raise ValueError('The selected pattern origin is not a supported point.')

    @staticmethod
    def _profile_center(profile):
        # Unlike a bounding-box centre or centroid, this point is inside even
        # a crescent or concave fragment. Profile.face is in sketch space.
        face = profile.face
        if not face:
            raise RuntimeError('Fusion could not inspect a cutting profile.')
        point = face.pointOnFace
        return point.x, point.y

    @staticmethod
    def _shape_area(points):
        return abs(polygon_area(points))

    @staticmethod
    def _draw_polyline(sketch, points):
        if len(points) < 2:
            return
        lines = sketch.sketchCurves.sketchLines
        for index, start in enumerate(points):
            end = points[(index + 1) % len(points)]
            lines.addByTwoPoints(
                adsk.core.Point3D.create(start[0], start[1], 0),
                adsk.core.Point3D.create(end[0], end[1], 0),
            )

    @staticmethod
    def _draw_origin_marker(sketch, origin, size):
        if not origin:
            return
        x, y = origin
        half = max(size * 0.5, 0.05)
        lines = sketch.sketchCurves.sketchLines
        horizontal = lines.addByTwoPoints(
            adsk.core.Point3D.create(x - half, y, 0),
            adsk.core.Point3D.create(x + half, y, 0),
        )
        vertical = lines.addByTwoPoints(
            adsk.core.Point3D.create(x, y - half, 0),
            adsk.core.Point3D.create(x, y + half, 0),
        )
        horizontal.isConstruction = True
        vertical.isConstruction = True
        try:
            circle = sketch.sketchCurves.sketchCircles.addByCenterRadius(
                adsk.core.Point3D.create(x, y, 0),
                max(half * 0.35, 0.05),
            )
            circle.isConstruction = True
        except Exception:
            pass

    def _draw_partial_boundary(self, sketch, boundary, context):
        if boundary:
            for loop in boundary['drawing_loops']:
                if context.get('progress'):
                    context['progress']('Drawing partial-cut boundaries...', 70)
                self._draw_polyline(sketch, loop)
        return boundary

    def _solved_profiles(self, sketch, context, params, plan):
        outlines = plan['outlines']
        index = BoundsIndex([shape.bounds for shape in outlines])
        profiles = adsk.core.ObjectCollection.create()
        progress = context.get('progress', lambda *_: None)
        area_sum = 0.
        kept = []
        partial = plan['boundary'] is not None
        threshold = params.get('fill_small_holes', 0)/100 if partial and not params['borderless'] else 0
        areas = [self._spec_area(spec) for spec in plan['specs']]
        for i in range(sketch.profiles.count):
            if i % 50 == 0:
                progress('Checking cutting profiles...', 85)
            profile = sketch.profiles.item(i)
            point = self._profile_center(profile)
            if partial and not plan['usable'].contains(point):
                continue
            owner = next((j for j in index.at_point(point) if outlines[j].contains(point)), None)
            if owner is None:
                continue
            area = profile.areaProperties(adsk.fusion.CalculationAccuracy.HighCalculationAccuracy).area
            if area < (threshold-1e-7)*areas[owner]:
                continue
            profiles.add(profile)
            shape = outlines[owner]
            if partial and plan['usable'].relation(shape) == 'partial':
                shape = self._profile_outline(profile)
            kept.append(shape)
            area_sum += plan['material'].covered_area(shape, area) if params['borderless'] else area
        gross = plan['gross_area']
        gap = minimum_web(kept) if partial else plan['min_web']
        stats = {'min_web': gap, 'open_percent': 100*area_sum/gross}
        return profiles, stats

    @staticmethod
    def _profile_outline(profile):
        # The temporary profile face is already expressed in sketch coordinates.
        class SketchCoordinates:
            modelToSketchSpace = staticmethod(lambda p: p)
        contours = []
        loops = profile.face.loops
        for i in range(loops.count):
            points = _loop_points_in_sketch(loops.item(i), SketchCoordinates, .0005)
            if len(points) < 4 or math.dist(points[0], points[-1]) > 1e-5:
                raise ValueError('Fusion could not measure a closed partial-cut profile.')
            contours.append(polygon_contour(points[:-1]))
        return Outline(contours)

    @staticmethod
    def _outward(face):
        ok, normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
        if not ok:
            raise ValueError('Fusion could not determine the material side of the selected wall.')
        normal.normalize()
        return normal

    def _wall_thickness(self, face):
        native = face.nativeObject or face
        body = native.body
        if body.isSheetMetal:
            rule = body.parentComponent.activeSheetMetalRule
            if rule and rule.thickness.value > 0:
                return rule.thickness.value

        origin = native.pointOnFace
        inward = self._outward(native)
        inward.scaleBy(-1)
        hits = adsk.core.ObjectCollection.create()
        faces = body.parentComponent.findBRepUsingRay(
            origin, inward, adsk.fusion.BRepEntityTypes.BRepFaceEntityType, -1, False, hits)
        exits = []
        for i in range(faces.count):
            other = faces.item(i)
            if other.body == body and other != native:
                distance = origin.vectorTo(hits.item(i)).dotProduct(inward)
                if distance > 1e-6:
                    exits.append((distance, other))
        if exits:
            distance, other = min(exits, key=lambda hit: hit[0])
            if adsk.core.Plane.cast(other.geometry) and self._outward(other).dotProduct(inward) > .99999:
                return distance
        raise ValueError('No parallel back wall at the selected face. Choose To selected face or Through All.')

    @staticmethod
    def _create_cut_input(extrudes, profiles, participants):
        extrude_input = extrudes.createInput(
            profiles, adsk.fusion.FeatureOperations.CutFeatureOperation
        )
        extrude_input.participantBodies = participants
        return extrude_input

    @staticmethod
    def _set_through_all_extent(extrude_input):
        side_one = adsk.fusion.ThroughAllExtentDefinition.create()
        side_two = adsk.fusion.ThroughAllExtentDefinition.create()
        if not extrude_input.setTwoSidesExtent(side_one, side_two):
            raise RuntimeError('Fusion could not define the through-all extent.')

    @staticmethod
    def _set_distance_extent(extrude_input, distance, direction):
        extent = adsk.fusion.DistanceExtentDefinition.create(
            adsk.core.ValueInput.createByReal(distance)
        )
        if not extent or not extrude_input.setOneSideExtent(extent, direction):
            raise RuntimeError('Fusion could not define the selected-wall extent.')

    @staticmethod
    def _set_to_face_extent(extrude_input, face, direction):
        extent = adsk.fusion.ToEntityExtentDefinition.create(
            face,
            False,
            adsk.core.ValueInput.createByReal(0.0),
        )
        if not extent or not extrude_input.setOneSideExtent(extent, direction):
            raise RuntimeError('Fusion could not define the selected-face extent.')

    def _add_through_all_cut(self, extrudes, profiles, participants):
        extrude_input = self._create_cut_input(extrudes, profiles, participants)
        self._set_through_all_extent(extrude_input)
        return extrudes.add(extrude_input)

    def _add_selected_wall_cut(self, extrudes, profiles, context, participants):
        faces = context.get('faces') or [context['face']]
        outward = self._outward(faces[0])
        thickness = self._wall_thickness(faces[0])
        for face in faces[1:]:
            if (self._outward(face).dotProduct(outward) < .99999
                    or abs(self._wall_thickness(face)-thickness) > 1e-5):
                raise ValueError('Selected walls have different thicknesses or material sides. Use separate patterns.')
        sketch = profiles.item(0).parentSketch
        normal = sketch.xDirection.crossProduct(sketch.yDirection)
        directions = adsk.fusion.ExtentDirections
        direction = (directions.NegativeExtentDirection if normal.dotProduct(outward) > 0
                     else directions.PositiveExtentDirection)
        extrude_input = self._create_cut_input(extrudes, profiles, participants)
        self._set_distance_extent(extrude_input, thickness, direction)
        context['wall_thickness'] = thickness
        return extrudes.add(extrude_input)

    def _add_to_face_cut(self, extrudes, profiles, context, participants):
        face = context.get('cut_extent_face')
        if not face:
            raise RuntimeError('Select a cut extent face or choose another cut depth.')
        errors = []
        for direction in (
            adsk.fusion.ExtentDirections.NegativeExtentDirection,
            adsk.fusion.ExtentDirections.PositiveExtentDirection,
        ):
            extrude_input = self._create_cut_input(extrudes, profiles, participants)
            self._set_to_face_extent(extrude_input, face, direction)
            try:
                feature = extrudes.add(extrude_input)
                if feature:
                    return feature
            except RuntimeError as error:
                errors.append(str(error))
        raise RuntimeError(
            'Fusion could not cut to the selected extent face. '
            + (' '.join(errors) if errors else '')
        )

    def _add_cut_feature(self, component, profiles, context, params):
        extrudes = component.features.extrudeFeatures
        participants = context.get('target_bodies', [context['body']])
        # Border and pattern overrun affect only sketch generation. The boolean
        # operation is always restricted to bodies explicitly selected by the user.
        if params.get('cut_depth') == 'Through All':
            return self._add_through_all_cut(extrudes, profiles, participants)
        if params.get('cut_depth') == 'To selected face':
            return self._add_to_face_cut(extrudes, profiles, context, participants)
        return self._add_selected_wall_cut(extrudes, profiles, context, participants)
