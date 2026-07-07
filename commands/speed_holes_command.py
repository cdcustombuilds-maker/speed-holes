"""Toolbar, creation, and custom-feature editing commands for Speed Holes."""

import json
import os
import traceback
from pathlib import Path

import adsk.core
import adsk.fusion

from lib.fusion_helpers import active_design, show_error
from lib import tool_preview
from modifiers.pattern_library import PatternLibraryModifier


COMMAND_ID = 'SpeedHoles_HoneycombCommand'
EDIT_COMMAND_ID = 'SpeedHoles_EditHoneycombCommand'
CUSTOM_FEATURE_ID = 'SpeedHoles.HoneycombFeature'
COMMAND_NAME = 'Speed Holes'
COMMAND_DESCRIPTION = 'Create a honeycomb cut pattern on a planar body face.'
WORKSPACE_ID = 'FusionSolidEnvironment'
PANEL_ID = 'SolidScriptsAddinsPanel'
ATTRIBUTE_GROUP = 'SpeedHoles'
ATTRIBUTE_NAME = 'feature_data'

_persistent_handlers = []
_command_handlers = []
_modifier = PatternLibraryModifier()
_custom_feature_definition = None
_active_edit_feature = None
_preview_result_valid = False
_pattern_preview_requested = False
_origin_only_change = False
_preserved_selection_entities = {}
_tool_card_cache = {}
_selection_graphics_group = None
_origin_graphics_group = None
_PREVIEW_STATUS_READY = 'Ready.'
_PREVIEW_STATUS_QUICK = (
    'Complete openings shown. Boundary cuts update with Update Pattern Preview or OK.'
)

_SELECTION_COLORS = {
    'body': {'label': 'Body', 'rgb': (35, 116, 255), 'opacity': 0.18},
    'face': {'label': 'Pattern face', 'rgb': (35, 190, 95), 'opacity': 0.45},
    'cut_extent_face': {'label': 'Cut extent face', 'rgb': (230, 65, 65), 'opacity': 0.45},
    'origin': {'label': 'Pattern origin', 'rgb': (255, 170, 35), 'opacity': 1.0},
}

_SELECTION_INPUT_IDS = (
    'body',
    'face',
    'additional_bodies',
    'pattern_origin',
    'alignment_edge',
    'cut_extent_face',
)

_PATTERN_INPUT_IDS = (
    'rotation',
    'radial_inner_radius',
    'radial_outer_radius',
    'radial_spoke_count',
    'gradient_axis',
    'gradient_reverse',
    'gradient_layout',
    'gradient_spacing',
)

_TOOL_SHAPE_INPUT_IDS = (
    'cell_size',
    'web_thickness',
    'tool_rotation',
    'hole_diameter',
    'slot_length',
    'slot_width',
    'diamond_width',
    'diamond_height',
    'radial_spoke_width',
    'gradient_min_diameter',
    'gradient_max_diameter',
)


def _resource_dir(folder='speed_holes'):
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), '..', 'resources', folder)
    )


def _tool_editor_html():
    path = Path(__file__).resolve().parent.parent / 'resources' / 'tool_editor' / 'index.html'
    # BrowserCommandInput expects a URL. Passing a raw Windows path makes Fusion
    # percent-encode backslashes as %5C and Chromium rejects it as ERR_INVALID_URL.
    return path.as_uri()


def _selected_tool_html():
    path = Path(__file__).resolve().parent.parent / 'resources' / 'tool_selected' / 'index.html'
    return path.as_uri()


def _input(inputs, input_id):
    return inputs.itemById(input_id)


def _pump_ui():
    try:
        adsk.doEvents()
    except Exception:
        pass


def _set_preview_status(inputs, message):
    status = _input(inputs, 'preview_status')
    if not status:
        return
    try:
        status.text = message
        status.isVisible = not _tool_editor_focused(inputs)
        _pump_ui()
    except Exception:
        pass


def _partial_boundary_preview_needed(params):
    return (
        bool(params.get('allow_partial_cuts'))
        and not bool(params.get('borderless'))
    )


def _preview_params(params, include_partial_boundaries):
    if include_partial_boundaries or not _partial_boundary_preview_needed(params):
        return params
    staged = dict(params)
    staged['allow_partial_cuts'] = False
    return staged


def _selected_entity(inputs, input_id):
    selection_input = _input(inputs, input_id)
    if selection_input and selection_input.selectionCount == 1:
        return selection_input.selection(0).entity
    return None


def _color_effect(color_def):
    color = adsk.core.Color.create(
        color_def['rgb'][0],
        color_def['rgb'][1],
        color_def['rgb'][2],
        255,
    )
    return adsk.fusion.CustomGraphicsSolidColorEffect.create(color)


def _set_graphics_style(graphic, input_id, name):
    color_def = _SELECTION_COLORS[input_id]
    graphic.color = _color_effect(color_def)
    graphic.setOpacity(color_def['opacity'], True)
    graphic.depthPriority = 20
    graphic.isSelectable = False
    graphic.name = name
    return graphic


def _clear_selection_graphics():
    global _selection_graphics_group
    if _selection_graphics_group:
        try:
            _selection_graphics_group.deleteMe()
        except Exception:
            pass
    _selection_graphics_group = None


def _clear_origin_graphics():
    global _origin_graphics_group
    if _origin_graphics_group:
        try:
            _origin_graphics_group.deleteMe()
        except Exception:
            pass
    _origin_graphics_group = None


def _selection_graphics_root(inputs):
    try:
        body = _selected_entity(inputs, 'body')
        if body:
            body = adsk.fusion.BRepBody.cast(body)
            if body:
                return body.parentComponent or active_design().rootComponent
    except Exception:
        pass
    try:
        return active_design().rootComponent
    except Exception:
        return None


def _add_body_selection_graphic(group, body, input_id, name):
    if not body:
        return
    graphic = group.addBRepBody(body)
    if graphic:
        _set_graphics_style(graphic, input_id, name)


def _add_face_selection_graphic(group, face, input_id, name):
    if not face:
        return
    try:
        meshes = face.meshManager.displayMeshes
        mesh = meshes.bestMesh
        if callable(mesh):
            mesh = mesh()
        triangle_count = mesh.triangleCount if mesh else 0
        if callable(triangle_count):
            triangle_count = triangle_count()
        if mesh and triangle_count > 0:
            node_coordinates = mesh.nodeCoordinatesAsDouble
            node_indices = mesh.nodeIndices
            normal_vectors = mesh.normalVectorsAsDouble
            if callable(node_coordinates):
                node_coordinates = node_coordinates()
            if callable(node_indices):
                node_indices = node_indices()
            if callable(normal_vectors):
                normal_vectors = normal_vectors()
            coordinates = adsk.fusion.CustomGraphicsCoordinates.create(
                node_coordinates
            )
            graphic = group.addMesh(
                coordinates,
                node_indices,
                normal_vectors,
                node_indices,
            )
            if graphic:
                _set_graphics_style(graphic, input_id, name)
                return
    except Exception:
        adsk.core.Application.get().log(
            'Speed Holes could not draw a face selection overlay:\n{}'.format(
                traceback.format_exc()
            )
        )

    # Fallback keeps the command usable if face display meshes are unavailable.
    try:
        _add_body_selection_graphic(group, face.body, input_id, name)
    except Exception:
        pass


def _entity_model_point(entity):
    vertex = adsk.fusion.BRepVertex.cast(entity)
    if vertex:
        return vertex.geometry
    sketch_point = adsk.fusion.SketchPoint.cast(entity)
    if sketch_point:
        return sketch_point.worldGeometry
    construction_point = adsk.fusion.ConstructionPoint.cast(entity)
    if construction_point:
        return construction_point.geometry
    return None


def _face_center(face):
    box = face.boundingBox
    return adsk.core.Point3D.create(
        (box.minPoint.x + box.maxPoint.x) * 0.5,
        (box.minPoint.y + box.maxPoint.y) * 0.5,
        (box.minPoint.z + box.maxPoint.z) * 0.5,
    )


def _face_axes(face):
    plane = adsk.core.Plane.cast(face.geometry)
    if not plane:
        return None, None, None
    normal = plane.normal.copy()
    normal.normalize()
    reference = adsk.core.Vector3D.create(1.0, 0.0, 0.0)
    if abs(normal.dotProduct(reference)) > 0.95:
        reference = adsk.core.Vector3D.create(0.0, 1.0, 0.0)
    x_direction = reference.crossProduct(normal)
    x_direction.normalize()
    y_direction = normal.crossProduct(x_direction)
    y_direction.normalize()
    return x_direction, y_direction, normal


def _origin_marker_data(inputs):
    face = adsk.fusion.BRepFace.cast(_selected_entity(inputs, 'face'))
    if not face:
        return None
    origin_entity = _selected_entity(inputs, 'pattern_origin')
    origin = _entity_model_point(origin_entity) if origin_entity else None
    try:
        x_direction, y_direction, normal = _face_axes(face)
        if not x_direction or not y_direction or not normal:
            return None
        if not origin:
            origin = _face_center(face)
        offset_x = _input(inputs, 'origin_offset_x')
        offset_y = _input(inputs, 'origin_offset_y')
        if offset_x and abs(offset_x.value) > 1.0e-9:
            origin = _translated_point(origin, x_direction, offset_x.value)
        if offset_y and abs(offset_y.value) > 1.0e-9:
            origin = _translated_point(origin, y_direction, offset_y.value)
        box = face.boundingBox
        diagonal = box.minPoint.distanceTo(box.maxPoint)
        cell = _input(inputs, 'cell_size')
        size = max((cell.value if cell else 0.0) * 0.7, diagonal * 0.06, 0.8)
        return origin, x_direction, y_direction, normal, size
    except Exception:
        adsk.core.Application.get().log(
            'Speed Holes could not calculate the origin overlay:\n{}'.format(
                traceback.format_exc()
            )
        )
        return None


def _translated_point(origin, direction, distance):
    point = origin.copy()
    vector = direction.copy()
    vector.normalize()
    vector.scaleBy(distance)
    point.translateBy(vector)
    return point


def _add_origin_curve(group, curve):
    graphic = group.addCurve(curve)
    if not graphic:
        return None
    color_def = _SELECTION_COLORS['origin']
    graphic.color = _color_effect(color_def)
    graphic.setOpacity(color_def['opacity'], True)
    graphic.depthPriority = 30
    graphic.isSelectable = False
    graphic.name = 'Speed Holes pattern origin'
    try:
        graphic.weight = 3.0
    except Exception:
        pass
    return graphic


def _add_origin_marker_graphics(group, inputs, marker=None):
    marker = marker or _origin_marker_data(inputs)
    if not marker:
        return False
    origin, x_direction, y_direction, normal, size = marker
    radius = size * 0.5
    _add_origin_curve(
        group,
        adsk.core.Circle3D.createByCenter(origin, normal, radius),
    )
    _add_origin_curve(
        group,
        adsk.core.Line3D.create(
            _translated_point(origin, x_direction, -radius * 1.35),
            _translated_point(origin, x_direction, radius * 1.35),
        ),
    )
    _add_origin_curve(
        group,
        adsk.core.Line3D.create(
            _translated_point(origin, y_direction, -radius * 1.35),
            _translated_point(origin, y_direction, radius * 1.35),
        ),
    )
    return True


def _update_origin_graphics(inputs):
    global _origin_graphics_group
    _capture_selection_inputs(inputs)
    _restore_selection_inputs(inputs)
    if not adsk.fusion.BRepFace.cast(_selected_entity(inputs, 'face')):
        _clear_origin_graphics()
        return
    marker = _origin_marker_data(inputs)
    if not marker:
        return
    component = _selection_graphics_root(inputs)
    if not component:
        return
    try:
        new_group = component.customGraphicsGroups.add()
        if not _add_origin_marker_graphics(new_group, inputs, marker):
            new_group.deleteMe()
            return
        old_group = _origin_graphics_group
        _origin_graphics_group = new_group
        if old_group:
            try:
                old_group.deleteMe()
            except Exception:
                pass
        _restore_selection_inputs(inputs)
        adsk.core.Application.get().activeViewport.refresh()
    except Exception:
        _restore_selection_inputs(inputs)
        adsk.core.Application.get().log(
            'Speed Holes origin overlay failed:\n{}'.format(traceback.format_exc())
        )


def _update_selection_graphics(inputs):
    global _selection_graphics_group
    _capture_selection_inputs(inputs)
    _clear_selection_graphics()
    _restore_selection_inputs(inputs)
    component = _selection_graphics_root(inputs)
    if not component:
        return
    try:
        _selection_graphics_group = component.customGraphicsGroups.add()
        body = adsk.fusion.BRepBody.cast(_selected_entity(inputs, 'body'))
        _add_body_selection_graphic(
            _selection_graphics_group,
            body,
            'body',
            'Speed Holes body selection',
        )
        additional_input = _input(inputs, 'additional_bodies')
        if additional_input:
            for index in range(additional_input.selectionCount):
                additional = adsk.fusion.BRepBody.cast(
                    additional_input.selection(index).entity
                )
                _add_body_selection_graphic(
                    _selection_graphics_group,
                    additional,
                    'body',
                    'Speed Holes additional body selection',
                )
        face = adsk.fusion.BRepFace.cast(_selected_entity(inputs, 'face'))
        _add_face_selection_graphic(
            _selection_graphics_group,
            face,
            'face',
            'Speed Holes pattern face selection',
        )
        cut_depth = _input(inputs, 'cut_depth')
        if cut_depth and cut_depth.selectedItem.name == 'To selected face':
            cut_face = adsk.fusion.BRepFace.cast(
                _selected_entity(inputs, 'cut_extent_face')
            )
            _add_face_selection_graphic(
                _selection_graphics_group,
                cut_face,
                'cut_extent_face',
                'Speed Holes cut extent face selection',
            )
        _restore_selection_inputs(inputs)
        _update_origin_graphics(inputs)
        adsk.core.Application.get().activeViewport.refresh()
    except Exception:
        _clear_selection_graphics()
        _restore_selection_inputs(inputs)
        adsk.core.Application.get().log(
            'Speed Holes selection overlay failed:\n{}'.format(traceback.format_exc())
        )


def _valid_entity(entity):
    if not entity:
        return False
    return not hasattr(entity, 'isValid') or entity.isValid


def _capture_selection_inputs(inputs, clear_empty=False):
    for input_id in _SELECTION_INPUT_IDS:
        selection_input = _input(inputs, input_id)
        if not selection_input:
            continue
        entities = []
        for index in range(selection_input.selectionCount):
            entity = selection_input.selection(index).entity
            if _valid_entity(entity):
                entities.append(entity)
        if entities:
            _preserved_selection_entities[input_id] = entities
        elif clear_empty:
            _preserved_selection_entities.pop(input_id, None)


def _restore_selection_inputs(inputs):
    for input_id in _SELECTION_INPUT_IDS:
        selection_input = _input(inputs, input_id)
        entities = _preserved_selection_entities.get(input_id, [])
        if not selection_input or selection_input.selectionCount or not entities:
            continue
        for entity in entities:
            if _valid_entity(entity):
                selection_input.addSelection(entity)


def _read_context(inputs):
    _restore_selection_inputs(inputs)
    design = active_design()
    body_input = _input(inputs, 'body')
    face_input = _input(inputs, 'face')
    if body_input.selectionCount != 1:
        raise ValueError('Select one solid body.')
    if face_input.selectionCount != 1:
        raise ValueError('Select one planar face.')

    body = adsk.fusion.BRepBody.cast(body_input.selection(0).entity)
    face = adsk.fusion.BRepFace.cast(face_input.selection(0).entity)
    if not body or not face:
        raise ValueError('The body or face selection is no longer valid.')
    # Do not compare body entity tokens here. Fusion can issue a new token after
    # an execute-preview changes topology, even while the selection remains valid.
    # The cut's participantBodies list is the authoritative body scope.
    if not adsk.core.Plane.cast(face.geometry):
        raise ValueError('The selected face must be planar.')

    target_bodies = [body]
    additional_input = _input(inputs, 'additional_bodies')
    seen_tokens = {body.entityToken}
    for index in range(additional_input.selectionCount):
        additional = adsk.fusion.BRepBody.cast(
            additional_input.selection(index).entity
        )
        if additional and additional.entityToken not in seen_tokens:
            seen_tokens.add(additional.entityToken)
            target_bodies.append(additional)

    alignment_edge = _selected_entity(inputs, 'alignment_edge')
    if alignment_edge and not adsk.core.Line3D.cast(alignment_edge.geometry):
        raise ValueError('The alignment reference must be a straight edge.')
    cut_extent_face = _selected_entity(inputs, 'cut_extent_face')
    if cut_extent_face:
        cut_extent_face = adsk.fusion.BRepFace.cast(cut_extent_face)
        if not cut_extent_face:
            raise ValueError('The cut extent selection must be a face.')

    return {
        'app': adsk.core.Application.get(),
        'ui': adsk.core.Application.get().userInterface,
        'design': design,
        'root_component': design.rootComponent,
        'units_manager': design.unitsManager,
        'body': body,
        'target_bodies': target_bodies,
        'face': face,
        'origin_entity': _selected_entity(inputs, 'pattern_origin'),
        'alignment_edge': alignment_edge,
        'cut_extent_face': cut_extent_face,
        'command_inputs': inputs,
    }


def _validate(inputs):
    try:
        context = _read_context(inputs)
        params = _modifier.read_inputs(inputs)
        _modifier.validate(context, params)
        return True, ''
    except Exception as error:
        return False, str(error)


def _settings_from_inputs(inputs):
    settings = {
        'modifier_name': _input(inputs, 'modifier').selectedItem.name,
        'cell_size': _input(inputs, 'cell_size').expression,
        'web_thickness': _input(inputs, 'web_thickness').expression,
        'origin_offset_x': _input(inputs, 'origin_offset_x').expression,
        'origin_offset_y': _input(inputs, 'origin_offset_y').expression,
        'edge_margin': _input(inputs, 'edge_margin').expression,
        'internal_borders': bool(_input(inputs, 'internal_borders').value),
        'internal_border_margin': _input(inputs, 'internal_border_margin').expression,
        'rotation': _input(inputs, 'rotation').expression,
        'tool_rotation': _input(inputs, 'tool_rotation').expression,
        'borderless': not bool(_input(inputs, 'borderless').value),
        'allow_partial_cuts': bool(_input(inputs, 'allow_partial_cuts').value),
        'cut_depth': _input(inputs, 'cut_depth').selectedItem.name,
    }
    for input_id in (
        'hole_diameter', 'slot_length', 'slot_width', 'diamond_width',
        'diamond_height', 'radial_inner_radius', 'radial_outer_radius',
        'radial_spoke_width', 'gradient_min_diameter', 'gradient_max_diameter',
    ):
        settings[input_id] = _input(inputs, input_id).expression
    settings['radial_spoke_count'] = _input(inputs, 'radial_spoke_count').value
    settings['fill_small_holes'] = _input(inputs, 'fill_small_holes').value
    settings['gradient_axis'] = _input(inputs, 'gradient_axis').selectedItem.name
    settings['gradient_reverse'] = bool(_input(inputs, 'gradient_reverse').value)
    settings['gradient_layout'] = _input(inputs, 'gradient_layout').selectedItem.name
    settings['gradient_spacing'] = _input(inputs, 'gradient_spacing').selectedItem.name
    return settings


def _default_settings():
    return {
        'modifier_name': _modifier.name,
        'cell_size': '40 mm',
        'web_thickness': '6 mm',
        'origin_offset_x': '0 mm',
        'origin_offset_y': '0 mm',
        'edge_margin': '20 mm',
        'internal_borders': True,
        'internal_border_margin': '5 mm',
        'rotation': '0 deg',
        'tool_rotation': '0 deg',
        'borderless': False,
        'allow_partial_cuts': False,
        'fill_small_holes': 20,
        'cut_depth': 'Selected wall',
        'hole_diameter': '20 mm',
        'slot_length': '30 mm',
        'slot_width': '10 mm',
        'diamond_width': '28 mm',
        'diamond_height': '20 mm',
        'radial_inner_radius': '25 mm',
        'radial_outer_radius': '100 mm',
        'radial_spoke_width': '12 mm',
        'radial_spoke_count': 12,
        'gradient_min_diameter': '8 mm',
        'gradient_max_diameter': '28 mm',
        'gradient_axis': 'Horizontal',
        'gradient_reverse': False,
        'gradient_layout': 'Square grid',
        'gradient_spacing': 'Fixed centres',
    }


def _load_settings(custom_feature):
    values = custom_feature.customNamedValues
    if values.isExistingValue('settings'):
        try:
            loaded = json.loads(values.value('settings'))
            defaults = _default_settings()
            defaults.update(loaded)
            return defaults
        except Exception:
            adsk.core.Application.get().log(
                'Speed Holes could not read saved settings; using defaults.'
            )
    return _default_settings()


def _save_settings(custom_feature, inputs):
    custom_feature.customNamedValues.addOrSetValue(
        'settings', json.dumps(_settings_from_inputs(inputs), separators=(',', ':'))
    )
    custom_feature.customNamedValues.addOrSetValue('format_version', '2')


def _entity_token(entity):
    return entity.entityToken if entity else ''


def _resolve_token(design, token):
    if not token:
        return None
    entities = design.findEntityByToken(token)
    return entities[0] if entities else None


def _vector_tuple(vector):
    return (vector.x, vector.y, vector.z)


def _bounding_box_center(bounding_box):
    minimum = bounding_box.minPoint
    maximum = bounding_box.maxPoint
    return (
        (minimum.x + maximum.x) * 0.5,
        (minimum.y + maximum.y) * 0.5,
        (minimum.z + maximum.z) * 0.5,
    )


def _face_plane_signature(face):
    if not face or not face.isValid:
        return None
    plane = adsk.core.Plane.cast(face.geometry)
    if not plane:
        return None
    return {
        'normal': _vector_tuple(plane.normal),
        'point': _bounding_box_center(face.boundingBox),
    }


def _dot(left, right):
    return left[0] * right[0] + left[1] * right[1] + left[2] * right[2]


def _distance_to_plane(point, plane_point, normal):
    return abs(
        (point[0] - plane_point[0]) * normal[0]
        + (point[1] - plane_point[1]) * normal[1]
        + (point[2] - plane_point[2]) * normal[2]
    )


def _face_size_score(face):
    box = face.boundingBox
    dx = abs(box.maxPoint.x - box.minPoint.x)
    dy = abs(box.maxPoint.y - box.minPoint.y)
    dz = abs(box.maxPoint.z - box.minPoint.z)
    return dx * dy + dy * dz + dx * dz


def _matching_planar_face(body, signature, tolerance=1.0e-5):
    if not body or not body.isValid or not signature:
        return None
    best_face = None
    best_score = -1.0
    source_normal = signature['normal']
    source_point = signature['point']
    for index in range(body.faces.count):
        face = body.faces.item(index)
        plane = adsk.core.Plane.cast(face.geometry)
        if not plane:
            continue
        normal = _vector_tuple(plane.normal)
        if abs(abs(_dot(source_normal, normal)) - 1.0) > tolerance:
            continue
        candidate_point = _bounding_box_center(face.boundingBox)
        if _distance_to_plane(candidate_point, source_point, source_normal) > tolerance:
            continue
        score = _face_size_score(face)
        if score > best_score:
            best_face = face
            best_score = score
    return best_face


def _refresh_context_face(context, signature):
    body = context.get('body')
    replacement = _matching_planar_face(body, signature)
    if not replacement:
        face = context.get('face')
        if face and face.isValid:
            return
        raise RuntimeError(
            'Fusion could not find the original planar face after removing the old pattern.'
        )
    context['face'] = replacement
    context['body'] = replacement.body
    target_bodies = context.get('target_bodies', [])
    if target_bodies:
        target_bodies[0] = replacement.body
    else:
        context['target_bodies'] = [replacement.body]


def _native_metadata(context, inputs, result):
    return {
        'format_version': 3,
        'settings': _settings_from_inputs(inputs),
        'sketch_token': _entity_token(result['sketch']),
        'feature_token': _entity_token(result['feature']),
        'origin_token': _entity_token(context.get('origin_entity')),
        'alignment_token': _entity_token(context.get('alignment_edge')),
        'cut_extent_face_token': _entity_token(context.get('cut_extent_face')),
        'additional_body_tokens': [
            _entity_token(body) for body in context.get('target_bodies', [])[1:]
        ],
    }


def _finalize_native_feature(context, inputs, result):
    metadata = _native_metadata(context, inputs, result)
    serialized = json.dumps(metadata, separators=(',', ':'))
    result['sketch'].attributes.add(ATTRIBUTE_GROUP, ATTRIBUTE_NAME, serialized)
    result['feature'].attributes.add(ATTRIBUTE_GROUP, ATTRIBUTE_NAME, serialized)

    start_index = result['sketch'].timelineObject.index
    end_index = result['feature'].timelineObject.index
    group = context['design'].timeline.timelineGroups.add(start_index, end_index)
    if group:
        group.name = 'Speed Holes - {}'.format(
            _input(inputs, 'modifier').selectedItem.name.replace(' Pattern', '')
        )
        group.isCollapsed = True
    result['timeline_group'] = group
    return result


def _read_native_metadata(entity):
    if not entity or not hasattr(entity, 'attributes'):
        return None
    attribute = entity.attributes.itemByName(ATTRIBUTE_GROUP, ATTRIBUTE_NAME)
    if not attribute:
        return None
    try:
        return json.loads(attribute.value)
    except Exception:
        return None


def _relevant_modifier_inputs(inputs, name):
    relevant = {'rotation'}
    if name not in ('Diamond Mesh', 'Radial Spoke Pattern'):
        relevant.add('cell_size')
    if name in (
        'Honeycomb Hex Pattern',
        'Rounded Slots',
        'Staggered Rounded Slots',
        'Diamond Mesh',
        'Square Grid',
        'Triangle Mesh',
    ):
        relevant.add('tool_rotation')
    if name in (
        'Honeycomb Hex Pattern',
        'Diamond Mesh',
        'Square Grid',
        'Triangle Mesh',
    ):
        relevant.add('web_thickness')
    if name in ('Round Hole Grid', 'Staggered Round Holes'):
        relevant.add('hole_diameter')
    if name in ('Rounded Slots', 'Staggered Rounded Slots'):
        relevant.update(('slot_length', 'slot_width'))
    if name == 'Diamond Mesh':
        relevant.update(('diamond_width', 'diamond_height'))
    if name == 'Radial Spoke Pattern':
        relevant = {
            'rotation',
            'radial_inner_radius',
            'radial_outer_radius',
            'radial_spoke_width',
            'radial_spoke_count',
        }
    if name == 'Gradient Hole Pattern':
        relevant.update((
            'gradient_min_diameter',
            'gradient_max_diameter',
            'gradient_axis',
            'gradient_reverse',
            'gradient_layout',
            'gradient_spacing',
        ))
        spacing = _input(inputs, 'gradient_spacing')
        if spacing and spacing.selectedItem and spacing.selectedItem.name == 'Follow hole size':
            relevant.add('web_thickness')
            relevant.discard('cell_size')
    return relevant


def _update_tool_input_visibility(inputs, editor_focused=False):
    selected = _input(inputs, 'modifier').selectedItem
    name = selected.name if selected else _modifier.name
    relevant = _relevant_modifier_inputs(inputs, name)
    mode_inputs = _TOOL_SHAPE_INPUT_IDS if editor_focused else _PATTERN_INPUT_IDS
    visible = relevant.intersection(mode_inputs)
    for input_id in _modifier.tool_input_ids:
        item = _input(inputs, input_id)
        if item:
            item.isVisible = input_id in visible


def _tool_preview_values(inputs):
    selected = _input(inputs, 'modifier').selectedItem
    values = {'modifier_name': selected.name if selected else _modifier.name}
    for input_id in (
        'cell_size', 'web_thickness', 'rotation', 'tool_rotation', 'hole_diameter',
        'slot_length', 'slot_width', 'diamond_width', 'diamond_height',
        'radial_inner_radius', 'radial_outer_radius', 'radial_spoke_width',
        'gradient_min_diameter', 'gradient_max_diameter',
    ):
        values[input_id] = _input(inputs, input_id).value
    values['radial_spoke_count'] = _input(inputs, 'radial_spoke_count').value
    values['gradient_axis'] = _input(inputs, 'gradient_axis').selectedItem.name
    values['gradient_reverse'] = bool(_input(inputs, 'gradient_reverse').value)
    values['gradient_layout'] = _input(inputs, 'gradient_layout').selectedItem.name
    values['gradient_spacing'] = _input(inputs, 'gradient_spacing').selectedItem.name
    return values


def _send_tool_card(inputs):
    browser = _input(inputs, 'tool_preview')
    selected_browser = _input(inputs, 'tool_selected_preview')
    values = _tool_preview_values(inputs)
    cache_key = json.dumps(values, sort_keys=True, separators=(',', ':'))
    cached = _tool_card_cache.get(cache_key)
    if cached:
        image = cached['image']
        thumbnails = cached['thumbnails']
    else:
        path = tool_preview.render_tool(values)
        image = tool_preview.as_data_uri(path)
        thumbnails = []
        for name in _modifier.names:
            thumbnail_values = dict(values)
            thumbnail_values['modifier_name'] = name
            thumbnail_path = tool_preview.render_tool(thumbnail_values)
            thumbnails.append(
                {
                    'name': name,
                    'image': tool_preview.as_data_uri(thumbnail_path),
                }
            )
        _tool_card_cache.clear()
        _tool_card_cache[cache_key] = {'image': image, 'thumbnails': thumbnails}
    payload = json.dumps(
        {
            'name': _input(inputs, 'modifier').selectedItem.name,
            'image': image,
            'mode': 'editor' if _tool_editor_focused(inputs) else 'main',
            'thumbnails': thumbnails,
        }
    )
    browser.sendInfoToHTML('updateTool', payload)
    if selected_browser:
        selected_browser.sendInfoToHTML('updateTool', payload)


def _tool_editor_focused(inputs):
    close_editor = _input(inputs, 'close_tool_editor')
    return bool(close_editor and close_editor.isVisible)


def _select_modifier(inputs, name):
    modifier = _input(inputs, 'modifier')
    if not modifier or not name:
        return
    matched = False
    for index in range(modifier.listItems.count):
        item = modifier.listItems.item(index)
        if item.name == name:
            item.isSelected = True
            matched = True
    if not matched:
        return
    _update_tool_input_visibility(inputs, _tool_editor_focused(inputs))
    _send_tool_card(inputs)


def _set_tool_editor_focus(inputs, focused):
    if focused:
        _capture_selection_inputs(inputs)
    hidden_when_focused = (
        'body', 'face', 'additional_bodies', 'pattern_origin',
        'alignment_edge', 'cut_extent_face', 'origin_offset_x', 'origin_offset_y',
        'edge_margin', 'internal_borders', 'internal_border_margin',
        'allow_partial_cuts',
        'fill_small_holes', 'borderless', 'cut_depth', 'preview',
        'update_pattern_preview', 'preview_status', 'edit_note',
    )
    for input_id in hidden_when_focused:
        item = _input(inputs, input_id)
        if item:
            item.isVisible = not focused
    _input(inputs, 'modifier').isVisible = False
    browser = _input(inputs, 'tool_preview')
    if browser:
        browser.height = 420 if focused else 176
    selected_browser = _input(inputs, 'tool_selected_preview')
    if selected_browser:
        selected_browser.isVisible = focused
    _input(inputs, 'close_tool_editor').isVisible = focused
    if focused:
        _update_tool_input_visibility(inputs, True)
        _clear_selection_graphics()
    else:
        _update_tool_input_visibility(inputs, False)
        _sync_border_inputs(inputs)
        _restore_selection_inputs(inputs)
        _update_selection_graphics(inputs)
    _send_tool_card(inputs)


def _sync_border_inputs(inputs):
    borderless = not bool(_input(inputs, 'borderless').value)
    internal_borders = bool(_input(inputs, 'internal_borders').value)
    allow_partial = bool(_input(inputs, 'allow_partial_cuts').value)
    to_selected_face = _input(inputs, 'cut_depth').selectedItem.name == 'To selected face'
    _input(inputs, 'edge_margin').isVisible = not borderless
    _input(inputs, 'internal_borders').isEnabled = not borderless
    _input(inputs, 'internal_border_margin').isVisible = (
        not borderless and internal_borders
    )
    _input(inputs, 'fill_small_holes').isVisible = allow_partial
    _input(inputs, 'cut_extent_face').isVisible = to_selected_face


def _native_target(entity, design):
    metadata = _read_native_metadata(entity)
    if not metadata:
        return None
    sketch = adsk.fusion.Sketch.cast(
        _resolve_token(design, metadata.get('sketch_token'))
    )
    feature = adsk.fusion.ExtrudeFeature.cast(
        _resolve_token(design, metadata.get('feature_token'))
    )
    if not sketch or not feature:
        return None
    group = sketch.timelineObject.parentGroup or feature.timelineObject.parentGroup
    return {
        'kind': 'native',
        'sketch': sketch,
        'feature': feature,
        'group': group,
        'metadata': metadata,
    }


def _add_command_inputs(command, settings=None, editing=False):
    inputs = command.commandInputs
    body = inputs.addSelectionInput('body', 'Body', 'Select a solid body')
    body.addSelectionFilter('SolidBodies')
    body.setSelectionLimits(1, 1)
    body.tooltip = 'Blue overlay: the body that will be cut.'
    body.tooltipDescription = (
        'Select the main solid body. Additional bodies use the same blue overlay.'
    )

    face = inputs.addSelectionInput(
        'face',
        'Pattern face',
        'Select a planar face on the body',
    )
    face.addSelectionFilter('PlanarFaces')
    face.setSelectionLimits(1, 1)
    face.tooltip = 'Green overlay: the face where the pattern is laid out.'
    face.tooltipDescription = (
        'This face defines the sketch plane and normal direction for the pattern.'
    )

    additional = inputs.addSelectionInput(
        'additional_bodies',
        'Additional bodies',
        'Only explicitly selected bodies are modified',
    )
    additional.addSelectionFilter('SolidBodies')
    additional.setSelectionLimits(0, 0)
    additional.tooltip = 'Blue overlay: extra participant bodies for the same cut.'

    cut_extent_face = inputs.addSelectionInput(
        'cut_extent_face',
        'Cut extent face',
        'Select the face where the cut should stop',
    )
    cut_extent_face.addSelectionFilter('PlanarFaces')
    cut_extent_face.setSelectionLimits(0, 1)
    cut_extent_face.tooltip = 'Red overlay: the face where To selected face cuts stop.'

    modifier_input = inputs.addDropDownCommandInput(
        'modifier', 'Modifier', adsk.core.DropDownStyles.TextListDropDownStyle
    )
    selected_modifier = (settings or {}).get('modifier_name', _modifier.name)
    for modifier_name in _modifier.names:
        modifier_input.listItems.add(
            modifier_name, modifier_name == selected_modifier, ''
        )
    modifier_input.isVisible = False
    # Place the clickable tool card directly under the preset selector. The HTML
    # sends a ready event after the remaining inputs have been created.
    inputs.addBrowserCommandInput(
        'tool_preview', '', _tool_editor_html(), 216, 176
    )
    _modifier.create_inputs(inputs)
    selected_tool = inputs.addBrowserCommandInput(
        'tool_selected_preview', '', _selected_tool_html(), 216, 104
    )
    selected_tool.isVisible = False

    if settings:
        for input_id in (
            'cell_size', 'web_thickness', 'edge_margin', 'rotation', 'tool_rotation',
            'origin_offset_x', 'origin_offset_y', 'internal_border_margin',
            'hole_diameter', 'slot_length', 'slot_width', 'diamond_width',
            'diamond_height', 'radial_inner_radius', 'radial_outer_radius',
            'radial_spoke_width', 'gradient_min_diameter', 'gradient_max_diameter',
        ):
            _input(inputs, input_id).expression = settings.get(
                input_id, _default_settings()[input_id]
            )
        _input(inputs, 'borderless').value = not bool(settings['borderless'])
        _input(inputs, 'internal_borders').value = bool(
            settings.get('internal_borders', _default_settings()['internal_borders'])
        )
        _input(inputs, 'allow_partial_cuts').value = bool(
            settings.get('allow_partial_cuts', _default_settings()['allow_partial_cuts'])
        )
        _input(inputs, 'fill_small_holes').value = int(
            settings.get('fill_small_holes', _default_settings()['fill_small_holes'])
        )
        cut_depth = _input(inputs, 'cut_depth')
        saved_cut_depth = settings.get('cut_depth', _default_settings()['cut_depth'])
        for index in range(cut_depth.listItems.count):
            item = cut_depth.listItems.item(index)
            item.isSelected = item.name == saved_cut_depth
        _input(inputs, 'radial_spoke_count').value = int(settings['radial_spoke_count'])
        axis = _input(inputs, 'gradient_axis')
        for index in range(axis.listItems.count):
            item = axis.listItems.item(index)
            item.isSelected = item.name == settings['gradient_axis']
        _input(inputs, 'gradient_reverse').value = bool(settings['gradient_reverse'])
        for input_id, setting_id in (
            ('gradient_layout', 'gradient_layout'),
            ('gradient_spacing', 'gradient_spacing'),
        ):
            dropdown = _input(inputs, input_id)
            for index in range(dropdown.listItems.count):
                item = dropdown.listItems.item(index)
                item.isSelected = item.name == settings[setting_id]

    update_button = inputs.addBoolValueInput(
        'update_pattern_preview', '', False, '', False
    )
    update_button.text = 'Update Pattern Preview'
    inputs.addTextBoxCommandInput(
        'preview_status',
        '',
        _PREVIEW_STATUS_READY,
        1,
        True,
    )
    close_editor = inputs.addBoolValueInput('close_tool_editor', '', False, '', False)
    close_editor.text = 'Done'
    close_editor.isVisible = False
    _update_tool_input_visibility(inputs, False)

    _sync_border_inputs(inputs)
    if editing:
        preview = _input(inputs, 'preview')
        preview.value = False
        preview.isVisible = False
        update_button.isVisible = False
        inputs.addTextBoxCommandInput(
            'edit_note',
            '',
            'The existing cut is rebuilt when you click OK.',
            1,
            True,
        )
    return inputs


def _dependency_entities(custom_feature):
    entities = {}
    # Body and face are intentionally derived from the grouped sketch. Making a
    # custom feature depend on the same body/face its child cut modifies creates
    # a circular dependency and Fusion rejects CustomFeatures.add with
    # "make params invalid".
    for child in custom_feature.features:
        sketch = adsk.fusion.Sketch.cast(child)
        if sketch:
            face = adsk.fusion.BRepFace.cast(sketch.referencePlane)
            if face:
                entities['face'] = face
                entities['body'] = face.body
                break
    for dependency_id in ('pattern_origin', 'alignment_edge', 'cut_extent_face'):
        dependency = custom_feature.dependencies.itemById(dependency_id)
        if dependency and dependency.entity:
            entities[dependency_id] = dependency.entity
    return entities


def _add_dependencies(target, context):
    dependencies = (
        ('pattern_origin', context.get('origin_entity')),
        ('alignment_edge', context.get('alignment_edge')),
        ('cut_extent_face', context.get('cut_extent_face')),
    )
    existing_dependencies = adsk.fusion.CustomFeatureDependencies.cast(target)
    for dependency_id, entity in dependencies:
        if not entity:
            continue
        if existing_dependencies:
            succeeded = bool(target.add(dependency_id, entity))
        else:
            succeeded = target.addDependency(dependency_id, entity)
        if not succeeded:
            raise RuntimeError(
                'Fusion could not save the {} feature dependency.'.format(dependency_id)
            )


def _add_custom_parameters(feature_input, inputs):
    definitions = (
        ('cell_size', 'Cell Size', 'mm'),
        ('web_thickness', 'Web Thickness', 'mm'),
        ('origin_offset_x', 'Origin X Offset', 'mm'),
        ('origin_offset_y', 'Origin Y Offset', 'mm'),
        ('edge_margin', 'External Border Margin', 'mm'),
        ('internal_border_margin', 'Internal Border Margin', 'mm'),
        ('rotation', 'Pattern Angle', 'deg'),
        ('tool_rotation', 'Tool Rotation', 'deg'),
    )
    for parameter_id, label, units in definitions:
        value = adsk.core.ValueInput.createByString(_input(inputs, parameter_id).expression)
        if not feature_input.addCustomParameter(
            parameter_id, label, value, units, False
        ):
            raise RuntimeError(
                'Fusion could not create the {} custom parameter.'.format(label)
            )


def _update_custom_parameters(custom_feature, inputs):
    for parameter_id in (
        'cell_size',
        'web_thickness',
        'origin_offset_x',
        'origin_offset_y',
        'edge_margin',
        'internal_border_margin',
        'rotation',
        'tool_rotation',
    ):
        parameter = custom_feature.parameters.itemById(parameter_id)
        if parameter:
            parameter.expression = _input(inputs, parameter_id).expression


def _prepare_custom_feature_input(context, inputs):
    if not _custom_feature_definition:
        raise RuntimeError('The Speed Holes custom-feature definition is unavailable.')
    custom_features = context['root_component'].features.customFeatures
    feature_input = custom_features.createInput(_custom_feature_definition)
    if not feature_input:
        raise RuntimeError('Fusion could not create the Speed Holes feature input.')
    _add_custom_parameters(feature_input, inputs)
    # Capture optional point/edge references before the cut can alter topology.
    _add_dependencies(feature_input, context)
    return custom_features, feature_input


def _generate_custom_feature(context, params, inputs):
    # Fusion 360's preview CustomFeature API currently rejects this feature with
    # "make params invalid" on commit. Use a native timeline group plus persistent
    # attributes instead; the dedicated Edit Speed Holes command rebuilds it.
    result = _modifier.generate(context, params)
    return _finalize_native_feature(context, inputs, result)


def _confirm_pattern_size(context, count):
    if count > _modifier.maximum_holes:
        raise ValueError(
            'This pattern would create more than {} holes. Increase the cell size '
            'or reduce the patterned area.'.format(_modifier.maximum_holes)
        )
    if count > _modifier.warning_holes:
        result = context['ui'].messageBox(
            'This pattern will create about {} holes and may take a while. Continue?'.format(
                count
            ),
            'Speed Holes',
            adsk.core.MessageBoxButtonTypes.YesNoButtonType,
            adsk.core.MessageBoxIconTypes.WarningIconType,
        )
        return result == adsk.core.DialogResults.DialogYes
    return True


def _find_feature_to_edit():
    app = adsk.core.Application.get()
    design = active_design()
    feature = adsk.fusion.CustomFeature.cast(app.activeEditObject)
    if feature and feature.definition and feature.definition.id == CUSTOM_FEATURE_ID:
        return feature
    selections = app.userInterface.activeSelections
    for index in range(selections.count):
        entity = selections.item(index).entity
        feature = adsk.fusion.CustomFeature.cast(entity)
        if feature and feature.definition and feature.definition.id == CUSTOM_FEATURE_ID:
            return feature
        native = _native_target(entity, design)
        if native:
            return native

        group = adsk.fusion.TimelineGroup.cast(entity)
        if group:
            for item_index in range(group.count):
                native = _native_target(group.item(item_index).entity, design)
                if native:
                    native['group'] = group
                    return native

    # If the design contains exactly one native Speed Holes pattern, make the
    # Edit button convenient even when nothing is explicitly selected.
    candidates = []
    for sketch in design.rootComponent.sketches:
        native = _native_target(sketch, design)
        if native:
            candidates.append(native)
    if len(candidates) == 1:
        return candidates[0]
    return None


def _edit_target_settings(target):
    if isinstance(target, dict):
        defaults = _default_settings()
        defaults.update(target['metadata'].get('settings', {}))
        return defaults
    return _load_settings(target)


def _edit_target_entities(target):
    if not isinstance(target, dict):
        return _dependency_entities(target)
    design = active_design()
    sketch = target['sketch']
    face = adsk.fusion.BRepFace.cast(sketch.referencePlane)
    entities = {}
    if face:
        entities['face'] = face
        entities['body'] = face.body
    origin = _resolve_token(design, target['metadata'].get('origin_token'))
    alignment = _resolve_token(design, target['metadata'].get('alignment_token'))
    cut_extent_face = _resolve_token(
        design,
        target['metadata'].get('cut_extent_face_token'),
    )
    additional_bodies = []
    for token in target['metadata'].get('additional_body_tokens', []):
        body = adsk.fusion.BRepBody.cast(_resolve_token(design, token))
        if body:
            additional_bodies.append(body)
    if origin:
        entities['pattern_origin'] = origin
    if alignment:
        entities['alignment_edge'] = alignment
    if cut_extent_face:
        entities['cut_extent_face'] = cut_extent_face
    if additional_bodies:
        entities['additional_bodies'] = additional_bodies
    return entities


class CommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        global _preview_result_valid, _pattern_preview_requested, _preserved_selection_entities
        try:
            _preview_result_valid = False
            _pattern_preview_requested = False
            _preserved_selection_entities = {}
            command = args.command
            try:
                active_design()
            except Exception as error:
                command.commandInputs.addTextBoxCommandInput(
                    'design_error', 'Speed Holes', str(error), 2, True
                )
                command.isOKButtonVisible = False
                command.cancelButtonText = 'Close'
                return
            command.isRepeatable = True
            _add_command_inputs(command)
            _attach_command_handlers(command, editing=False)
        except Exception:
            show_error('Could not create the Speed Holes command.', traceback.format_exc())


class EditCommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        global _active_edit_feature, _preserved_selection_entities
        try:
            _preserved_selection_entities = {}
            command = args.command
            feature = _find_feature_to_edit()
            if not feature:
                command.commandInputs.addTextBoxCommandInput(
                    'edit_error',
                    'Speed Holes',
                    'Select a Speed Holes sketch or cut in the timeline, then run Edit Speed Holes.',
                    2,
                    True,
                )
                command.isOKButtonVisible = False
                command.cancelButtonText = 'Close'
                return
            _active_edit_feature = feature
            _add_command_inputs(command, _edit_target_settings(feature), editing=True)
            activate_handler = PopulateSelectionsHandler(_edit_target_entities(feature))
            command.activate.add(activate_handler)
            _command_handlers.append(activate_handler)
            _attach_command_handlers(command, editing=True)
        except Exception:
            show_error('Could not edit the Speed Holes feature.', traceback.format_exc())


class PopulateSelectionsHandler(adsk.core.CommandEventHandler):
    def __init__(self, entities):
        super().__init__()
        self.entities = entities

    def notify(self, args):
        inputs = args.command.commandInputs
        for dependency_id, input_id in (
            ('body', 'body'),
            ('face', 'face'),
            ('additional_bodies', 'additional_bodies'),
            ('pattern_origin', 'pattern_origin'),
            ('alignment_edge', 'alignment_edge'),
            ('cut_extent_face', 'cut_extent_face'),
        ):
            entity = self.entities.get(dependency_id)
            if entity:
                if isinstance(entity, list):
                    for item in entity:
                        _input(inputs, input_id).addSelection(item)
                else:
                    _input(inputs, input_id).addSelection(entity)
        _capture_selection_inputs(inputs)
        _update_selection_graphics(inputs)


class ToolCardHTMLHandler(adsk.core.HTMLEventHandler):
    def __init__(self, inputs):
        super().__init__()
        self.inputs = inputs

    def notify(self, args):
        try:
            if args.action == 'openToolEditor':
                _set_tool_editor_focus(self.inputs, True)
            elif args.action == 'selectModifier':
                data = json.loads(args.data or '{}')
                _select_modifier(self.inputs, data.get('name', ''))
            elif args.action == 'ready':
                _send_tool_card(self.inputs)
            args.returnData = 'OK'
        except Exception:
            adsk.core.Application.get().log(
                'Speed Holes tool-card event failed:\n{}'.format(traceback.format_exc())
            )


class ValidateInputsHandler(adsk.core.ValidateInputsEventHandler):
    def notify(self, args):
        if _preview_result_valid:
            try:
                params = _modifier.read_inputs(args.inputs)
                _modifier.validate({}, params)
                args.areInputsValid = True
                return
            except Exception:
                pass
        valid, _message = _validate(args.inputs)
        args.areInputsValid = valid


class InputChangedHandler(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        global _preview_result_valid, _pattern_preview_requested, _origin_only_change
        _preview_result_valid = False
        input_id = args.input.id
        origin_only_input = input_id in ('origin_offset_x', 'origin_offset_y')
        _origin_only_change = origin_only_input
        if input_id in _SELECTION_INPUT_IDS:
            _capture_selection_inputs(args.inputs, clear_empty=bool(args.input.isVisible))
            _update_selection_graphics(args.inputs)
        if input_id in ('origin_offset_x', 'origin_offset_y', 'cell_size'):
            _update_origin_graphics(args.inputs)
        if input_id == 'modifier':
            _update_tool_input_visibility(args.inputs, _tool_editor_focused(args.inputs))
        if input_id == 'gradient_spacing':
            _update_tool_input_visibility(args.inputs, _tool_editor_focused(args.inputs))
        if input_id == 'close_tool_editor':
            _set_tool_editor_focus(args.inputs, False)
        if input_id == 'modifier' or input_id in _modifier.tool_input_ids:
            try:
                _send_tool_card(args.inputs)
            except Exception:
                adsk.core.Application.get().log(
                    'Speed Holes tool preview failed:\n{}'.format(traceback.format_exc())
                )

        if input_id == 'update_pattern_preview':
            _pattern_preview_requested = True
            _origin_only_change = False
            _set_preview_status(args.inputs, 'Updating full pattern preview...')
        elif input_id == 'preview':
            _pattern_preview_requested = bool(args.input.value)
            _set_preview_status(args.inputs, _PREVIEW_STATUS_READY)
        elif origin_only_input:
            _pattern_preview_requested = False
            _set_preview_status(args.inputs, 'Origin marker updated.')
        elif input_id not in ('tool_preview', 'tool_selected_preview'):
            _pattern_preview_requested = bool(_input(args.inputs, 'preview').value)
            _set_preview_status(args.inputs, 'Preview update pending...')

        if args.input.id in (
            'borderless',
            'internal_borders',
            'allow_partial_cuts',
            'cut_depth',
        ):
            _sync_border_inputs(args.inputs)
            if args.input.id == 'cut_depth':
                _update_selection_graphics(args.inputs)


class PreviewHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        global _preview_result_valid, _pattern_preview_requested, _origin_only_change
        command = args.command
        try:
            _preview_result_valid = False
            if _origin_only_change and not _pattern_preview_requested:
                _update_origin_graphics(command.commandInputs)
                _set_preview_status(command.commandInputs, 'Origin marker updated.')
                args.isValidResult = False
                return
            auto_preview = _input(command.commandInputs, 'preview').value
            if not auto_preview and not _pattern_preview_requested:
                _set_preview_status(command.commandInputs, _PREVIEW_STATUS_READY)
                args.isValidResult = False
                return
            context = _read_context(command.commandInputs)
            params = _modifier.read_inputs(command.commandInputs)
            _modifier.validate(context, params)
            include_partial_boundaries = (
                _pattern_preview_requested or not _partial_boundary_preview_needed(params)
            )
            staged_params = _preview_params(params, include_partial_boundaries)
            if include_partial_boundaries:
                _set_preview_status(
                    command.commandInputs,
                    'Updating openings and boundary cuts...',
                )
            else:
                _set_preview_status(command.commandInputs, 'Previewing complete openings...')
            count = _modifier.estimate_hole_count(context, staged_params)
            if count > _modifier.preview_hole_limit:
                _set_preview_status(
                    command.commandInputs,
                    'Preview skipped: pattern is over the preview limit.',
                )
                args.isValidResult = False
                return
            _generate_custom_feature(context, staged_params, command.commandInputs)
            _update_origin_graphics(command.commandInputs)
            if include_partial_boundaries:
                # The preview contains the complete custom feature, so Fusion can keep it
                # as the final result if the user clicks OK without changing an input.
                args.isValidResult = True
                _preview_result_valid = True
                _set_preview_status(command.commandInputs, 'Full preview ready.')
            else:
                # The fast partial-cut preview deliberately omits boundary clips, so
                # Fusion must execute the real single-operation cut if the user clicks OK.
                args.isValidResult = False
                _preview_result_valid = False
                _set_preview_status(command.commandInputs, _PREVIEW_STATUS_QUICK)
            _pattern_preview_requested = False
            _origin_only_change = False
        except Exception:
            _preview_result_valid = False
            _pattern_preview_requested = False
            _origin_only_change = False
            args.isValidResult = False
            _set_preview_status(command.commandInputs, 'Preview could not be generated.')
            adsk.core.Application.get().log(
                'Speed Holes preview failed:\n{}'.format(traceback.format_exc())
            )


class ExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        command = args.command
        try:
            _set_preview_status(command.commandInputs, 'Creating final cut...')
            context = _read_context(command.commandInputs)
            params = _modifier.read_inputs(command.commandInputs)
            _modifier.validate(context, params)
            count = _modifier.estimate_hole_count(context, params)
            if not _confirm_pattern_size(context, count):
                args.executeFailed = True
                args.executeFailedMessage = 'Speed Holes was cancelled.'
                _set_preview_status(command.commandInputs, 'Final cut cancelled.')
                return
            result = _generate_custom_feature(context, params, command.commandInputs)
            context['app'].log(
                'Speed Holes created {} {} openings.'.format(
                    result['hole_count'], params['modifier_name']
                )
            )
            _set_preview_status(command.commandInputs, 'Final cut created.')
        except Exception as error:
            args.executeFailed = True
            args.executeFailedMessage = str(error)
            _set_preview_status(command.commandInputs, 'Final cut failed.')
            show_error('Speed Holes could not create the pattern.', traceback.format_exc())


class EditExecuteHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        command = args.command
        edit_target = _active_edit_feature
        try:
            _set_preview_status(command.commandInputs, 'Rebuilding final cut...')
            if not edit_target:
                raise RuntimeError('The Speed Holes feature is no longer available.')
            context = _read_context(command.commandInputs)
            params = _modifier.read_inputs(command.commandInputs)
            _modifier.validate(context, params)
            count = _modifier.estimate_hole_count(context, params)
            if not _confirm_pattern_size(context, count):
                args.executeFailed = True
                args.executeFailedMessage = 'Speed Holes editing was cancelled.'
                _set_preview_status(command.commandInputs, 'Rebuild cancelled.')
                return

            if isinstance(edit_target, dict):
                sketch = edit_target['sketch']
                feature = edit_target['feature']
                if not sketch.isValid or not feature.isValid:
                    raise RuntimeError('The original Speed Holes geometry is no longer valid.')
                group = edit_target.get('group')
                if group and group.isValid and not group.deleteMe(False):
                    raise RuntimeError('Fusion could not open the Speed Holes timeline group.')
                face_signature = _face_plane_signature(context['face'])
                feature.timelineObject.rollTo(False)
                if not feature.deleteMe() or not sketch.deleteMe():
                    raise RuntimeError('Fusion could not remove the previous pattern geometry.')
                _refresh_context_face(context, face_signature)
                result = _modifier.generate(context, params)
                _finalize_native_feature(context, command.commandInputs, result)
            else:
                custom_feature = edit_target
                if not custom_feature.isValid:
                    raise RuntimeError('The Speed Holes custom feature is no longer valid.')
                old_features = list(custom_feature.features)
                if not custom_feature.setStartAndEndFeatures(None, None):
                    raise RuntimeError('Fusion could not unpack the Speed Holes feature for editing.')
                custom_feature.timelineObject.rollTo(True)
                for child in reversed(old_features):
                    if child and child.isValid and not child.deleteMe():
                        raise RuntimeError('Fusion could not remove the previous pattern geometry.')
                dependencies = custom_feature.dependencies
                dependencies.deleteAll()
                _add_dependencies(dependencies, context)
                result = _modifier.generate(context, params)
                if not custom_feature.setStartAndEndFeatures(
                    result['sketch'], result['feature']
                ):
                    raise RuntimeError('Fusion could not regroup the edited Speed Holes feature.')
                _save_settings(custom_feature, command.commandInputs)
                _update_custom_parameters(custom_feature, command.commandInputs)
                custom_feature.name = 'Speed Holes - Honeycomb'
            _set_preview_status(command.commandInputs, 'Final cut rebuilt.')
        except Exception as error:
            args.executeFailed = True
            args.executeFailedMessage = str(error)
            _set_preview_status(command.commandInputs, 'Rebuild failed.')
            show_error('Speed Holes could not edit the pattern.', traceback.format_exc())


class DestroyHandler(adsk.core.CommandEventHandler):
    def __init__(self, editing=False):
        super().__init__()
        self.editing = editing

    def notify(self, args):
        global _active_edit_feature, _preview_result_valid, _pattern_preview_requested
        global _preserved_selection_entities
        if self.editing:
            _active_edit_feature = None
        _preview_result_valid = False
        _pattern_preview_requested = False
        _preserved_selection_entities = {}
        _tool_card_cache.clear()
        _clear_selection_graphics()
        _clear_origin_graphics()
        tool_preview.cleanup()
        _command_handlers.clear()


def _attach_command_handlers(command, editing):
    pairs = [
        (command.validateInputs, ValidateInputsHandler()),
        (command.inputChanged, InputChangedHandler()),
        (command.destroy, DestroyHandler(editing)),
    ]
    tool_card_handler = ToolCardHTMLHandler(command.commandInputs)
    command.incomingFromHTML.add(tool_card_handler)
    _command_handlers.append(tool_card_handler)
    if editing:
        pairs.append((command.execute, EditExecuteHandler()))
    else:
        pairs.extend(
            [
                (command.execute, ExecuteHandler()),
                (command.executePreview, PreviewHandler()),
            ]
        )
    for event, handler in pairs:
        event.add(handler)
        # Fusion keeps only weak references to Python event handlers.
        _command_handlers.append(handler)


def start():
    global _custom_feature_definition
    app = adsk.core.Application.get()
    ui = app.userInterface
    command_definitions = ui.commandDefinitions

    command_definition = command_definitions.itemById(COMMAND_ID)
    if not command_definition:
        command_definition = command_definitions.addButtonDefinition(
            COMMAND_ID, COMMAND_NAME, COMMAND_DESCRIPTION, _resource_dir()
        )
    created_handler = CommandCreatedHandler()
    command_definition.commandCreated.add(created_handler)
    _persistent_handlers.append(created_handler)

    edit_definition = command_definitions.itemById(EDIT_COMMAND_ID)
    if not edit_definition:
        edit_definition = command_definitions.addButtonDefinition(
            EDIT_COMMAND_ID,
            'Edit Speed Holes',
            'Edit a selected Speed Holes pattern.',
            _resource_dir('edit_speed_holes'),
        )
    edit_created_handler = EditCommandCreatedHandler()
    edit_definition.commandCreated.add(edit_created_handler)
    _persistent_handlers.append(edit_created_handler)

    workspace = ui.workspaces.itemById(WORKSPACE_ID)
    if not workspace:
        raise RuntimeError('The Fusion Design workspace is unavailable.')
    panel = workspace.toolbarPanels.itemById(PANEL_ID)
    if not panel:
        panel = workspace.toolbarPanels.add(PANEL_ID, 'Add-Ins', '', False)
    control = panel.controls.itemById(COMMAND_ID)
    if not control:
        control = panel.controls.addCommand(command_definition)
        control.isPromotedByDefault = True
        control.isPromoted = True
    edit_control = panel.controls.itemById(EDIT_COMMAND_ID)
    if not edit_control:
        edit_control = panel.controls.addCommand(edit_definition)
        edit_control.isPromotedByDefault = True
        edit_control.isPromoted = True


def stop():
    global _custom_feature_definition, _active_edit_feature
    ui = adsk.core.Application.get().userInterface
    workspace = ui.workspaces.itemById(WORKSPACE_ID)
    if workspace:
        panel = workspace.toolbarPanels.itemById(PANEL_ID)
        if panel:
            for command_id in (COMMAND_ID, EDIT_COMMAND_ID):
                control = panel.controls.itemById(command_id)
                if control:
                    control.deleteMe()
    for command_id in (COMMAND_ID, EDIT_COMMAND_ID):
        command_definition = ui.commandDefinitions.itemById(command_id)
        if command_definition:
            command_definition.deleteMe()
    _custom_feature_definition = None
    _active_edit_feature = None
    _command_handlers.clear()
    _persistent_handlers.clear()
