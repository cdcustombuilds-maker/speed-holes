"""Shared pattern engine: dialog inputs, region checks, sketching, and cuts.

Preset-specific geometry lives in ``modifiers/presets``; this module owns
everything that touches the Fusion API on the way from accepted specs to a
finished sketch + extrude-cut feature.
"""

import math

import adsk.core
import adsk.fusion

from lib.geometry_helpers import (
    face_outline_in_sketch,
    offset_polygon_by_area,
    point_in_prepared_face_region,
    point_in_face_region,
    point_in_bounds,
    point_in_polygon,
    polygon_area,
    prepare_face_region,
)
from lib.spec_clipping import (
    clip_polygon_to_bounds,
    inside_ratio,
    points_cross_bounds,
)
from modifiers.base_modifier import BaseModifier
from modifiers.presets import SHARED_INPUT_DEFS


def create_input_from_def(command_inputs, definition):
    """Create one Fusion command input from an InputDef."""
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


def read_input_from_def(command_inputs, definition):
    """Read one InputDef's current value in persisted/param semantics."""
    item = command_inputs.itemById(definition.id)
    if definition.kind == 'value':
        return item.value
    if definition.kind == 'bool':
        value = bool(item.value)
        return (not value) if definition.invert_persisted else value
    if definition.kind == 'int_spinner':
        return item.value
    if definition.kind == 'dropdown':
        selected = item.selectedItem
        return selected.name if selected else definition.default
    raise ValueError('Unknown input kind {!r}.'.format(definition.kind))


class PatternEngineModifier(BaseModifier):
    name = 'Pattern Engine'
    warning_holes = 500
    maximum_holes = 1500
    preview_hole_limit = 500

    def create_inputs(self, command_inputs):
        origin = command_inputs.addSelectionInput(
            'pattern_origin',
            'Pattern origin (optional)',
            'Select a vertex, sketch point, or construction point',
        )
        origin.addSelectionFilter('Vertices')
        origin.addSelectionFilter('SketchPoints')
        origin.addSelectionFilter('ConstructionPoints')
        origin.setSelectionLimits(0, 1)

        alignment = command_inputs.addSelectionInput(
            'alignment_edge',
            'Alignment edge (optional)',
            'Select a straight edge to define the zero-degree direction',
        )
        alignment.addSelectionFilter('LinearEdges')
        alignment.setSelectionLimits(0, 1)

        for definition in SHARED_INPUT_DEFS:
            create_input_from_def(command_inputs, definition)

        command_inputs.addBoolValueInput(
            'preview', 'Auto pattern preview', True, '', False
        )

    def validate_shared(self, context, params, allow_web_ge_cell=False):
        cell = params['cell_size']
        web = params['web_thickness']
        margin = params['edge_margin']
        if cell <= 0:
            raise ValueError('Cell size must be greater than zero.')
        if web <= 0:
            raise ValueError('Web thickness must be greater than zero.')
        if web >= cell and not allow_web_ge_cell:
            raise ValueError('Web thickness must be smaller than cell size.')
        if not params['borderless'] and margin < 0:
            raise ValueError('External border margin cannot be negative.')
        if (
            not params['borderless']
            and params.get('internal_borders', True)
            and params.get('internal_border_margin', 0.0) < 0
        ):
            raise ValueError('Internal border margin cannot be negative.')
        if not 0 <= params.get('fill_small_holes', 0) <= 100:
            raise ValueError('Fill small holes must be between 0 and 100 percent.')
        if (
            params.get('cut_depth') == 'To selected face'
            and context
            and not context.get('cut_extent_face')
        ):
            raise ValueError('Select a cut extent face, or choose another cut depth.')
        if (
            params.get('cut_depth') == 'To selected face'
            and context
            and context.get('cut_extent_face')
            and context.get('face')
            and context['cut_extent_face'].entityToken == context['face'].entityToken
        ):
            raise ValueError('The cut extent face must be different from the patterned face.')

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

    def _prepare_pattern_region(self, region, params, margin=None):
        if not region or params.get('borderless'):
            return None
        if margin is None:
            margin = params.get('edge_margin', 0.0)
        return prepare_face_region(
            region,
            margin,
            self._internal_margin(params),
            max(params.get('cell_size', 1.0), margin, self._internal_margin(params), 1.0),
        )

    def _point_in_pattern_region(self, point, region, margin, params):
        if region and 'bucket_size' in region:
            return point_in_prepared_face_region(
                point,
                region,
                params.get('internal_borders', True),
            )
        return point_in_face_region(
            point,
            region,
            margin,
            self._internal_margin(params),
            params.get('internal_borders', True),
        )

    def _partial_points_in_region(self, points, region, margin, params):
        return [
            point for point in points
            if self._point_in_pattern_region(point, region, margin, params)
        ]

    def _inside_region_ratio(self, points, region, margin, params):
        if not points:
            return 0.0
        inside = sum(
            1 for point in points
            if self._point_in_pattern_region(point, region, margin, params)
        )
        return inside / len(points)

    def _accepted_spec(self, spec, points, bounds, working, params, region=None,
                       keep_full_partial=False):
        """Accept, reject, or clip one candidate opening.

        ``keep_full_partial`` keeps the whole opening (instead of a clipped
        sample polygon) when it partially crosses a fallback rectangular
        region — the honeycomb preset's historical behaviour.
        """
        margin = 0.0 if params['borderless'] else params['edge_margin']
        if region and not params['borderless']:
            complete = all(
                self._point_in_pattern_region(point, region, margin, params)
                for point in points
            )
        else:
            complete = all(point_in_bounds(point, bounds) for point in points)
        crosses_working = points_cross_bounds(points, working)
        if complete:
            if params['borderless'] and not crosses_working:
                return None
            return spec
        if not params.get('allow_partial_cuts'):
            return None
        if not points_cross_bounds(points, bounds) or not crosses_working:
            return None
        minimum_ratio = params.get('fill_small_holes', 0) / 100.0
        ratio = (
            self._inside_region_ratio(points, region, margin, params)
            if region and not params['borderless']
            else inside_ratio(points, bounds)
        )
        if region and not params['borderless'] and not region.get('fallback'):
            return spec if ratio > 0 else None
        if ratio < minimum_ratio:
            return None
        if region and not params['borderless']:
            if keep_full_partial:
                return spec
            clipped = self._partial_points_in_region(points, region, margin, params)
            if len(clipped) < 3:
                return None
            return {'type': 'polygon', 'points': clipped}
        clipped = clip_polygon_to_bounds(points, bounds)
        if len(clipped) < 3:
            return None
        return {'type': 'polygon', 'points': clipped}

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
        box = profile.boundingBox
        return (
            (box.minPoint.x + box.maxPoint.x) * 0.5,
            (box.minPoint.y + box.maxPoint.y) * 0.5,
        )

    @staticmethod
    def _profile_size(profile):
        box = profile.boundingBox
        return (
            abs(box.maxPoint.x - box.minPoint.x),
            abs(box.maxPoint.y - box.minPoint.y),
        )

    @staticmethod
    def _shape_bounds(points):
        return (
            min(point[0] for point in points),
            min(point[1] for point in points),
            max(point[0] for point in points),
            max(point[1] for point in points),
        )

    @staticmethod
    def _shape_size(shape_bounds):
        return (
            abs(shape_bounds[2] - shape_bounds[0]),
            abs(shape_bounds[3] - shape_bounds[1]),
        )

    @staticmethod
    def _shape_area(points):
        return abs(polygon_area(points))

    @staticmethod
    def _profile_area(profile):
        try:
            properties = profile.areaProperties()
            if properties:
                return properties.area
        except Exception:
            pass
        return 0.0

    def _matching_cut_shape(self, center, cut_shapes):
        if not cut_shapes:
            return None
        for shape in cut_shapes:
            if point_in_polygon(center, shape):
                return shape
        return None

    def _profile_size_matches_shape(self, profile, shape, boundary_region=None):
        profile_width, profile_height = self._profile_size(profile)
        if boundary_region:
            boundary_width, boundary_height = self._shape_size(boundary_region['bounds'])
            if (
                profile_width < boundary_width * 0.8
                or profile_height < boundary_height * 0.8
            ):
                return True
        shape_width, shape_height = self._shape_size(self._shape_bounds(shape))
        width_limit = max(shape_width * 1.2, shape_width + 1.0e-4)
        height_limit = max(shape_height * 1.2, shape_height + 1.0e-4)
        return profile_width <= width_limit and profile_height <= height_limit

    def _profile_area_ratio_ok(self, profile, shape, params, boundary_region=None):
        minimum_ratio = params.get('fill_small_holes', 0) / 100.0
        if not boundary_region or minimum_ratio <= 0:
            return True
        profile_width, profile_height = self._profile_size(profile)
        shape_width, shape_height = self._shape_size(self._shape_bounds(shape))
        if (
            profile_width >= shape_width * 0.98
            and profile_height >= shape_height * 0.98
        ):
            return True
        shape_area = self._shape_area(shape)
        if shape_area <= 1.0e-9:
            return True
        profile_area = self._profile_area(profile)
        if profile_area <= 1.0e-9:
            return False
        return profile_area / shape_area >= minimum_ratio

    def _profile_matches_cut_shape(self, profile, center, cut_shapes, params, boundary_region=None):
        if not cut_shapes:
            return True
        shape = self._matching_cut_shape(center, cut_shapes)
        if not shape:
            return False
        if not self._profile_size_matches_shape(profile, shape, boundary_region):
            return False
        return self._profile_area_ratio_ok(profile, shape, params, boundary_region)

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

    def _add_partial_boundary(self, sketch, context, params, face_region=None):
        if params['borderless'] or not params.get('allow_partial_cuts'):
            return None
        region = face_region or face_outline_in_sketch(context['face'], sketch)
        if region.get('fallback'):
            return None
        outer = offset_polygon_by_area(region['outer'], params['edge_margin'], expand=False)
        if len(outer) < 3:
            return None
        self._draw_polyline(sketch, outer)
        holes = []
        if params.get('internal_borders', True):
            internal_margin = params.get('internal_border_margin', 0.0)
            for hole in region.get('holes', []):
                hole_offset = offset_polygon_by_area(hole, internal_margin, expand=True)
                if len(hole_offset) >= 3:
                    holes.append(hole_offset)
                    self._draw_polyline(sketch, hole_offset)
        return {'outer': outer, 'holes': holes, 'bounds': region['bounds'], 'fallback': False}

    def _cut_profiles(
        self,
        sketch,
        context,
        params,
        cut_shapes=None,
        boundary_region=None,
        face_region=None,
        prepared_region=None,
    ):
        profiles = adsk.core.ObjectCollection.create()
        if params['borderless']:
            for index in range(sketch.profiles.count):
                profiles.add(sketch.profiles.item(index))
            return profiles

        region = boundary_region or face_region or face_outline_in_sketch(
            context['face'],
            sketch,
        )
        if boundary_region:
            region_for_checks = prepare_face_region(
                boundary_region,
                0.0,
                0.0,
                max(params.get('cell_size', 1.0), 1.0),
            )
        else:
            region_for_checks = prepared_region or self._prepare_pattern_region(
                region,
                params,
                params['edge_margin'],
            )
        margin = params['edge_margin']
        for index in range(sketch.profiles.count):
            profile = sketch.profiles.item(index)
            center = self._profile_center(profile)
            in_boundary = (
                point_in_prepared_face_region(center, region_for_checks, True)
                if boundary_region
                else self._point_in_pattern_region(center, region_for_checks, margin, params)
            )
            in_shape = self._profile_matches_cut_shape(
                profile, center, cut_shapes, params, boundary_region
            )
            if in_boundary and in_shape:
                profiles.add(profile)
        return profiles

    @staticmethod
    def _point_tuple(point):
        return (point.x, point.y, point.z)

    @staticmethod
    def _vector_tuple(vector):
        return (vector.x, vector.y, vector.z)

    @staticmethod
    def _dot(left, right):
        return left[0] * right[0] + left[1] * right[1] + left[2] * right[2]

    @staticmethod
    def _unit(vector):
        length = math.sqrt(vector[0] ** 2 + vector[1] ** 2 + vector[2] ** 2)
        if length <= 1.0e-9:
            return None
        return (vector[0] / length, vector[1] / length, vector[2] / length)

    def _local_wall_cut_distance(self, context):
        selected = context['face']
        selected_plane = adsk.core.Plane.cast(selected.geometry)
        if not selected_plane:
            raise RuntimeError('Selected wall cut depth requires a planar face.')

        selected_normal = self._unit(self._vector_tuple(selected_plane.normal))
        if not selected_normal:
            raise RuntimeError('Fusion could not read the selected face normal.')
        selected_point = self._point_tuple(selected.pointOnFace)
        selected_token = selected.entityToken

        distances = []
        body = context.get('body') or selected.body
        for index in range(body.faces.count):
            candidate = body.faces.item(index)
            if candidate.entityToken == selected_token:
                continue
            candidate_plane = adsk.core.Plane.cast(candidate.geometry)
            if not candidate_plane:
                continue
            candidate_normal = self._unit(self._vector_tuple(candidate_plane.normal))
            if not candidate_normal:
                continue
            if abs(abs(self._dot(selected_normal, candidate_normal)) - 1.0) > 1.0e-4:
                continue
            candidate_point = self._point_tuple(candidate.pointOnFace)
            delta = (
                candidate_point[0] - selected_point[0],
                candidate_point[1] - selected_point[1],
                candidate_point[2] - selected_point[2],
            )
            distance = abs(self._dot(delta, selected_normal))
            if distance > 1.0e-5:
                distances.append(distance)

        if not distances:
            raise RuntimeError(
                'Could not estimate the selected wall thickness. Choose Through All '
                'if this body should be cut through completely.'
            )
        thickness = min(distances)
        overcut = max(min(thickness * 0.25, 0.05), 0.02)
        return thickness + overcut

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
        distance = self._local_wall_cut_distance(context)
        errors = []
        for direction in (
            adsk.fusion.ExtentDirections.NegativeExtentDirection,
            adsk.fusion.ExtentDirections.PositiveExtentDirection,
        ):
            extrude_input = self._create_cut_input(extrudes, profiles, participants)
            self._set_distance_extent(extrude_input, distance, direction)
            try:
                feature = extrudes.add(extrude_input)
                if feature:
                    return feature
            except RuntimeError as error:
                errors.append(str(error))
        raise RuntimeError(
            'Fusion could not cut through the selected wall thickness. '
            'Try the Through All cut depth if this is not a folded sheet-metal area. '
            + (' '.join(errors) if errors else '')
        )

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
