"""DXF cutters: proportional scaling, independent gaps and staggered rows."""
import math
from lib.custom_tools import decode_geometry
from lib.dxf_tools import regions
from lib.analytic_curves import contours_bounds, transform_curve, contour_area
from modifiers.presets.descriptor import InputDef, Preset


def dimensions(params, data=None):
    if data is None:
        data = decode_geometry(params.get('custom_geometry', ''))
    loops = data['loops']
    width = max(p[0] for loop in loops for p in loop)-min(p[0] for loop in loops for p in loop)
    height = max(p[1] for loop in loops for p in loop)-min(p[1] for loop in loops for p in loop)
    if data.get('contours'):
        bounds = contours_bounds(data['contours'])
        width, height = bounds[2]-bounds[0], bounds[3]-bounds[1]
    if min(width, height) <= 1e-9:
        raise ValueError('Custom tool has zero width or height.')
    return loops, width, height


def validate(params, data=None):
    dimensions(params, data)
    if params['custom_width'] <= 0:
        raise ValueError('Tool width must be greater than zero.')
    if min(params['custom_gap_x'], params['custom_gap_y']) <= 0:
        raise ValueError('Horizontal and vertical gaps must be greater than zero.')


def overrun(params):
    _, width, height = dimensions(params)
    return params['custom_width']*math.hypot(width, height)/width


def preview_view(params):
    _, width, height = dimensions(params)
    height *= params['custom_width']/width
    width = params['custom_width']
    angle = params.get('tool_rotation', 0) + params.get('rotation', 0)
    c, s = abs(math.cos(angle)), abs(math.sin(angle))
    return (3*(width*c+height*s+params['custom_gap_x']),
            3*(width*s+height*c+params['custom_gap_y']))


def generate_specs(frame, params):
    data = decode_geometry(params.get('custom_geometry', ''))
    validate(params, data)
    loops, width, height = dimensions(params, data)
    scale = params['custom_width']/width
    angle = params.get('tool_rotation', 0)
    pitch_x = scale*(abs(math.cos(angle))*width+abs(math.sin(angle))*height)+params['custom_gap_x']
    pitch_y = scale*(abs(math.sin(angle))*width+abs(math.cos(angle))*height)+params['custom_gap_y']
    c, s = math.cos(frame.tool_angle)*scale, math.sin(frame.tool_angle)*scale
    contours = data.get('contours')
    native = {id(loop): contours[i] for i, loop in enumerate(loops)} if contours else {}
    outlines = []
    for outer, holes in regions(loops):
        source = [native[id(outer)]] + [native[id(hole)] for hole in holes] if native else []
        area = scale**2*(contour_area(source[0])-sum(contour_area(hole) for hole in source[1:])) if source else None
        outlines.append((outer, holes, source, area))
    for (cx, cy), _row, _column in frame.grid_centers(pitch_x, pitch_y, params['custom_stagger']):
        transform = lambda loop: [(cx+x*c-y*s, cy+x*s+y*c) for x, y in loop]
        for outer, holes, source_contours, area in outlines:
            points = transform(outer)
            spec = {'type': 'polygon', 'points': points, 'holes': [transform(hole) for hole in holes]}
            if native:
                spec['type'] = 'curves'
                spec['contours'] = [[transform_curve(curve, scale, frame.tool_angle, (cx, cy))
                                     for curve in contour] for contour in source_contours]
                spec['area'] = area
            if frame.emit(spec, points):
                return


PRESET = Preset(
    name='Custom DXF', slug='custom_dxf', category='Custom',
    inputs=('custom_name', 'custom_width', 'custom_gap_x', 'custom_gap_y', 'custom_stagger', 'tool_rotation'),
    input_defs=(
        InputDef('custom_name', 'Tool name', 'string', 'Imported tool', group='tool'),
        InputDef('custom_geometry', '', 'string', '', group='tool'),
        InputDef('custom_width', 'Tool width', 'value', '20 mm', group='tool'),
        InputDef('custom_gap_x', 'Horizontal gap', 'value', '5 mm', group='tool'),
        InputDef('custom_gap_y', 'Vertical gap', 'value', '5 mm', group='tool'),
        InputDef('custom_stagger', 'Stagger alternate rows', 'bool', False, group='tool'),
    ),
    generate_specs=generate_specs, validate=validate,
    allows_web_ge_cell=lambda params: True,
    borderless_overrun=overrun,
    preview_view=preview_view,
    preview_dim='custom_width', keep_full_partial=True,
)
