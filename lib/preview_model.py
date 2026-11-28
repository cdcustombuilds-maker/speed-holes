"""Pure preview-scene builder for the cutting-tool cards.

Scenes are small JSON-serializable dicts rendered as SVG by the browser
cards. They are produced by running each preset's *real* spec generator over
an accept-all frame, so the preview geometry cannot diverge from what will be
cut. No ``adsk`` imports allowed here.
"""

import math

from lib.cutter_geometry import Outline, TOL, minimum_web, spec_contours
from lib.spec_clipping import points_cross_bounds
from modifiers.presets import ALL_INPUT_DEFS, PRESETS
from modifiers.presets._shared import (
    Frame,
    sample_circle,
    sample_rounded_rect,
    sample_slot,
    sample_teardrop,
    validate_shared_params,
)


_CM_PER_UNIT = {'mm': 0.1, 'cm': 1.0, 'in': 2.54}
_MAX_PREVIEW_SHAPES = 150
_BASE_VIEWPORTS = {}


def _expression_to_internal(text, unit):
    """Parse a registry default expression ('40 mm', '30 deg') to cm/radians."""
    parts = str(text).strip().split()
    number = float(parts[0])
    if unit == 'deg':
        return math.radians(number)
    suffix = parts[1] if len(parts) > 1 else unit
    return number * _CM_PER_UNIT.get(suffix, 0.1)


def default_preview_params():
    """Registry defaults converted to internal units, for gallery thumbnails."""
    params = {}
    for definition in ALL_INPUT_DEFS:
        if definition.kind == 'value':
            params[definition.id] = _expression_to_internal(
                definition.default, definition.unit
            )
        else:
            params[definition.id] = definition.default
    return params


def default_expressions():
    return {
        definition.id: definition.default
        for definition in ALL_INPUT_DEFS
        if definition.kind == 'value'
    }


def _rounded(value):
    return round(float(value), 3)


def _shape_from_spec(spec):
    if spec['type'] == 'curves':
        return {'t': 'curves', 'contours': spec['contours']}
    if spec['type'] == 'circle':
        return {
            't': 'circle',
            'cx': _rounded(spec['center'][0]),
            'cy': _rounded(spec['center'][1]),
            'r': _rounded(spec['radius']),
        }
    if spec['type'] == 'slot':
        points = sample_slot(
            spec['center'][0],
            spec['center'][1],
            spec['length'],
            spec['width'],
            spec['angle'],
        )
    elif spec['type'] == 'teardrop':
        points = sample_teardrop(
            spec['center'][0],
            spec['center'][1],
            spec['radius'],
            spec['length'],
            spec['angle'],
        )
    elif spec['type'] == 'rounded_rect':
        points = sample_rounded_rect(
            spec['center'][0],
            spec['center'][1],
            spec['width'],
            spec['height'],
            spec['radius'],
            spec['angle'],
        )
    else:
        points = spec['points']
    return {'t': 'poly', 'pts': [[_rounded(x), _rounded(y)] for x, y in points],
            'holes': [[[_rounded(x), _rounded(y)] for x, y in hole] for hole in spec.get('holes', [])]}


def _viewport(preset, params):
    if preset.preview_view:
        try:
            width, height = preset.preview_view(params)
            if width > 0 and height > 0:
                return width, height
        except Exception:
            pass
    cell = params.get('cell_size', 4.0)
    if not cell or cell <= 0:
        cell = 4.0
    return 3.3 * cell, 2.4 * cell


def _base_viewport(preset):
    """Viewport at the preset's registry defaults.

    The card view is deliberately NOT rescaled to the live values: with a
    fixed reference frame, growing the cell size visibly grows the openings
    (clipping at the edges when oversized) instead of re-normalizing into an
    identical-looking picture.
    """
    cached = _BASE_VIEWPORTS.get(preset.name)
    if cached:
        return cached
    view = _viewport(preset, default_preview_params())
    _BASE_VIEWPORTS[preset.name] = view
    return view


def _default_annotations(preset, params, expr):
    callouts = []
    if 'cell_size' in preset.inputs:
        label = expr('cell_size')
        if label:
            callouts.append({
                't': 'dim',
                'p1': [0.0, 0.0],
                'p2': [_rounded(params['cell_size']), 0.0],
                'label': label,
                'side': -1,
            })
    if preset.preview_dim:
        size = params.get(preset.preview_dim, 0.0)
        label = expr(preset.preview_dim)
        if size > 0 and label:
            half = _rounded(size * 0.5)
            callouts.append({
                't': 'dim',
                'p1': [-half, 0.0],
                'p2': [half, 0.0],
                'label': label,
                'side': 1,
            })
    return {'construction': [], 'callouts': callouts}


def build_scene(preset, values, expressions=None):
    """Build the tool-card scene for a preset from current input values.

    ``values`` holds internal-unit numbers plus dropdown names/bools;
    ``expressions`` maps value-input ids to display strings for callout labels.
    """
    params = default_preview_params()
    params.update(values)
    params['modifier_name'] = preset.name
    # The card previews the tool itself; boundary clipping is a model concern.
    params['allow_partial_cuts'] = False
    expressions = expressions or default_expressions()
    expr = lambda input_id: expressions.get(input_id, '')

    valid, message = True, ''
    try:
        allow_web_ge_cell = bool(
            preset.allows_web_ge_cell and preset.allows_web_ge_cell(params)
        )
        validate_shared_params(params, allow_web_ge_cell, None)
        if preset.validate:
            preset.validate(params)
    except ValueError as error:
        valid, message = False, str(error)

    view_w, view_h = _viewport(preset, params) if preset.slug == 'custom_dxf' else _base_viewport(preset)
    bounds = (-view_w * 0.5, -view_h * 0.5, view_w * 0.5, view_h * 0.5)
    angle = params.get('rotation', 0.0)
    frame = Frame(
        bounds,
        bounds,
        0.0,
        0.0,
        angle,
        angle + params.get('tool_rotation', 0.0),
        # Keep every shape that touches the viewport; drop off-screen ones.
        accept=lambda spec, sample: spec if points_cross_bounds(sample, bounds) else None,
        stop_after=_MAX_PREVIEW_SHAPES,
        candidate_limit=20000,
    )
    gap = None
    try:
        if valid:
            preset.generate_specs(frame, params)
            gap = minimum_web([Outline(spec_contours(spec)) for spec in frame.specs])
            if gap is not None and gap <= TOL:
                raise ValueError('Neighbouring cutters touch or overlap. Adjust spacing, size or rotation.')
    except Exception as error:
        if valid:
            valid, message = False, str(error)

    shapes = [_shape_from_spec(spec) for spec in frame.specs[:_MAX_PREVIEW_SHAPES]]

    annotations = None
    if preset.preview_annotations:
        try:
            annotations = preset.preview_annotations(params, expr)
        except Exception:
            annotations = None
    if annotations is None:
        annotations = _default_annotations(preset, params, expr)

    construction = [{
        't': 'cross',
        'cx': 0.0,
        'cy': 0.0,
        'size': _rounded(min(view_w, view_h) * 0.06),
    }]
    construction.extend(annotations.get('construction', []))

    return {
        'view': {'w': _rounded(view_w), 'h': _rounded(view_h)},
        'material': True,
        'min_web': gap,
        'shapes': shapes,
        'construction': construction,
        'callouts': list(annotations.get('callouts', [])) if valid else [],
        'valid': valid,
        'message': message,
    }


def build_gallery():
    """Default-value thumbnail scenes for every preset, in registry order."""
    params = default_preview_params()
    expressions = default_expressions()
    items = []
    for preset in PRESETS:
        if preset.slug == 'custom_dxf':
            continue  # Imported through its dedicated editor controls.
        values = dict(params)
        values['modifier_name'] = preset.name
        scene = build_scene(preset, values, expressions)
        scene['callouts'] = []
        items.append({'name': preset.name, 'category': preset.category, 'scene': scene})
    return items
