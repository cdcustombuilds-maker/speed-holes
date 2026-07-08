"""Registry-driven modifier: presets supply inputs, validation, and geometry."""

import math

import adsk.core
import adsk.fusion

from lib.geometry_helpers import (
    face_outline_in_sketch,
    inset_bounds,
    model_bounding_boxes_in_sketch,
)
from modifiers.engine import (
    PatternEngineModifier,
    create_input_from_def,
    read_input_from_def,
)
from modifiers.presets import (
    ALL_INPUT_DEFS,
    PRESETS,
    SHARED_INPUT_DEFS,
    TOOL_INPUT_IDS,
    Frame,
    preset_for,
)
from modifiers.presets._shared import (
    sample_circle,
    sample_rounded_rect,
    sample_slot,
    sample_teardrop,
)


class PatternLibraryModifier(PatternEngineModifier):
    names = tuple(preset.name for preset in PRESETS)
    name = names[0]
    tool_input_ids = TOOL_INPUT_IDS

    def create_inputs(self, command_inputs, groups=None):
        super().create_inputs(command_inputs, groups)
        shared_ids = {definition.id for definition in SHARED_INPUT_DEFS}
        for definition in ALL_INPUT_DEFS:
            if definition.id not in shared_ids:
                target = (groups or {}).get(definition.group, command_inputs)
                create_input_from_def(target, definition)

    def read_inputs(self, command_inputs):
        modifier = command_inputs.itemById('modifier').selectedItem
        params = {'modifier_name': modifier.name if modifier else self.name}
        for definition in ALL_INPUT_DEFS:
            params[definition.id] = read_input_from_def(command_inputs, definition)
        return params

    def validate(self, context, params):
        preset = preset_for(params.get('modifier_name'))
        allow_web_ge_cell = bool(
            preset.allows_web_ge_cell and preset.allows_web_ge_cell(params)
        )
        self.validate_shared(context, params, allow_web_ge_cell)
        if preset.validate:
            preset.validate(params)

    def _frame(self, context, params, sketch, face_region=None):
        face_region = face_region or face_outline_in_sketch(context['face'], sketch)
        if face_region.get('fallback'):
            context['app'].log(
                'Speed Holes used rectangular face bounds because the selected face outline could not be sampled.'
            )
        if params['borderless']:
            working = model_bounding_boxes_in_sketch(
                [body.boundingBox for body in context.get('target_bodies', [context['body']])],
                sketch,
            )
            preset = preset_for(params.get('modifier_name'))
            overrun = (
                preset.borderless_overrun(params)
                if preset.borderless_overrun
                else params['cell_size']
            )
            bounds = (
                working[0] - overrun, working[1] - overrun,
                working[2] + overrun, working[3] + overrun,
            )
        else:
            working = face_region['bounds']
            bounds = inset_bounds(face_region['bounds'], params['edge_margin'])
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            raise ValueError('The external border margin leaves no area for openings.')

        origin_x = (working[0] + working[2]) * 0.5
        origin_y = (working[1] + working[3]) * 0.5
        if context.get('origin_entity'):
            point = sketch.modelToSketchSpace(self._entity_point(context['origin_entity']))
            origin_x, origin_y = point.x, point.y
        origin_x, origin_y = self._apply_origin_offset(origin_x, origin_y, params)
        context['pattern_origin_point'] = (origin_x, origin_y)
        angle = params['rotation']
        edge = context.get('alignment_edge')
        if edge:
            start = sketch.modelToSketchSpace(edge.startVertex.geometry)
            end = sketch.modelToSketchSpace(edge.endVertex.geometry)
            dx, dy = end.x - start.x, end.y - start.y
            if math.hypot(dx, dy) <= 1.0e-7:
                raise ValueError('The alignment edge is perpendicular to the selected face.')
            angle += math.atan2(dy, dx)
        return bounds, working, origin_x, origin_y, angle, face_region

    def _shape_specs(
        self,
        context,
        params,
        sketch,
        stop_after=None,
        face_region=None,
        prepared_region=None,
    ):
        bounds, working, origin_x, origin_y, angle, region = self._frame(
            context,
            params,
            sketch,
            face_region,
        )
        if not params['borderless'] and prepared_region is None:
            prepared_region = self._prepare_pattern_region(
                region,
                params,
                params['edge_margin'],
            )
        region_for_checks = prepared_region or region
        preset = preset_for(params['modifier_name'])

        def accept(spec, sample):
            return self._accepted_spec(
                spec,
                sample,
                bounds,
                working,
                params,
                region_for_checks,
                keep_full_partial=preset.keep_full_partial,
            )

        frame = Frame(
            bounds,
            working,
            origin_x,
            origin_y,
            angle,
            angle + params.get('tool_rotation', 0.0),
            accept,
            stop_after,
            candidate_limit=self.maximum_holes * 50,
        )
        preset.generate_specs(frame, params)
        return frame.specs

    def estimate_hole_count(self, context, params):
        # A temporary, uncommitted sketch gives the same face coordinate system
        # as generation. Deleting it leaves no timeline object behind.
        sketch = context['root_component'].sketches.addWithoutEdges(context['face'])
        try:
            face_region = face_outline_in_sketch(context['face'], sketch)
            prepared_region = self._prepare_pattern_region(
                face_region,
                params,
                params['edge_margin'],
            )
            return len(
                self._shape_specs(
                    context,
                    params,
                    sketch,
                    self.maximum_holes,
                    face_region,
                    prepared_region,
                )
            )
        finally:
            sketch.deleteMe()

    @staticmethod
    def _draw_polygon(sketch, points):
        lines = sketch.sketchCurves.sketchLines
        for index, start in enumerate(points):
            end = points[(index + 1) % len(points)]
            lines.addByTwoPoints(
                adsk.core.Point3D.create(start[0], start[1], 0),
                adsk.core.Point3D.create(end[0], end[1], 0),
            )

    @staticmethod
    def _draw_slot(sketch, spec):
        cx, cy = spec['center']
        angle = spec['angle']
        radius = spec['width'] * 0.5
        half = (spec['length'] - spec['width']) * 0.5
        ux, uy = math.cos(angle), math.sin(angle)
        vx, vy = -uy, ux
        left = (cx - half * ux, cy - half * uy)
        right = (cx + half * ux, cy + half * uy)
        top_left = (left[0] + radius * vx, left[1] + radius * vy)
        bottom_left = (left[0] - radius * vx, left[1] - radius * vy)
        top_right = (right[0] + radius * vx, right[1] + radius * vy)
        bottom_right = (right[0] - radius * vx, right[1] - radius * vy)
        lines = sketch.sketchCurves.sketchLines
        arcs = sketch.sketchCurves.sketchArcs
        point = lambda value: adsk.core.Point3D.create(value[0], value[1], 0)
        lines.addByTwoPoints(point(top_left), point(top_right))
        arcs.addByCenterStartSweep(point(right), point(top_right), -math.pi)
        lines.addByTwoPoints(point(bottom_right), point(bottom_left))
        arcs.addByCenterStartSweep(point(left), point(bottom_left), -math.pi)

    @staticmethod
    def _draw_teardrop(sketch, spec):
        cx, cy = spec['center']
        radius = spec['radius']
        angle = spec['angle']
        apex_distance = spec['length'] - radius
        phi = math.acos(max(-1.0, min(1.0, radius / apex_distance)))
        point = lambda x, y: adsk.core.Point3D.create(x, y, 0)
        tangent_plus = point(
            cx + radius * math.cos(angle + phi), cy + radius * math.sin(angle + phi)
        )
        apex = point(
            cx + apex_distance * math.cos(angle), cy + apex_distance * math.sin(angle)
        )
        arcs = sketch.sketchCurves.sketchArcs
        lines = sketch.sketchCurves.sketchLines
        # Major arc from T+ counter-clockwise around the back of the circle to
        # T-. The tangent lines reuse the arc's own endpoints so the profile
        # solver sees one exactly closed loop.
        arc = arcs.addByCenterStartSweep(
            point(cx, cy), tangent_plus, 2.0 * math.pi - 2.0 * phi
        )
        line = lines.addByTwoPoints(arc.endSketchPoint, apex)
        lines.addByTwoPoints(line.endSketchPoint, arc.startSketchPoint)

    @staticmethod
    def _draw_rounded_rect(sketch, spec):
        cx, cy = spec['center']
        half_w = spec['width'] * 0.5
        half_h = spec['height'] * 0.5
        radius = spec['radius']
        angle = spec['angle']
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        point = lambda x, y: adsk.core.Point3D.create(
            cx + x * cos_a - y * sin_a, cy + x * sin_a + y * cos_a, 0
        )
        lines = sketch.sketchCurves.sketchLines
        arcs = sketch.sketchCurves.sketchArcs
        # Counter-clockwise: four edges with a quarter-circle fillet at each
        # corner. Endpoints are computed identically on both sides of every
        # joint, so the loop closes exactly.
        lines.addByTwoPoints(point(half_w, -half_h + radius), point(half_w, half_h - radius))
        arcs.addByCenterStartSweep(
            point(half_w - radius, half_h - radius), point(half_w, half_h - radius), math.pi * 0.5
        )
        lines.addByTwoPoints(point(half_w - radius, half_h), point(-half_w + radius, half_h))
        arcs.addByCenterStartSweep(
            point(-half_w + radius, half_h - radius), point(-half_w + radius, half_h), math.pi * 0.5
        )
        lines.addByTwoPoints(point(-half_w, half_h - radius), point(-half_w, -half_h + radius))
        arcs.addByCenterStartSweep(
            point(-half_w + radius, -half_h + radius), point(-half_w, -half_h + radius), math.pi * 0.5
        )
        lines.addByTwoPoints(point(-half_w + radius, -half_h), point(half_w - radius, -half_h))
        arcs.addByCenterStartSweep(
            point(half_w - radius, -half_h + radius), point(half_w - radius, -half_h), math.pi * 0.5
        )

    def _draw_spec(self, sketch, spec):
        if spec['type'] == 'circle':
            sketch.sketchCurves.sketchCircles.addByCenterRadius(
                adsk.core.Point3D.create(spec['center'][0], spec['center'][1], 0),
                spec['radius'],
            )
        elif spec['type'] == 'slot':
            self._draw_slot(sketch, spec)
        elif spec['type'] == 'teardrop':
            self._draw_teardrop(sketch, spec)
        elif spec['type'] == 'rounded_rect':
            self._draw_rounded_rect(sketch, spec)
        else:
            self._draw_polygon(sketch, spec['points'])

    def _spec_points(self, spec):
        if spec['type'] == 'circle':
            center = spec['center']
            return sample_circle(center[0], center[1], spec['radius'], 48)
        if spec['type'] == 'slot':
            center = spec['center']
            return sample_slot(
                center[0], center[1], spec['length'], spec['width'], spec['angle']
            )
        if spec['type'] == 'teardrop':
            center = spec['center']
            return sample_teardrop(
                center[0], center[1], spec['radius'], spec['length'], spec['angle']
            )
        if spec['type'] == 'rounded_rect':
            center = spec['center']
            return sample_rounded_rect(
                center[0],
                center[1],
                spec['width'],
                spec['height'],
                spec['radius'],
                spec['angle'],
            )
        return spec['points']

    def generate(self, context, params):
        component = context['root_component']
        # addWithoutEdges is important: the normal add method projects the face
        # boundary, which would otherwise become an unintended cut profile.
        sketch = component.sketches.addWithoutEdges(context['face'])
        preset = preset_for(params['modifier_name'])
        short_name = preset.display_short_name()
        sketch.name = 'Speed Holes - {} Sketch'.format(short_name)
        try:
            face_region = face_outline_in_sketch(context['face'], sketch)
            prepared_region = self._prepare_pattern_region(
                face_region,
                params,
                params['edge_margin'],
            )
            specs = self._shape_specs(
                context,
                params,
                sketch,
                self.maximum_holes,
                face_region,
                prepared_region,
            )
            if not specs:
                raise ValueError('No openings fit inside the selected pattern area.')
            if len(specs) > self.maximum_holes:
                raise ValueError('The pattern exceeds the {} opening limit.'.format(self.maximum_holes))
            sketch.isComputeDeferred = True
            try:
                for spec in specs:
                    self._draw_spec(sketch, spec)
                boundary_region = self._add_partial_boundary(
                    sketch,
                    context,
                    params,
                    face_region,
                )
                self._draw_origin_marker(
                    sketch,
                    context.get('pattern_origin_point'),
                    max(params['cell_size'] * 0.9, 1.0),
                )
            finally:
                sketch.isComputeDeferred = False
            if sketch.profiles.count == 0:
                raise RuntimeError('Fusion did not detect any closed cutting profiles.')
            cut_shapes = [self._spec_points(spec) for spec in specs]
            profiles = self._cut_profiles(
                sketch,
                context,
                params,
                cut_shapes,
                boundary_region,
                face_region,
                prepared_region,
            )
            if profiles.count == 0:
                raise RuntimeError('Fusion did not detect any closed cutting profiles inside the selected face area.')
            feature = self._add_cut_feature(component, profiles, context, params)
            if not feature:
                raise RuntimeError('Fusion could not create the pattern cut.')
            feature.name = 'Speed Holes - {} Cut'.format(short_name)
            return {'sketch': sketch, 'feature': feature, 'hole_count': len(specs)}
        except Exception:
            if sketch and sketch.isValid:
                sketch.deleteMe()
            raise
