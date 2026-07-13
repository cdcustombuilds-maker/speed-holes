"""Toolbar, creation, and custom-feature editing commands for Speed Holes."""

import json
import os
import traceback
from pathlib import Path

import adsk.core
import adsk.fusion

from lib.fusion_helpers import active_design, show_error
from lib import preview_model
from lib import user_settings
from modifiers.engine import read_input_from_def
from modifiers.pattern_library import PatternLibraryModifier
from modifiers.presets import (
    ALL_INPUT_DEFS,
    PATTERN_SCOPE_IDS,
    TOOL_SCOPE_IDS,
    default_settings as registry_default_settings,
    preset_for,
)


COMMAND_ID = 'SpeedHoles_HoneycombCommand'
EDIT_COMMAND_ID = 'SpeedHoles_EditHoneycombCommand'
COMMAND_NAME = 'Speed Holes'
COMMAND_DESCRIPTION = 'Create perforation and mesh cut patterns on a planar body face.'
WORKSPACE_ID = 'FusionSolidEnvironment'
PANEL_ID = 'SolidScriptsAddinsPanel'
ATTRIBUTE_GROUP = 'SpeedHoles'
ATTRIBUTE_NAME = 'feature_data'

_persistent_handlers = []
_command_handlers = []
_modifier = PatternLibraryModifier()
_active_edit_feature = None
_preview_result_valid = False
_pattern_preview_requested = False
_origin_only_change = False
_preserved_selection_entities = {}
_gallery_items = None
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

# Which inputs appear on the main form vs inside the focused tool editor is
# derived from each InputDef's scope in the preset registry.
_PATTERN_INPUT_IDS = PATTERN_SCOPE_IDS
_TOOL_SHAPE_INPUT_IDS = TOOL_SCOPE_IDS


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
    item = inputs.itemById(input_id)
    if item:
        return item
    # Defensive fallback: search group children in case this Fusion build's
    # itemById does not recurse into GroupCommandInput children.
    try:
        for index in range(inputs.count):
            group = adsk.core.GroupCommandInput.cast(inputs.item(index))
            if group:
                nested = _input(group.children, input_id)
                if nested:
                    return nested
    except Exception:
        pass
    return None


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
    """Serialize the dialog into the persisted-settings dict.

    Keys and value semantics come from the preset registry; they are the
    stored-attribute compatibility contract with older saved patterns.
    """
    settings = {'modifier_name': _input(inputs, 'modifier').selectedItem.name}
    for definition in ALL_INPUT_DEFS:
        if not definition.persist:
            continue
        item = _input(inputs, definition.id)
        if definition.kind == 'value':
            settings[definition.id] = item.expression
        elif definition.kind == 'bool':
            value = bool(item.value)
            settings[definition.id] = (not value) if definition.invert_persisted else value
        elif definition.kind == 'int_spinner':
            settings[definition.id] = item.value
        elif definition.kind == 'dropdown':
            settings[definition.id] = item.selectedItem.name
    return settings


def _default_settings():
    return registry_default_settings()


def _apply_settings_to_inputs(inputs, settings):
    """Restore a persisted-settings dict into the dialog inputs.

    Unknown settings keys are ignored (the loop iterates registry defs), and
    missing keys fall back to registry defaults, so both older and newer saved
    patterns restore cleanly.
    """
    for definition in ALL_INPUT_DEFS:
        if not definition.persist:
            continue
        item = _input(inputs, definition.id)
        if not item:
            continue
        value = settings.get(definition.id, definition.default)
        if definition.kind == 'value':
            item.expression = value
        elif definition.kind == 'bool':
            value = bool(value)
            item.value = (not value) if definition.invert_persisted else value
        elif definition.kind == 'int_spinner':
            item.value = int(value)
        elif definition.kind == 'dropdown':
            for index in range(item.listItems.count):
                list_item = item.listItems.item(index)
                list_item.isSelected = list_item.name == value


def _last_used_settings():
    """Last-used settings merged over registry defaults, for new patterns."""
    saved = user_settings.load_last_settings()
    if not saved:
        return None
    defaults = _default_settings()
    defaults.update(saved)
    return defaults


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
    def get_value(input_id):
        item = _input(inputs, input_id)
        if not item:
            return None
        if hasattr(item, 'selectedItem'):
            selected = item.selectedItem
            return selected.name if selected else None
        return getattr(item, 'value', None)

    return preset_for(name).relevant_input_ids(get_value)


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
    """Current registry-input values plus display expressions for callouts."""
    selected = _input(inputs, 'modifier').selectedItem
    values = {'modifier_name': selected.name if selected else _modifier.name}
    expressions = {}
    for definition in ALL_INPUT_DEFS:
        item = _input(inputs, definition.id)
        if not item:
            continue
        values[definition.id] = read_input_from_def(inputs, definition)
        if definition.kind == 'value':
            expressions[definition.id] = item.expression
    return values, expressions


def _send_tool_scene(inputs):
    """Send the live cutting-tool scene to both browser cards."""
    browser = _input(inputs, 'tool_preview')
    if not browser:
        return
    values, expressions = _tool_preview_values(inputs)
    name = values['modifier_name']
    scene = preview_model.build_scene(preset_for(name), values, expressions)
    payload = json.dumps(
        {
            'name': name,
            'mode': 'editor' if _tool_editor_focused(inputs) else 'main',
            'scene': scene,
        }
    )
    browser.sendInfoToHTML('updateTool', payload)
    selected_browser = _input(inputs, 'tool_selected_preview')
    if selected_browser:
        selected_browser.sendInfoToHTML('updateTool', payload)


def _send_gallery(inputs):
    """Send the preset gallery (default-value thumbnails, built once)."""
    global _gallery_items
    browser = _input(inputs, 'tool_preview')
    if not browser:
        return
    if _gallery_items is None:
        _gallery_items = preview_model.build_gallery()
    modifier = _input(inputs, 'modifier').selectedItem
    payload = json.dumps(
        {
            'selected': modifier.name if modifier else _modifier.name,
            'items': _gallery_items,
        }
    )
    browser.sendInfoToHTML('updateGallery', payload)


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
    _send_tool_scene(inputs)


def _set_tool_editor_focus(inputs, focused):
    if focused:
        _capture_selection_inputs(inputs)
    # The exit path first: Done must be available even if a later step fails.
    close_editor = _input(inputs, 'close_tool_editor')
    if close_editor:
        close_editor.isVisible = focused
    selected_browser = _input(inputs, 'tool_selected_preview')
    if selected_browser:
        selected_browser.isVisible = focused
    # While the editor is focused, OK must not commit the cut; Done is the
    # only way forward.
    try:
        inputs.command.isOKButtonVisible = not focused
    except Exception:
        pass
    # The focused editor keeps only the tool card cluster and the Cutting
    # Tool group on screen. Child isVisible flags survive hiding a group, so
    # per-preset relevance state is intact when the other groups come back.
    for group_id in _GROUP_IDS:
        if group_id == 'group_tool':
            continue
        group = _input(inputs, group_id)
        if group:
            group.isVisible = not focused
    modifier = _input(inputs, 'modifier')
    if modifier:
        modifier.isVisible = False
    try:
        browser = _input(inputs, 'tool_preview')
        if browser:
            browser.height = 420 if focused else 176
    except Exception:
        adsk.core.Application.get().log(
            'Speed Holes could not resize the tool card:\n{}'.format(traceback.format_exc())
        )
    if focused:
        _update_tool_input_visibility(inputs, True)
        _clear_selection_graphics()
        # Re-send the gallery in case the ready-time payload was lost (the
        # browser may reload when the card is resized).
        _send_gallery(inputs)
    else:
        _update_tool_input_visibility(inputs, False)
        _sync_border_inputs(inputs)
        _restore_selection_inputs(inputs)
        _update_selection_graphics(inputs)
    _send_tool_scene(inputs)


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


_GROUP_IDS = (
    'group_selection',
    'group_tool',
    'group_placement',
    'group_borders',
    'group_output',
)


def _add_group(inputs, group_id, title):
    group = inputs.addGroupCommandInput(group_id, title)
    group.isExpanded = True
    try:
        group.isEnabledCheckBoxDisplayed = False
    except Exception:
        pass
    return group


def _add_command_inputs(command, settings=None, editing=False):
    inputs = command.commandInputs
    selection_group = _add_group(inputs, 'group_selection', 'Selection')
    groups = {'selection': selection_group.children}

    body = groups['selection'].addSelectionInput('body', 'Body', 'Select a solid body')
    body.addSelectionFilter('SolidBodies')
    body.setSelectionLimits(1, 1)
    body.tooltip = 'Blue overlay: the body that will be cut.'
    body.tooltipDescription = (
        'Select the main solid body. Additional bodies use the same blue overlay.'
    )

    face = groups['selection'].addSelectionInput(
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

    additional = groups['selection'].addSelectionInput(
        'additional_bodies',
        'Additional bodies',
        'Only explicitly selected bodies are modified',
    )
    additional.addSelectionFilter('SolidBodies')
    additional.setSelectionLimits(0, 0)
    additional.tooltip = 'Blue overlay: extra participant bodies for the same cut.'

    # The tool card cluster lives at dialog root, NOT inside a group: browser
    # inputs and their height changes are only proven to behave at root level,
    # and the Done button must never depend on group-child visibility.
    modifier_input = inputs.addDropDownCommandInput(
        'modifier', 'Modifier', adsk.core.DropDownStyles.TextListDropDownStyle
    )
    selected_modifier = (settings or {}).get('modifier_name', _modifier.name)
    if selected_modifier not in _modifier.names:
        selected_modifier = _modifier.name
    for modifier_name in _modifier.names:
        modifier_input.listItems.add(
            modifier_name, modifier_name == selected_modifier, ''
        )
    modifier_input.isVisible = False
    # The live selected-tool banner sits ABOVE the gallery browser in editor
    # mode; both pages send a ready event once loaded and data is (re)sent
    # on it.
    selected_tool = inputs.addBrowserCommandInput(
        'tool_selected_preview', '', _selected_tool_html(), 216, 120
    )
    selected_tool.isVisible = False
    inputs.addBrowserCommandInput(
        'tool_preview', '', _tool_editor_html(), 216, 176
    )
    close_editor = inputs.addBoolValueInput('close_tool_editor', '', False, '', False)
    close_editor.text = 'Done'
    close_editor.isVisible = False

    tool_group = _add_group(inputs, 'group_tool', 'Cutting Tool')
    placement_group = _add_group(inputs, 'group_placement', 'Placement')
    borders_group = _add_group(inputs, 'group_borders', 'Borders & Partial Cuts')
    output_group = _add_group(inputs, 'group_output', 'Cut Depth & Preview')
    groups.update({
        'tool': tool_group.children,
        'placement': placement_group.children,
        'border': borders_group.children,
        'output': output_group.children,
    })

    _modifier.create_inputs(inputs, groups)

    cut_extent_face = groups['output'].addSelectionInput(
        'cut_extent_face',
        'Cut extent face',
        'Select the face where the cut should stop',
    )
    cut_extent_face.addSelectionFilter('PlanarFaces')
    cut_extent_face.setSelectionLimits(0, 1)
    cut_extent_face.tooltip = 'Red overlay: the face where To selected face cuts stop.'

    groups['output'].addBoolValueInput('preview', 'Auto pattern preview', True, '', False)
    update_button = groups['output'].addBoolValueInput(
        'update_pattern_preview', '', False, '', False
    )
    update_button.text = 'Update Pattern Preview'
    groups['output'].addTextBoxCommandInput(
        'preview_status',
        '',
        _PREVIEW_STATUS_READY,
        1,
        True,
    )

    if settings:
        _apply_settings_to_inputs(inputs, settings)

    _update_tool_input_visibility(inputs, False)
    _sync_border_inputs(inputs)
    if editing:
        preview = _input(inputs, 'preview')
        preview.value = False
        preview.isVisible = False
        update_button.isVisible = False
        groups['output'].addTextBoxCommandInput(
            'edit_note',
            '',
            'The existing cut is rebuilt when you click OK.',
            1,
            True,
        )
    return inputs


def _generate_pattern_feature(context, params, inputs):
    # Fusion 360's preview CustomFeature API rejects this pattern with "make
    # params invalid" on commit. Speed Holes therefore uses a native timeline
    # group plus persistent attributes; Edit Speed Holes rebuilds it.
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
    selections = app.userInterface.activeSelections
    for index in range(selections.count):
        entity = selections.item(index).entity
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
    defaults = _default_settings()
    defaults.update(target['metadata'].get('settings', {}))
    return defaults


def _edit_target_entities(target):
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
            _add_command_inputs(command, _last_used_settings())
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
            elif args.action == 'closeToolEditor':
                _set_tool_editor_focus(self.inputs, False)
            elif args.action == 'selectModifier':
                data = json.loads(args.data or '{}')
                _select_modifier(self.inputs, data.get('name', ''))
            elif args.action == 'ready':
                _send_gallery(self.inputs)
                _send_tool_scene(self.inputs)
            elif args.action == 'selectedReady':
                # The banner page (re)loaded; give it the current scene.
                _send_tool_scene(self.inputs)
            elif args.action == 'logError':
                # The card pages report their JavaScript errors here so they
                # show up in Fusion's Text Commands log instead of vanishing.
                adsk.core.Application.get().log(
                    'Speed Holes tool-card page error: {}'.format(args.data)
                )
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
                _send_tool_scene(args.inputs)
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
        elif (
            input_id not in ('tool_preview', 'tool_selected_preview', 'close_tool_editor')
            and input_id not in _GROUP_IDS
        ):
            # Group expand/collapse and editor navigation are UI-only; they
            # must not mark the model preview stale.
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
            _generate_pattern_feature(context, staged_params, command.commandInputs)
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
            result = _generate_pattern_feature(context, params, command.commandInputs)
            user_settings.save_last_settings(_settings_from_inputs(command.commandInputs))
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
        global _preserved_selection_entities, _gallery_items
        if self.editing:
            _active_edit_feature = None
        _preview_result_valid = False
        _pattern_preview_requested = False
        _preserved_selection_entities = {}
        _gallery_items = None
        _clear_selection_graphics()
        _clear_origin_graphics()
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
    global _active_edit_feature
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
    _active_edit_feature = None
    _command_handlers.clear()
    _persistent_handlers.clear()
