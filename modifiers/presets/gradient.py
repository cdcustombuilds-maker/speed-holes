"""Gradient hole preset: circle sizes follow a horizontal/vertical/radial ramp."""

import math

from lib.spec_clipping import rotate_point, rotated_grid_extents
from modifiers.presets.descriptor import InputDef, Preset
from modifiers.presets._shared import sample_circle


def validate(params):
    if params['gradient_min_diameter'] <= 0:
        raise ValueError('Minimum diameter must be greater than zero.')
    if params['gradient_max_diameter'] < params['gradient_min_diameter']:
        raise ValueError('Maximum diameter must be at least the minimum diameter.')
    if (
        params['gradient_spacing'] == 'Fixed centres'
        and params['gradient_max_diameter'] >= params['cell_size']
    ):
        raise ValueError('Maximum diameter must be smaller than cell size.')


def _size_ratio(cx, cy, frame, axis, gradient_bounds, gradient_radius):
    if axis == 'Radial':
        if not gradient_radius:
            return 0.0
        return math.hypot(cx - frame.origin_x, cy - frame.origin_y) / gradient_radius
    local = rotate_point(cx, cy, frame.origin_x, frame.origin_y, -frame.angle)
    horizontal = axis == 'Horizontal'
    axis_value = local[0] if horizontal else local[1]
    low = gradient_bounds[0] if horizontal else gradient_bounds[1]
    high = gradient_bounds[2] if horizontal else gradient_bounds[3]
    return 0.5 if high <= low else (axis_value - low) / (high - low)


def generate_specs(frame, params):
    axis = params.get('gradient_axis', 'Horizontal')
    gradient_bounds = None
    gradient_radius = None
    if axis == 'Radial':
        gradient_radius = max(
            math.hypot(x - frame.origin_x, y - frame.origin_y)
            for x, y in (
                (frame.working[0], frame.working[1]),
                (frame.working[0], frame.working[3]),
                (frame.working[2], frame.working[1]),
                (frame.working[2], frame.working[3]),
            )
        )
    else:
        gradient_bounds = rotated_grid_extents(
            frame.working, -frame.angle, frame.origin_x, frame.origin_y
        )

    reverse = bool(params.get('gradient_reverse', False))
    variable_spacing = params.get('gradient_spacing') == 'Follow hole size'
    pitch = (
        params['gradient_min_diameter'] + params['web_thickness']
        if variable_spacing else params['cell_size']
    )
    if pitch <= 0:
        raise ValueError('The gradient spacing must be greater than zero.')
    if params.get('gradient_layout') == 'Radial rings':
        centers = frame.radial_centers(pitch)
    else:
        centers = frame.grid_centers(pitch, pitch, False)

    candidates = []
    partial_specs = []
    for (cx, cy), _row, _column in centers:
        ratio = _size_ratio(cx, cy, frame, axis, gradient_bounds, gradient_radius)
        ratio = max(0.0, min(1.0, ratio))
        if reverse:
            ratio = 1.0 - ratio
        diameter = params['gradient_min_diameter'] + ratio * (
            params['gradient_max_diameter'] - params['gradient_min_diameter']
        )
        radius = diameter * 0.5
        spec = {'type': 'circle', 'center': (cx, cy), 'radius': radius}
        accepted = frame.accept(spec, sample_circle(cx, cy, radius, 48))
        if not accepted:
            continue
        if not variable_spacing:
            if frame.emit_raw(accepted):
                break
            continue
        if accepted['type'] != 'circle':
            partial_specs.append(accepted)
            if (
                frame.stop_after is not None
                and len(frame.specs) + len(partial_specs) > frame.stop_after
            ):
                break
            continue
        candidates.append((cx, cy, radius))
        if frame.candidate_limit is not None and len(candidates) > frame.candidate_limit:
            raise ValueError(
                'The adaptive gradient is too dense to compute efficiently. '
                'Increase the minimum diameter or web thickness.'
            )

    if not variable_spacing:
        return

    # Place larger openings first. For adaptive spacing this preserves them,
    # then fills the remaining area with smaller openings while maintaining
    # the requested minimum edge-to-edge web gap.
    candidates.sort(key=lambda candidate: candidate[2], reverse=True)
    bucket_size = params['gradient_max_diameter'] + params['web_thickness']
    buckets = {}
    for spec in partial_specs:
        frame.specs.append(spec)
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
        if frame.emit_raw({'type': 'circle', 'center': (cx, cy), 'radius': radius}):
            break


def relevant_inputs(get_value):
    relevant = {'rotation'} | set(PRESET.inputs)
    if get_value('gradient_spacing') == 'Follow hole size':
        relevant.add('web_thickness')
        relevant.discard('cell_size')
    return relevant


def _adaptive(params):
    return params.get('gradient_spacing') == 'Follow hole size'


def preview_view(params):
    pitch = (
        params['gradient_min_diameter'] + params['web_thickness']
        if _adaptive(params) else params['cell_size']
    )
    pitch = max(pitch, 0.1)
    return (5.2 * pitch, 3.4 * pitch)


def borderless_overrun(params):
    overrun = params['cell_size']
    if _adaptive(params):
        overrun = max(
            overrun,
            params['gradient_max_diameter'] + params['web_thickness'],
        )
    return overrun


PRESET = Preset(
    name='Gradient Hole Pattern',
    slug='gradient',
    category='Gradient',
    inputs=(
        'cell_size',
        'gradient_min_diameter',
        'gradient_max_diameter',
        'gradient_axis',
        'gradient_reverse',
        'gradient_layout',
        'gradient_spacing',
    ),
    generate_specs=generate_specs,
    validate=validate,
    input_defs=(
        InputDef('gradient_min_diameter', 'Minimum diameter', 'value', '8 mm', scope='tool', group='tool'),
        InputDef('gradient_max_diameter', 'Maximum diameter', 'value', '28 mm', scope='tool', group='tool'),
        InputDef(
            'gradient_axis', 'Gradient direction', 'dropdown', 'Horizontal',
            options=('Horizontal', 'Vertical', 'Radial'), scope='pattern', group='tool',
        ),
        InputDef('gradient_reverse', 'Reverse size gradient', 'bool', False, scope='pattern', group='tool'),
        InputDef(
            'gradient_layout', 'Hole layout', 'dropdown', 'Square grid',
            options=('Square grid', 'Radial rings'), scope='pattern', group='tool',
        ),
        InputDef(
            'gradient_spacing', 'Spacing rule', 'dropdown', 'Fixed centres',
            options=('Fixed centres', 'Follow hole size'), scope='pattern', group='tool',
        ),
    ),
    relevant_inputs=relevant_inputs,
    allows_web_ge_cell=_adaptive,
    borderless_overrun=borderless_overrun,
    short_name='Gradient Hole',
    preview_view=preview_view,
)
