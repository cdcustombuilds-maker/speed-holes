"""Pre-made Speed Holes pattern library."""

import math

import adsk.core
import adsk.fusion

from lib.geometry_helpers import (
    face_outline_in_sketch,
    inset_bounds,
    model_bounding_boxes_in_sketch,
    point_in_bounds,
    regular_polygon_points,
    rotated_grid_extents,
)
from modifiers.honeycomb_hex import HoneycombHexModifier


class PatternLibraryModifier(HoneycombHexModifier):
    names = (
        'Honeycomb Hex Pattern',
        'Round Hole Grid',
        'Staggered Round Holes',
        'Rounded Slots',
        'Staggered Rounded Slots',
        'Diamond Mesh',
        'Square Grid',
        'Triangle Mesh',
        'Radial Spoke Pattern',
        'Gradient Hole Pattern',
    )
    name = names[0]

    tool_input_ids = (
        'cell_size',
        'web_thickness',
        'rotation',
        'tool_rotation',
        'hole_diameter',
        'slot_length',
        'slot_width',
        'diamond_width',
        'diamond_height',
        'radial_inner_radius',
        'radial_outer_radius',
        'radial_spoke_width',
        'radial_spoke_count',
        'gradient_min_diameter',
        'gradient_max_diameter',
        'gradient_axis',
        'gradient_reverse',
        'gradient_layout',
        'gradient_spacing',
    )

    def create_inputs(self, command_inputs):
        super().create_inputs(command_inputs)
        command_inputs.addValueInput(
            'hole_diameter', 'Hole diameter', 'mm', adsk.core.ValueInput.createByString('20 mm')
        )
        command_inputs.addValueInput(
            'slot_length', 'Slot length', 'mm', adsk.core.ValueInput.createByString('30 mm')
        )
        command_inputs.addValueInput(
            'slot_width', 'Slot width', 'mm', adsk.core.ValueInput.createByString('10 mm')
        )
        command_inputs.addValueInput(
            'diamond_width', 'Diamond width', 'mm', adsk.core.ValueInput.createByString('28 mm')
        )
        command_inputs.addValueInput(
            'diamond_height', 'Diamond height', 'mm', adsk.core.ValueInput.createByString('20 mm')
        )
        command_inputs.addValueInput(
            'radial_inner_radius', 'Inner radius', 'mm', adsk.core.ValueInput.createByString('25 mm')
        )
        command_inputs.addValueInput(
            'radial_outer_radius', 'Outer radius', 'mm', adsk.core.ValueInput.createByString('100 mm')
        )
        command_inputs.addValueInput(
            'radial_spoke_width', 'Spoke opening width', 'mm', adsk.core.ValueInput.createByString('12 mm')
        )
        command_inputs.addIntegerSpinnerCommandInput(
            'radial_spoke_count', 'Spoke count', 3, 100, 1, 12
        )
        command_inputs.addValueInput(
            'gradient_min_diameter', 'Minimum diameter', 'mm', adsk.core.ValueInput.createByString('8 mm')
        )
        command_inputs.addValueInput(
            'gradient_max_diameter', 'Maximum diameter', 'mm', adsk.core.ValueInput.createByString('28 mm')
        )
        axis = command_inputs.addDropDownCommandInput(
            'gradient_axis', 'Gradient direction', adsk.core.DropDownStyles.TextListDropDownStyle
        )
        axis.listItems.add('Horizontal', True, '')
        axis.listItems.add('Vertical', False, '')
        axis.listItems.add('Radial', False, '')
        command_inputs.addBoolValueInput(
            'gradient_reverse', 'Reverse size gradient', True, '', False
        )
        layout = command_inputs.addDropDownCommandInput(
            'gradient_layout', 'Hole layout', adsk.core.DropDownStyles.TextListDropDownStyle
        )
        layout.listItems.add('Square grid', True, '')
        layout.listItems.add('Radial rings', False, '')
        spacing = command_inputs.addDropDownCommandInput(
            'gradient_spacing', 'Spacing rule', adsk.core.DropDownStyles.TextListDropDownStyle
        )
        spacing.listItems.add('Fixed centres', True, '')
        spacing.listItems.add('Follow hole size', False, '')

    def read_inputs(self, command_inputs):
        params = super().read_inputs(command_inputs)
        modifier = command_inputs.itemById('modifier').selectedItem
        params.update(
            {
                'modifier_name': modifier.name if modifier else self.name,
                'hole_diameter': command_inputs.itemById('hole_diameter').value,
                'slot_length': command_inputs.itemById('slot_length').value,
                'slot_width': command_inputs.itemById('slot_width').value,
                'diamond_width': command_inputs.itemById('diamond_width').value,
                'diamond_height': command_inputs.itemById('diamond_height').value,
                'radial_inner_radius': command_inputs.itemById('radial_inner_radius').value,
                'radial_outer_radius': command_inputs.itemById('radial_outer_radius').value,
                'radial_spoke_width': command_inputs.itemById('radial_spoke_width').value,
                'radial_spoke_count': command_inputs.itemById('radial_spoke_count').value,
                'gradient_min_diameter': command_inputs.itemById('gradient_min_diameter').value,
                'gradient_max_diameter': command_inputs.itemById('gradient_max_diameter').value,
                'gradient_axis': command_inputs.itemById('gradient_axis').selectedItem.name,
                'gradient_reverse': command_inputs.itemById('gradient_reverse').value,
                'gradient_layout': command_inputs.itemById('gradient_layout').selectedItem.name,
                'gradient_spacing': command_inputs.itemById('gradient_spacing').selectedItem.name,
            }
        )
        return params

    def validate(self, context, params):
        super().validate(context, params)
        name = params.get('modifier_name', self.name)
        if 'Round Hole' in name and params['hole_diameter'] <= 0:
            raise ValueError('Hole diameter must be greater than zero.')
        if 'Round Hole' in name and params['hole_diameter'] >= params['cell_size']:
            raise ValueError('Hole diameter must be smaller than cell size.')
        if 'Slot' in name:
            if params['slot_width'] <= 0 or params['slot_length'] <= params['slot_width']:
                raise ValueError('Slot length must be greater than slot width, and both must be positive.')
            if params['slot_length'] >= params['cell_size']:
                raise ValueError('Slot length must be smaller than cell size.')
        if name == 'Diamond Mesh' and (
            params['diamond_width'] <= 0 or params['diamond_height'] <= 0
        ):
            raise ValueError('Diamond width and height must be greater than zero.')
        if name == 'Radial Spoke Pattern':
            if params['radial_inner_radius'] < 0:
                raise ValueError('Inner radius cannot be negative.')
            if params['radial_outer_radius'] <= params['radial_inner_radius']:
                raise ValueError('Outer radius must be greater than inner radius.')
            if params['radial_spoke_width'] <= 0:
                raise ValueError('Spoke opening width must be greater than zero.')
            if params['radial_spoke_width'] >= (
                params['radial_outer_radius'] - params['radial_inner_radius']
            ):
                raise ValueError('Spoke opening width must be smaller than its radial length.')
        if name == 'Gradient Hole Pattern':
            if params['gradient_min_diameter'] <= 0:
                raise ValueError('Minimum diameter must be greater than zero.')
            if params['gradient_max_diameter'] < params['gradient_min_diameter']:
                raise ValueError('Maximum diameter must be at least the minimum diameter.')
            if (
                params['gradient_spacing'] == 'Fixed centres'
                and params['gradient_max_diameter'] >= params['cell_size']
            ):
                raise ValueError('Maximum diameter must be smaller than cell size.')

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
            overrun = params['cell_size']
            if (
                params.get('modifier_name') == 'Gradient Hole Pattern'
                and params.get('gradient_spacing') == 'Follow hole size'
            ):
                overrun = max(
                    overrun,
                    params['gradient_max_diameter'] + params['web_thickness'],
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

    @staticmethod
    def _rotate_point(x, y, origin_x, origin_y, angle):
        dx, dy = x - origin_x, y - origin_y
        return (
            origin_x + dx * math.cos(angle) - dy * math.sin(angle),
            origin_y + dx * math.sin(angle) + dy * math.cos(angle),
        )

    def _grid_centers(self, bounds, origin_x, origin_y, angle, pitch_x, pitch_y, stagger):
        local = rotated_grid_extents(bounds, -angle, origin_x, origin_y)
        min_row = int(math.floor((local[1] - origin_y) / pitch_y)) - 1
        max_row = int(math.ceil((local[3] - origin_y) / pitch_y)) + 1
        min_col = int(math.floor((local[0] - origin_x) / pitch_x)) - 2
        max_col = int(math.ceil((local[2] - origin_x) / pitch_x)) + 2
        for row in range(min_row, max_row + 1):
            y = origin_y + row * pitch_y
            offset = pitch_x * 0.5 if stagger and row % 2 else 0.0
            for column in range(min_col, max_col + 1):
                x = origin_x + column * pitch_x + offset
                yield self._rotate_point(x, y, origin_x, origin_y, angle), row, column

    def _radial_centers(self, bounds, origin_x, origin_y, angle, pitch):
        """Yield concentric rings with radial and chord spacing close to pitch."""
        yield (origin_x, origin_y), 0, 0
        farthest = max(
            math.hypot(x - origin_x, y - origin_y)
            for x, y in (
                (bounds[0], bounds[1]), (bounds[0], bounds[3]),
                (bounds[2], bounds[1]), (bounds[2], bounds[3]),
            )
        )
        ring_count = int(math.ceil(farthest / pitch)) + 1
        for ring in range(1, ring_count + 1):
            radius = ring * pitch
            # floor makes each chord at least the requested fixed pitch. Six is
            # exact on the first ring and prevents degenerate inner rings.
            half_angle = math.asin(min(1.0, pitch / (2.0 * radius)))
            count = max(6, int(math.floor(math.pi / half_angle)))
            for index in range(count):
                theta = angle + index * 2.0 * math.pi / count
                yield (
                    (origin_x + radius * math.cos(theta), origin_y + radius * math.sin(theta)),
                    ring,
                    index,
                )

    @staticmethod
    def _sample_circle(cx, cy, radius, count=12):
        return [
            (cx + radius * math.cos(index * 2 * math.pi / count), cy + radius * math.sin(index * 2 * math.pi / count))
            for index in range(count)
        ]

    @staticmethod
    def _sample_slot(cx, cy, length, width, angle):
        radius = width * 0.5
        half = (length - width) * 0.5
        points = []
        for end_sign in (-1, 1):
            end_x = cx + end_sign * half * math.cos(angle)
            end_y = cy + end_sign * half * math.sin(angle)
            base = angle if end_sign > 0 else angle + math.pi
            for index in range(13):
                theta = base - math.pi * 0.5 + index * math.pi / 12.0
                points.append((end_x + radius * math.cos(theta), end_y + radius * math.sin(theta)))
        return points

    @staticmethod
    def _points_cross_bounds(points, bounds):
        return (
            max(p[0] for p in points) >= bounds[0]
            and min(p[0] for p in points) <= bounds[2]
            and max(p[1] for p in points) >= bounds[1]
            and min(p[1] for p in points) <= bounds[3]
        )

    @staticmethod
    def _inside_ratio(points, bounds):
        if not points:
            return 0.0
        inside = sum(1 for point in points if point_in_bounds(point, bounds))
        return inside / len(points)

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

    @staticmethod
    def _clip_polygon_to_bounds(points, bounds):
        def clip_edge(vertices, inside, intersect):
            if not vertices:
                return []
            clipped = []
            previous = vertices[-1]
            previous_inside = inside(previous)
            for current in vertices:
                current_inside = inside(current)
                if current_inside:
                    if not previous_inside:
                        clipped.append(intersect(previous, current))
                    clipped.append(current)
                elif previous_inside:
                    clipped.append(intersect(previous, current))
                previous = current
                previous_inside = current_inside
            return clipped

        def vertical(x_value):
            def intersect(start, end):
                dx = end[0] - start[0]
                if abs(dx) <= 1.0e-9:
                    return (x_value, start[1])
                ratio = (x_value - start[0]) / dx
                return (x_value, start[1] + ratio * (end[1] - start[1]))
            return intersect

        def horizontal(y_value):
            def intersect(start, end):
                dy = end[1] - start[1]
                if abs(dy) <= 1.0e-9:
                    return (start[0], y_value)
                ratio = (y_value - start[1]) / dy
                return (start[0] + ratio * (end[0] - start[0]), y_value)
            return intersect

        min_x, min_y, max_x, max_y = bounds
        clipped = list(points)
        clipped = clip_edge(clipped, lambda point: point[0] >= min_x, vertical(min_x))
        clipped = clip_edge(clipped, lambda point: point[0] <= max_x, vertical(max_x))
        clipped = clip_edge(clipped, lambda point: point[1] >= min_y, horizontal(min_y))
        clipped = clip_edge(clipped, lambda point: point[1] <= max_y, horizontal(max_y))
        return clipped

    def _accepted_spec(self, spec, points, bounds, working, params, region=None):
        margin = 0.0 if params['borderless'] else params['edge_margin']
        if region and not params['borderless']:
            complete = all(
                self._point_in_pattern_region(point, region, margin, params)
                for point in points
            )
        else:
            complete = all(point_in_bounds(point, bounds) for point in points)
        crosses_working = self._points_cross_bounds(points, working)
        if complete:
            if params['borderless'] and not crosses_working:
                return None
            return spec
        if not params.get('allow_partial_cuts'):
            return None
        if not self._points_cross_bounds(points, bounds) or not crosses_working:
            return None
        minimum_ratio = params.get('fill_small_holes', 0) / 100.0
        ratio = (
            self._inside_region_ratio(points, region, margin, params)
            if region and not params['borderless']
            else self._inside_ratio(points, bounds)
        )
        if region and not params['borderless'] and not region.get('fallback'):
            return spec if ratio > 0 else None
        if ratio < minimum_ratio:
            return None
        if region and not params['borderless']:
            clipped = self._partial_points_in_region(points, region, margin, params)
            if len(clipped) < 3:
                return None
            return {'type': 'polygon', 'points': clipped}
        clipped = self._clip_polygon_to_bounds(points, bounds)
        if len(clipped) < 3:
            return None
        return {'type': 'polygon', 'points': clipped}

    def _shape_specs(
        self,
        context,
        params,
        sketch,
        stop_after=None,
        face_region=None,
        prepared_region=None,
    ):
        name = params['modifier_name']
        if name == self.name:
            return [
                {'type': 'polygon', 'points': points}
                for points in self._layout(
                    context,
                    params,
                    sketch,
                    stop_after,
                    face_region,
                    prepared_region,
                )
            ]

        bounds, working, ox, oy, angle, region = self._frame(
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
        tool_angle = angle + params.get('tool_rotation', 0.0)
        specs = []

        def append(spec, sample):
            accepted = self._accepted_spec(
                spec,
                sample,
                bounds,
                working,
                params,
                region_for_checks,
            )
            if accepted:
                specs.append(accepted)
                return stop_after is not None and len(specs) > stop_after
            return False

        def append_for_boundary_split(spec, sample):
            if self._points_cross_bounds(sample, bounds) and self._points_cross_bounds(sample, working):
                specs.append(spec)
                return stop_after is not None and len(specs) > stop_after
            return False

        if name == 'Radial Spoke Pattern':
            inner = params['radial_inner_radius']
            outer = params['radial_outer_radius']
            length = outer - inner
            center_radius = (outer + inner) * 0.5
            for index in range(params['radial_spoke_count']):
                spoke_angle = angle + index * 2.0 * math.pi / params['radial_spoke_count']
                cx = ox + center_radius * math.cos(spoke_angle)
                cy = oy + center_radius * math.sin(spoke_angle)
                sample = self._sample_slot(cx, cy, length, params['radial_spoke_width'], spoke_angle)
                spec = {'type': 'slot', 'center': (cx, cy), 'length': length, 'width': params['radial_spoke_width'], 'angle': spoke_angle}
                if params.get('allow_partial_cuts') and not params['borderless']:
                    done = append_for_boundary_split(spec, sample)
                else:
                    done = append(spec, sample)
                if done:
                    break
            return specs

        stagger = name in ('Staggered Round Holes', 'Staggered Rounded Slots')
        pitch_x = params['cell_size']
        pitch_y = params['cell_size']
        if stagger:
            pitch_y = params['cell_size'] * math.sqrt(3.0) * 0.5
        if name == 'Diamond Mesh':
            pitch_x = params['diamond_width'] + params['web_thickness']
            pitch_y = params['diamond_height'] + params['web_thickness']

        gradient_axis = params.get('gradient_axis', 'Horizontal')
        gradient_bounds = None
        gradient_radius = None
        if name == 'Gradient Hole Pattern':
            if gradient_axis == 'Radial':
                gradient_radius = max(
                    math.hypot(x - ox, y - oy)
                    for x, y in (
                        (working[0], working[1]),
                        (working[0], working[3]),
                        (working[2], working[1]),
                        (working[2], working[3]),
                    )
                )
            else:
                gradient_bounds = rotated_grid_extents(working, -angle, ox, oy)

        if name == 'Gradient Hole Pattern':
            reverse = bool(params.get('gradient_reverse', False))
            variable_spacing = params.get('gradient_spacing') == 'Follow hole size'
            pitch = (
                params['gradient_min_diameter'] + params['web_thickness']
                if variable_spacing else params['cell_size']
            )
            if pitch <= 0:
                raise ValueError('The gradient spacing must be greater than zero.')
            if params.get('gradient_layout') == 'Radial rings':
                centers = self._radial_centers(bounds, ox, oy, angle, pitch)
            else:
                centers = self._grid_centers(bounds, ox, oy, angle, pitch, pitch, False)

            candidates = []
            partial_specs = []
            candidate_limit = self.maximum_holes * 50
            for (cx, cy), row, column in centers:
                if gradient_axis == 'Radial':
                    ratio = 0.0 if not gradient_radius else math.hypot(cx - ox, cy - oy) / gradient_radius
                else:
                    local_center = self._rotate_point(cx, cy, ox, oy, -angle)
                    horizontal = gradient_axis == 'Horizontal'
                    axis_value = local_center[0] if horizontal else local_center[1]
                    low = gradient_bounds[0] if horizontal else gradient_bounds[1]
                    high = gradient_bounds[2] if horizontal else gradient_bounds[3]
                    ratio = 0.5 if high <= low else (axis_value - low) / (high - low)
                ratio = max(0.0, min(1.0, ratio))
                if reverse:
                    ratio = 1.0 - ratio
                diameter = params['gradient_min_diameter'] + ratio * (
                    params['gradient_max_diameter'] - params['gradient_min_diameter']
                )
                radius = diameter * 0.5
                spec = {'type': 'circle', 'center': (cx, cy), 'radius': radius}
                sample = self._sample_circle(cx, cy, radius, 48)
                accepted = self._accepted_spec(
                    spec,
                    sample,
                    bounds,
                    working,
                    params,
                    region_for_checks,
                )
                if accepted:
                    if not variable_spacing:
                        specs.append(accepted)
                        if stop_after is not None and len(specs) > stop_after:
                            break
                        continue
                    if accepted['type'] != 'circle':
                        partial_specs.append(accepted)
                        if stop_after is not None and len(specs) + len(partial_specs) > stop_after:
                            break
                        continue
                    candidates.append((cx, cy, radius))
                    if len(candidates) > candidate_limit:
                        raise ValueError(
                            'The adaptive gradient is too dense to compute efficiently. '
                            'Increase the minimum diameter or web thickness.'
                        )

            if not variable_spacing:
                return specs

            # Place larger openings first. For adaptive spacing this preserves
            # them, then fills the remaining area with smaller openings while
            # maintaining the requested minimum edge-to-edge web gap.
            candidates.sort(key=lambda candidate: candidate[2], reverse=True)
            bucket_size = params['gradient_max_diameter'] + params['web_thickness']
            buckets = {}
            specs.extend(partial_specs)
            for cx, cy, radius in candidates:
                bucket_x = int(math.floor(cx / bucket_size))
                bucket_y = int(math.floor(cy / bucket_size))
                neighbours = (
                    candidate
                    for x_offset in (-1, 0, 1)
                    for y_offset in (-1, 0, 1)
                    for candidate in buckets.get((bucket_x + x_offset, bucket_y + y_offset), ())
                )
                if any(
                    math.hypot(cx - other_x, cy - other_y)
                    < radius + other_radius + params['web_thickness'] - 1.0e-7
                    for other_x, other_y, other_radius in neighbours
                ):
                    continue
                buckets.setdefault((bucket_x, bucket_y), []).append((cx, cy, radius))
                specs.append({'type': 'circle', 'center': (cx, cy), 'radius': radius})
                if stop_after is not None and len(specs) > stop_after:
                    break
            return specs

        for (cx, cy), row, column in self._grid_centers(bounds, ox, oy, angle, pitch_x, pitch_y, stagger):
            if name in ('Round Hole Grid', 'Staggered Round Holes'):
                radius = params['hole_diameter'] * 0.5
                if append({'type': 'circle', 'center': (cx, cy), 'radius': radius}, self._sample_circle(cx, cy, radius, 48)):
                    break
            elif name in ('Rounded Slots', 'Staggered Rounded Slots'):
                sample = self._sample_slot(
                    cx, cy, params['slot_length'], params['slot_width'], tool_angle
                )
                if append({'type': 'slot', 'center': (cx, cy), 'length': params['slot_length'], 'width': params['slot_width'], 'angle': tool_angle}, sample):
                    break
            elif name == 'Diamond Mesh':
                local = [(0, params['diamond_height'] * 0.5), (params['diamond_width'] * 0.5, 0), (0, -params['diamond_height'] * 0.5), (-params['diamond_width'] * 0.5, 0)]
                points = [self._rotate_point(cx + x, cy + y, cx, cy, tool_angle) for x, y in local]
                if append({'type': 'polygon', 'points': points}, points):
                    break
            elif name == 'Square Grid':
                size = params['cell_size'] - params['web_thickness']
                points = regular_polygon_points(
                    cx, cy, size / math.sqrt(2.0), 4, tool_angle + math.pi / 4.0
                )
                if append({'type': 'polygon', 'points': points}, points):
                    break
            elif name == 'Triangle Mesh':
                side = params['cell_size'] - params['web_thickness']
                radius = side / math.sqrt(3.0)
                points = regular_polygon_points(
                    cx,
                    cy,
                    radius,
                    3,
                    tool_angle + (math.pi / 2.0 if (row + column) % 2 else -math.pi / 2.0),
                )
                if append({'type': 'polygon', 'points': points}, points):
                    break
        return specs

    def estimate_hole_count(self, context, params):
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
            lines.addByTwoPoints(adsk.core.Point3D.create(start[0], start[1], 0), adsk.core.Point3D.create(end[0], end[1], 0))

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

    def _spec_points(self, spec):
        if spec['type'] == 'circle':
            center = spec['center']
            return self._sample_circle(center[0], center[1], spec['radius'], 48)
        if spec['type'] == 'slot':
            center = spec['center']
            return self._sample_slot(
                center[0], center[1], spec['length'], spec['width'], spec['angle']
            )
        return spec['points']

    def generate(self, context, params):
        if params['modifier_name'] == self.name:
            return super().generate(context, params)
        component = context['root_component']
        sketch = component.sketches.addWithoutEdges(context['face'])
        short_name = params['modifier_name'].replace(' Pattern', '')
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
                    if spec['type'] == 'circle':
                        sketch.sketchCurves.sketchCircles.addByCenterRadius(
                            adsk.core.Point3D.create(spec['center'][0], spec['center'][1], 0), spec['radius']
                        )
                    elif spec['type'] == 'slot':
                        self._draw_slot(sketch, spec)
                    else:
                        self._draw_polygon(sketch, spec['points'])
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
