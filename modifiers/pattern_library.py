"""Registry-driven modifier: presets supply inputs, validation, and geometry."""

import math

import adsk.core
import adsk.fusion

from lib.cutter_geometry import Outline, TOL, minimum_web, spec_contours
from lib.material_mask import MaterialMask
from lib.geometry_helpers import (
    faces_outline_in_sketch,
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
        face_region = face_region or faces_outline_in_sketch(
            context.get('faces', [context['face']]), sketch
        )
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

    def _shape_specs(self, context, params, placement, usable):
        bounds, working, origin_x, origin_y, angle, _ = placement
        preset = preset_for(params['modifier_name'])

        def accept(spec, sample):
            outline = Outline(spec_contours(spec))
            x, y, u, v = outline.bounds
            if u < working[0] or x > working[2] or v < working[1] or y > working[3]:
                return None
            relation = usable.relation(outline)
            if relation == 'inside' or (relation == 'partial' and params.get('allow_partial_cuts')):
                return spec
            return None

        frame = Frame(
            bounds,
            working,
            origin_x,
            origin_y,
            angle,
            angle + params.get('tool_rotation', 0.0),
            accept,
        )
        frame.checkpoint = context.get('progress')
        preset.generate_specs(frame, params)
        return frame.specs

    def _build_plan(self, context, params, sketch, outline_only=False):
        progress = context.get('progress', lambda *_: None)
        progress('Reading face boundaries...', 5)
        face_region = faces_outline_in_sketch(context.get('faces', [context['face']]), sketch)
        material = MaterialMask(face_region['material_loops'])
        placement = self._frame(context, params, sketch, face_region)
        bounds = placement[0]
        borderless = params['borderless']
        if borderless:
            x, y, u, v = bounds
            base = MaterialMask([[(x,y), (u,y), (u,v), (x,v)]])
        else:
            base = material
        progress('Preparing borders and keep-outs...', 10)
        exclusions = self._keepout_pieces(context, sketch, params)
        usable = base.inset(0 if borderless else params['edge_margin'],
                            0 if borderless else self._internal_margin(params), exclusions,
                            lambda: progress('Preparing borders and keep-outs...', 10))
        progress('Calculating openings...', 15)
        specs = self._shape_specs(context, params, placement, usable)
        outlines = [Outline(spec_contours(spec)) for spec in specs]
        gap = minimum_web(outlines, progress)
        if gap is not None and gap <= TOL:
            raise ValueError('Neighbouring cutters touch or overlap. Increase spacing or change tool size or rotation.')
        split = params.get('allow_partial_cuts') and not outline_only
        boundary = {'drawing_loops': usable.loops} if split else None
        complexity = sum(self._spec_curve_count(spec) for spec in specs)
        if split:
            complexity += sum(len(loop) for loop in usable.loops)
        return {'params': dict(params), 'transform': list(sketch.transform.asArray()),
                'material': material, 'usable': usable, 'outlines': outlines, 'specs': specs,
                'gross_area': sum(face.area for face in context.get('faces', [context['face']])),
                'origin': context.get('pattern_origin_point'), 'min_web': gap,
                'complexity': complexity, 'boundary': boundary, 'outline_only': outline_only}

    def estimate_hole_count(self, context, params, outline_only=False):
        # Store only Python data, local to this execution. No Fusion entities
        # survive deleting the temporary sketch or a preview rollback.
        sketch = context['root_component'].sketches.addWithoutEdges(context['face'])
        try:
            context['pattern_plan'] = self._build_plan(context, params, sketch, outline_only)
            return len(context['pattern_plan']['specs'])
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
        if spec['type'] == 'curves':
            point = lambda p: adsk.core.Point3D.create(p[0], p[1], 0)
            for contour in spec['contours']:
                for curve in contour:
                    if curve['type'] == 'circle':
                        sketch.sketchCurves.sketchCircles.addByCenterRadius(point(curve['center']), curve['radius'])
                    elif curve['type'] == 'arc':
                        sketch.sketchCurves.sketchArcs.addByCenterStartSweep(
                            point(curve['center']), point(curve['start']), curve['sweep'])
                    else:
                        sketch.sketchCurves.sketchLines.addByTwoPoints(point(curve['start']), point(curve['end']))
        elif spec['type'] == 'circle':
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
            for hole in spec.get('holes', []):
                self._draw_polygon(sketch, hole)

    @staticmethod
    def _spec_curve_count(spec):
        if spec['type'] == 'curves':
            return sum(len(contour) for contour in spec['contours'])
        return ({'circle': 1, 'slot': 4, 'teardrop': 3, 'rounded_rect': 8}.get(
            spec['type'], len(spec.get('points', []))) + sum(len(hole) for hole in spec.get('holes', [])))

    def _spec_area(self, spec):
        """Use analytic cutter area for the retained-fragment percentage."""
        if spec['type'] == 'curves':
            return spec['area']
        if spec['type'] == 'circle':
            return math.pi * spec['radius'] ** 2
        if spec['type'] == 'slot':
            return (spec['length'] - spec['width']) * spec['width'] + math.pi * (spec['width'] / 2) ** 2
        if spec['type'] == 'rounded_rect':
            return spec['width'] * spec['height'] - (4 - math.pi) * spec['radius'] ** 2
        if spec['type'] == 'teardrop':
            r = spec['radius']
            d = spec['length'] - r
            phi = math.acos(max(-1.0, min(1.0, r / d)))
            return r * r * (math.pi - phi) + r * d * math.sin(phi)
        return self._shape_area(spec['points']) - sum(self._shape_area(hole) for hole in spec.get('holes', []))

    def generate(self, context, params, outline_only=False):
        component = context['root_component']
        # addWithoutEdges is important: the normal add method projects the face
        # boundary, which would otherwise become an unintended cut profile.
        sketch = component.sketches.addWithoutEdges(context['face'])
        preset = preset_for(params['modifier_name'])
        short_name = preset.display_short_name()
        sketch.name = 'Speed Holes - {} Sketch'.format(short_name)
        try:
            progress = context.get('progress', lambda *_: None)
            plan = context.pop('pattern_plan', None)
            if (not plan or plan['params'] != params
                    or plan.get('outline_only', False) != outline_only
                    or plan['transform'] != list(sketch.transform.asArray())):
                plan = self._build_plan(context, params, sketch, outline_only)
            specs = plan['specs']
            context['pattern_origin_point'] = plan['origin']
            if not specs:
                raise ValueError('No openings fit inside the selected pattern area.')
            sketch.isComputeDeferred = True
            try:
                for index, spec in enumerate(specs):
                    if index % 25 == 0:
                        progress('Drawing opening {} of {}...'.format(index + 1, len(specs)),
                                 25 + int(40 * index / len(specs)))
                    self._draw_spec(sketch, spec)
                progress('Building partial-cut boundaries...', 70)
                if not outline_only:
                    self._draw_partial_boundary(sketch, plan['boundary'], context)
                self._draw_origin_marker(
                    sketch,
                    context.get('pattern_origin_point'),
                    max(params['cell_size'] * 0.9, 1.0),
                )
            finally:
                sketch.isComputeDeferred = False
            if outline_only:
                sketch.isVisible = True
                return {'sketch': sketch, 'hole_count': len(specs)}
            progress('Solving cutting profiles...', 80)
            if sketch.profiles.count == 0:
                raise RuntimeError('Fusion did not detect any closed cutting profiles.')
            profiles, stats = self._solved_profiles(sketch, context, params, plan)
            if profiles.count == 0:
                raise RuntimeError('Fusion did not detect any closed cutting profiles inside the selected face area.')
            progress('Creating the cut...', 95)
            feature = self._add_cut_feature(component, profiles, context, params)
            if not feature:
                raise RuntimeError('Fusion could not create the pattern cut.')
            feature.name = 'Speed Holes - {} Cut'.format(short_name)
            return {'sketch': sketch, 'feature': feature, 'hole_count': profiles.count, 'stats': stats}
        except Exception:
            if sketch and sketch.isValid:
                sketch.deleteMe()
            raise
