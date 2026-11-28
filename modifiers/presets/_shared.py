"""Shared input definitions, samplers, and the Frame passed to presets."""

import math

from lib.spec_clipping import points_cross_bounds, rotated_grid_extents, rotate_point
from modifiers.presets.descriptor import InputDef


# Engine-level inputs shared by every preset. Creation order here defines the
# dialog order, and ids/defaults are the persisted-settings contract.
SHARED_INPUT_DEFS = (
    InputDef('origin_offset_x', 'Origin X offset', 'value', '0 mm', scope='placement', group='placement'),
    InputDef('origin_offset_y', 'Origin Y offset', 'value', '0 mm', scope='placement', group='placement'),
    InputDef('rotation', 'Pattern angle', 'value', '0 deg', unit='deg', scope='pattern', group='placement'),
    InputDef('cell_size', 'Cell size', 'value', '40 mm', scope='tool', group='tool'),
    InputDef('fillet_radius', 'Corner fillet radius', 'value', '0 mm', group='tool'),
    InputDef('bend_clearance', 'Bend edge clearance', 'value', '5 mm', scope='border', group='border'),
    InputDef('fastener_clearance', 'Fastener clearance', 'value', '5 mm', scope='border', group='border'),
    InputDef('web_thickness', 'Web thickness', 'value', '6 mm', scope='tool', group='tool'),
    InputDef('borderless', 'External border', 'bool', False, scope='border', group='border', invert_persisted=True),
    InputDef('edge_margin', 'External border margin', 'value', '20 mm', scope='border', group='border'),
    InputDef('internal_borders', 'Internal borders', 'bool', True, scope='border', group='border'),
    InputDef('internal_border_margin', 'Internal border margin', 'value', '5 mm', scope='border', group='border'),
    InputDef('allow_partial_cuts', 'Allow partial cuts', 'bool', False, scope='border', group='border'),
    InputDef(
        'fill_small_holes', 'Minimum retained opening area (%)', 'int_spinner', 20,
        min_value=0, max_value=100, step=1, scope='border', group='border',
        input_style='slider',
    ),
    InputDef('tool_rotation', 'Tool rotation', 'value', '0 deg', unit='deg', scope='tool', group='tool'),
    InputDef(
        'cut_depth', 'Cut depth', 'dropdown', 'Selected wall',
        options=('Selected wall', 'To selected face', 'Through All'),
        scope='output', group='output',
    ),
)


def validate_shared_params(params, allow_web_ge_cell=False, context=None):
    """Engine-level validation shared by every preset (pure; context optional)."""
    cell = params['cell_size']
    web = params['web_thickness']
    margin = params['edge_margin']
    from modifiers.presets import preset_for
    preset = preset_for(params.get('modifier_name'))
    relevant = preset.relevant_input_ids(params.get)
    if 'fillet_radius' in relevant and params.get('fillet_radius', 0) < 0:
        raise ValueError('Corner fillet radius cannot be negative.')
    for selection, clearance in (('bend_edges', 'bend_clearance'), ('fasteners', 'fastener_clearance')):
        if context and context.get(selection) and params[clearance] <= 0:
            raise ValueError('Selected keep-outs require a positive clearance.')
    if 'cell_size' in relevant and cell <= 0:
        raise ValueError('Cell size must be greater than zero.')
    if 'web_thickness' in relevant and web <= 0:
        raise ValueError('Web thickness must be greater than zero.')
    if {'web_thickness', 'cell_size'} <= relevant and web >= cell and not allow_web_ge_cell:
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


def sample_circle(cx, cy, radius, count=12):
    return [
        (
            cx + radius * math.cos(index * 2 * math.pi / count),
            cy + radius * math.sin(index * 2 * math.pi / count),
        )
        for index in range(count)
    ]


def sample_slot(cx, cy, length, width, angle):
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


def sample_teardrop(cx, cy, radius, length, angle, arc_points=24):
    """Outline of a teardrop: circle of ``radius`` with tangent lines meeting
    at an apex so the total extent along ``angle`` equals ``length``."""
    apex_distance = length - radius
    if apex_distance <= radius:
        return sample_circle(cx, cy, radius, arc_points)
    phi = math.acos(radius / apex_distance)
    sweep = 2.0 * math.pi - 2.0 * phi
    points = []
    start = angle + phi
    for index in range(arc_points + 1):
        theta = start + sweep * index / arc_points
        points.append((cx + radius * math.cos(theta), cy + radius * math.sin(theta)))
    apex = (cx + apex_distance * math.cos(angle), cy + apex_distance * math.sin(angle))
    tangent_minus = points[-1]
    tangent_plus = points[0]
    for fraction in (0.25, 0.5, 0.75):
        points.append((
            tangent_minus[0] + (apex[0] - tangent_minus[0]) * fraction,
            tangent_minus[1] + (apex[1] - tangent_minus[1]) * fraction,
        ))
    points.append(apex)
    for fraction in (0.25, 0.5, 0.75):
        points.append((
            apex[0] + (tangent_plus[0] - apex[0]) * fraction,
            apex[1] + (tangent_plus[1] - apex[1]) * fraction,
        ))
    return points


def sample_rounded_rect(cx, cy, width, height, radius, angle, corner_points=6):
    """Outline of a rectangle with filleted corners, rotated about its centre."""
    half_w, half_h = width * 0.5, height * 0.5
    r = max(0.0, min(radius, half_w, half_h))
    local = []
    if r <= 1.0e-9:
        local = [(half_w, half_h), (-half_w, half_h), (-half_w, -half_h), (half_w, -half_h)]
    else:
        corners = (
            ((half_w - r, half_h - r), 0.0),
            ((-half_w + r, half_h - r), math.pi * 0.5),
            ((-half_w + r, -half_h + r), math.pi),
            ((half_w - r, -half_h + r), math.pi * 1.5),
        )
        for (offset_x, offset_y), start in corners:
            for index in range(corner_points + 1):
                theta = start + (math.pi * 0.5) * index / corner_points
                local.append((offset_x + r * math.cos(theta), offset_y + r * math.sin(theta)))
    return [rotate_point(cx + x, cy + y, cx, cy, angle) for x, y in local]


def cross_points(cx, cy, size, arm_width, angle):
    """Vertices of a plus/cross opening, counter-clockwise."""
    s, w = size * 0.5, arm_width * 0.5
    local = [
        (w, w), (w, s), (-w, s), (-w, w), (-s, w), (-s, -w),
        (-w, -w), (-w, -s), (w, -s), (w, -w), (s, -w), (s, w),
    ]
    return [rotate_point(cx + x, cy + y, cx, cy, angle) for x, y in local]


def grid_centers(bounds, origin_x, origin_y, angle, pitch_x, pitch_y, stagger):
    """Yield rotated grid centres covering bounds, as ((x, y), row, column)."""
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
            yield rotate_point(x, y, origin_x, origin_y, angle), row, column


def radial_centers(bounds, origin_x, origin_y, angle, pitch):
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


class Frame:
    """Everything a preset generator may consume.

    The engine binds pattern bounds, origin, angles, and an acceptance
    callable; presets emit specs through ``emit``/``accept`` and never touch
    Fusion objects. ``specs`` collects the accepted openings.
    """

    def __init__(
        self,
        bounds,
        working,
        origin_x,
        origin_y,
        angle,
        tool_angle,
        accept,
        stop_after=None,
        candidate_limit=None,
    ):
        self.bounds = bounds
        self.working = working
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.angle = angle
        self.tool_angle = tool_angle
        self.stop_after = stop_after
        self.candidate_limit = candidate_limit
        self._accept = accept
        self.specs = []
        self._candidate_count = 0
        self.checkpoint = None

    def _bounded_centers(self, centers):
        for center in centers:
            self._candidate_count += 1
            if self.candidate_limit is not None and self._candidate_count > self.candidate_limit:
                raise ValueError('Too many candidate openings. Increase the cell size or reduce the pattern area.')
            if self.checkpoint and self._candidate_count % 256 == 0:
                self.checkpoint('Checking candidate openings...', 15)
            yield center

    def grid_centers(self, pitch_x, pitch_y, stagger=False):
        return self._bounded_centers(grid_centers(
            self.bounds, self.origin_x, self.origin_y, self.angle, pitch_x, pitch_y, stagger
        ))

    def radial_centers(self, pitch):
        return self._bounded_centers(radial_centers(self.bounds, self.origin_x, self.origin_y, self.angle, pitch))

    def accept(self, spec, sample):
        """Run acceptance/clipping only; returns the accepted spec or None."""
        return self._accept(spec, sample)

    def emit_raw(self, spec):
        """Append without acceptance checks; True when the cap is exceeded."""
        self.specs.append(spec)
        return self.stop_after is not None and len(self.specs) > self.stop_after

    def emit(self, spec, sample):
        """Accept and append; True when generation should stop."""
        accepted = self._accept(spec, sample)
        if accepted:
            return self.emit_raw(accepted)
        return False

    def emit_boundary_split(self, spec, sample):
        """Append uncut specs destined for sketch boundary splitting."""
        if points_cross_bounds(sample, self.bounds) and points_cross_bounds(sample, self.working):
            return self.emit_raw(spec)
        return False
