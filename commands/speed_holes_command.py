"""Toolbar, creation, and custom-feature editing commands for Speed Holes."""

import json
import os
import traceback
from pathlib import Path
from functools import wraps

import adsk.core
import adsk.fusion

from lib.fusion_helpers import active_design, show_error
from lib import preview_model
from lib import user_settings
from lib import custom_tools, dxf_tools
from lib import updates
from speed_holes_loader import manifest_version, runtime_directory, version_number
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
UPDATE_COMMAND_ID = 'SpeedHoles_CheckForUpdates'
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
_edit_preview_active = False
_pattern_preview_requested = False
_preserved_selection_entities = {}
_gallery_items = None
_tool_editor_active = False
_custom_library_id = None  # Session-only: existing features never link to mutable library files.
_selection_graphics_group = None
_origin_graphics_group = None
_completed_settings = None
_operation_progress = None
_PREVIEW_STATUS_READY = 'Pattern preview not generated. Click Update Pattern Preview.'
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
    'pattern_faces',
    'additional_bodies',
    'pattern_origin',
    'alignment_edge',
    'cut_extent_face',
    'bend_edges',
    'fasteners',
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


class PatternCancelled(RuntimeError):
    pass


class OperationProgress:
    def __init__(self):
        self.dialog = None

    def update(self, message, value):
        if self.dialog is None:
            self.dialog = adsk.core.Application.get().userInterface.createProgressDialog()
            self.dialog.isCancelButtonShown = True
            self.dialog.show('Speed Holes', message, 0, 100, 0)
        self.dialog.message = message
        self.dialog.progressValue = value
        _pump_ui()
        if self.dialog.wasCancelled:
            raise PatternCancelled('Pattern operation cancelled.')

    def close(self):
        if self.dialog:
            self.dialog.hide()


def _with_progress(notify):
    @wraps(notify)
    def run(self, args):
        global _operation_progress
        if _operation_progress is not None:
            return  # doEvents must not start another geometry operation.
        operation = OperationProgress()
        _operation_progress = operation
        try:
            return notify(self, args)
        finally:
            try:
                operation.close()
            finally:
                _operation_progress = None
    return run


def _set_preview_status(inputs, message):
    status = _input(inputs, 'preview_status')
    if not status:
        return
    try:
        status.text = message
        status.isVisible = not _tool_editor_focused(inputs)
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


def _selected_entities(inputs, input_id):
    selection_input = _input(inputs, input_id)
    if not selection_input:
        return []
    return [
        selection_input.selection(index).entity
        for index in range(selection_input.selectionCount)
    ]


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
    face = adsk.fusion.BRepFace.cast(_selected_entity(inputs, 'pattern_faces'))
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
    if not adsk.fusion.BRepFace.cast(_selected_entity(inputs, 'pattern_faces')):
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
        for face_index, selected_face in enumerate(
            _selected_entities(inputs, 'pattern_faces')
        ):
            face = adsk.fusion.BRepFace.cast(selected_face)
            _add_face_selection_graphic(
                _selection_graphics_group,
                face,
                'face',
                'Speed Holes pattern face selection {}'.format(face_index + 1),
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
    face_input = _input(inputs, 'pattern_faces')
    for field, required in (_active_edit_feature or {}).get('repair_counts', {}).items():
        item = _input(inputs, field)
        if item.selectionCount < required:
            raise ValueError('Restore {} missing selection(s) in {} before rebuilding.'.format(
                required-item.selectionCount, item.name))
    if body_input.selectionCount != 1:
        raise ValueError('Select one solid body.')
    if face_input.selectionCount < 1:
        raise ValueError('Select one or more coplanar pattern faces.')

    body = adsk.fusion.BRepBody.cast(body_input.selection(0).entity)
    faces = [
        adsk.fusion.BRepFace.cast(face_input.selection(index).entity)
        for index in range(face_input.selectionCount)
    ]
    faces = [face for face in faces if face]
    face = faces[0] if faces else None
    if not body or not face:
        raise ValueError('The body or face selection is no longer valid.')
    if any(selected.body != body for selected in faces):
        raise ValueError('Pattern faces must belong to the selected main body.')
    base_plane = adsk.core.Plane.cast(face.geometry)
    if not base_plane:
        raise ValueError('All selected pattern faces must be planar.')
    base_normal = base_plane.normal.copy()
    base_normal.normalize()
    base_point = face.pointOnFace
    seen_face_tokens = set()
    for selected_face in faces:
        plane = adsk.core.Plane.cast(selected_face.geometry)
        if not plane:
            raise ValueError('All selected pattern faces must be planar.')
        normal = plane.normal.copy()
        normal.normalize()
        if abs(abs(base_normal.dotProduct(normal)) - 1.0) > 1.0e-5:
            raise ValueError('Selected pattern faces must lie on the same plane.')
        face_point = selected_face.pointOnFace
        plane_distance = (
            (face_point.x - base_point.x) * base_normal.x
            + (face_point.y - base_point.y) * base_normal.y
            + (face_point.z - base_point.z) * base_normal.z
        )
        if abs(plane_distance) > 1.0e-4:
            raise ValueError('Selected pattern faces must lie on the same plane.')
        if selected_face.entityToken not in seen_face_tokens:
            seen_face_tokens.add(selected_face.entityToken)
    faces = list({face.entityToken: face for face in faces}.values())
    face = faces[0]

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
        'bend_edges': _selected_entities(inputs, 'bend_edges'),
        'fasteners': _selected_entities(inputs, 'fasteners'),
        'selection_tokens': {field: [_entity_token(e) for e in _selected_entities(inputs, field)]
                             for field in ('body', 'additional_bodies', 'bend_edges', 'fasteners',
                                           'pattern_origin', 'alignment_edge', 'cut_extent_face')},
        'progress': _operation_progress.update if _operation_progress else (lambda *_: None),
        'app': adsk.core.Application.get(),
        'ui': adsk.core.Application.get().userInterface,
        'design': design,
        'root_component': design.rootComponent,
        'units_manager': design.unitsManager,
        'body': body,
        'target_bodies': target_bodies,
        'face': face,
        'faces': faces,
        'pattern_face_tokens': [face.entityToken for face in faces],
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
        if definition.kind == 'string':
            settings[definition.id] = item.value
        elif definition.kind == 'value':
            settings[definition.id] = item.expression
        elif definition.kind == 'bool':
            value = bool(item.value)
            settings[definition.id] = (not value) if definition.invert_persisted else value
        elif definition.kind == 'int_spinner':
            settings[definition.id] = (
                item.valueOne if definition.input_style == 'slider' else item.value
            )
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
        if definition.kind == 'string':
            item.value = str(value)
        elif definition.kind == 'value':
            item.expression = value
        elif definition.kind == 'bool':
            value = bool(value)
            item.value = (not value) if definition.invert_persisted else value
        elif definition.kind == 'int_spinner':
            if definition.input_style == 'slider':
                item.valueOne = int(value)
            else:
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
        'size': _face_size_score(face),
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


def _matching_face_for_signature(body, signature, used_tokens=(), tolerance=1.0e-5):
    if not body or not body.isValid or not signature:
        return None
    best_face = None
    best_score = None
    source_normal = signature['normal']
    source_point = signature['point']
    for index in range(body.faces.count):
        face = body.faces.item(index)
        if face.entityToken in used_tokens:
            continue
        plane = adsk.core.Plane.cast(face.geometry)
        if not plane:
            continue
        normal = _vector_tuple(plane.normal)
        if abs(abs(_dot(source_normal, normal)) - 1.0) > tolerance:
            continue
        center = _bounding_box_center(face.boundingBox)
        if _distance_to_plane(center, source_point, source_normal) > tolerance:
            continue
        center_distance = sum(
            (center[axis] - source_point[axis]) ** 2 for axis in range(3)
        )
        size_distance = abs(_face_size_score(face) - signature.get('size', 0.0))
        score = (center_distance, size_distance)
        if best_score is None or score < best_score:
            best_face = face
            best_score = score
    return best_face


def _refresh_context_faces(context, signatures):
    previous = context.get('faces', [context.get('face')])
    body = context.get('body')
    refreshed = []
    used_tokens = set()
    for index, signature in enumerate(signatures):
        candidate = previous[index] if index < len(previous) else None
        if not candidate or not candidate.isValid or candidate.entityToken in used_tokens:
            candidate = _matching_face_for_signature(body, signature, used_tokens)
        if not candidate:
            # Older saved features have one reference face and no face list.
            if len(signatures) == 1:
                candidate = _matching_planar_face(body, signature)
            if not candidate:
                raise RuntimeError(
                    'Fusion could not restore every selected pattern face after removing '
                    'the old pattern. Re-select the faces and create the pattern again.'
                )
        refreshed.append(candidate)
        used_tokens.add(candidate.entityToken)
    if not refreshed:
        raise RuntimeError('The pattern has no restorable selected faces.')
    context['faces'] = refreshed
    context['face'] = refreshed[0]
    context['pattern_face_tokens'] = [face.entityToken for face in refreshed]
    context['body'] = refreshed[0].body
    target_bodies = context.get('target_bodies', [])
    if target_bodies:
        target_bodies[0] = refreshed[0].body
    else:
        context['target_bodies'] = [refreshed[0].body]


def _native_metadata(context, inputs, result):
    face_tokens = context.get('pattern_face_tokens')
    if face_tokens is None:
        face_tokens = [
            _entity_token(face)
            for face in context.get('faces', [context.get('face')])
            if face
        ]
    return {
        'format_version': 4,
        'selection_tokens': context.get('selection_tokens', {}),
        'settings': _settings_from_inputs(inputs),
        'sketch_token': _entity_token(result['sketch']),
        'feature_token': _entity_token(result['feature']),
        'pattern_face_tokens': [token for token in face_tokens if token],
    }


def _finalize_native_feature(context, inputs, result):
    global _completed_settings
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
    _completed_settings = _settings_from_inputs(inputs)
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
    mode_inputs = _TOOL_SHAPE_INPUT_IDS | _PATTERN_INPUT_IDS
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
        values[definition.id] = read_input_from_def(inputs, definition, item=item)
        if definition.kind == 'value':
            expressions[definition.id] = item.expression
    return values, expressions


def _send_tool_scene(inputs):
    """Send the live cutting-tool scene to the compact card and editor."""
    values, expressions = _tool_preview_values(inputs)
    name = values['modifier_name']
    scene = preview_model.build_scene(preset_for(name), values, expressions)
    gap = scene.get('min_web')
    web_status = _input(inputs, 'tool_web')
    if web_status:
        web_status.isVisible = gap is not None
        if gap is not None:
            web_status.text = 'Tool preview minimum web: {:.2f} mm'.format(10*gap)
            preset = preset_for(name)
            if ('web_thickness' in preset.relevant_input_ids(values.get)
                    and gap + 1e-6 < values['web_thickness']):
                web_status.text += ' (below the web setting)'
    payload = json.dumps(
        {
            'name': name,
            'libraryId': _custom_library_id,
            'displayName': values.get('custom_name', name) if name == 'Custom DXF' else name,
            'mode': 'editor' if _tool_editor_focused(inputs) else 'main',
            'scene': scene,
        }
    )
    for input_id in ('tool_preview', 'tool_editor_preview'):
        browser = _input(inputs, input_id)
        if browser:
            try:
                browser.sendInfoToHTML('updateTool', payload)
            except Exception:
                adsk.core.Application.get().log(
                    'Speed Holes could not update {}:\n{}'.format(
                        input_id, traceback.format_exc()
                    )
                )


def _send_gallery(inputs):
    """Send the preset gallery (default-value thumbnails, built once)."""
    global _gallery_items
    if _gallery_items is None:
        _gallery_items = preview_model.build_gallery()
    modifier = _input(inputs, 'modifier').selectedItem
    payload = json.dumps(
        {
            'selected': modifier.name if modifier else _modifier.name,
            'items': _gallery_items,
        }
    )
    for input_id in ('tool_preview', 'tool_editor_preview'):
        browser = _input(inputs, input_id)
        if browser:
            try:
                browser.sendInfoToHTML('updateGallery', payload)
            except Exception:
                adsk.core.Application.get().log(
                    'Speed Holes could not update {}:\n{}'.format(
                        input_id, traceback.format_exc()
                    )
                )


def _send_custom_library(inputs, message=''):
    browser = _input(inputs, 'tool_editor_preview')
    if browser:
        try:
            browser.sendInfoToHTML('customLibrary', json.dumps({
                'items': [{'id': item['id'], 'name': item['name']} for item in custom_tools.list_tools()],
                'message': message,
                'selectedId': _custom_library_id,
            }))
        except Exception:
            # A hidden page may not have loaded yet. Its ready event retries;
            # library delivery must never prevent the editor's Done control.
            adsk.core.Application.get().log('Speed Holes custom library display failed:\n' + traceback.format_exc())


def _custom_tool_action(inputs, action, data):
    global _operation_progress, _custom_library_id
    if _operation_progress is not None:
        return
    if action in ('updateCustomTool', 'removeCustomTool', 'replaceCustomDXF'):
        tool_id = json.loads(data or '{}').get('id')
        if not _custom_library_id or tool_id != _custom_library_id:
            raise ValueError('Load the saved tool you want to change first.')
        custom_tools.load_tool(tool_id)
    if action in ('importDXF', 'replaceCustomDXF'):
        ui = adsk.core.Application.get().userInterface
        dialog = ui.createFileDialog()
        dialog.title = 'Choose a closed 2D DXF cutting tool'
        dialog.filter = 'DXF files (*.dxf)'
        if dialog.showOpen() != adsk.core.DialogResults.DialogOK:
            return
        operation = OperationProgress()
        _operation_progress = operation
        try:
            geometry = dxf_tools.read_dxf(dialog.filename, operation.update)
        finally:
            operation.close()
            _operation_progress = None
        # Replace only after a successful parse; failed imports keep the old tool.
        _input(inputs, 'custom_geometry').value = json.dumps(geometry)
        if action == 'importDXF':
            _custom_library_id = None
            _input(inputs, 'custom_name').value = Path(dialog.filename).stem
            _input(inputs, 'custom_width').value = geometry['width']
        _select_modifier(inputs, 'Custom DXF')
        message = 'Imported {} closed contours. Lines, arcs and circles remain native geometry.'.format(len(geometry['loops']))
        if geometry['unitless']:
            message += ' DXF has no units; assumed mm. Check Tool width.'
        if action == 'replaceCustomDXF':
            message += ' Name, width and spacing retained. Click Update saved tool to store the replacement.'
        _send_custom_library(inputs, message)
    elif action in ('saveCustomTool', 'updateCustomTool'):
        values = _settings_from_inputs(inputs)
        if values['modifier_name'] != 'Custom DXF':
            raise ValueError('Import or load a custom DXF tool before saving.')
        params, _ = _tool_preview_values(inputs)
        preset_for('Custom DXF').validate(params)
        saved = {key: value for key, value in values.items()
                 if key.startswith('custom_') or key in ('tool_rotation', 'rotation')}
        if action == 'updateCustomTool':
            tool = custom_tools.update_tool(_custom_library_id, values['custom_name'], saved)
            message = 'Updated ' + tool['name'] + '. Existing patterns are unchanged.'
        else:
            tool = custom_tools.save_tool(values['custom_name'], saved)
            _custom_library_id = tool['id']
            message = 'Added ' + tool['name'] + ' to the library.'
        _send_tool_scene(inputs)
        _send_custom_library(inputs, message)
    elif action == 'loadCustomTool':
        tool_id = json.loads(data or '{}').get('id')
        tool = custom_tools.load_tool(tool_id)
        # Preserve face, borders and cut settings when changing tools.
        for definition in ALL_INPUT_DEFS:
            if not (definition.id.startswith('custom_') or definition.id in ('tool_rotation', 'rotation')):
                continue
            if definition.id not in tool['settings']:
                continue
            item = _input(inputs, definition.id)
            value = tool['settings'][definition.id]
            if definition.kind == 'value':
                item.expression = value
            elif definition.kind in ('string', 'bool'):
                item.value = value
        _input(inputs, 'custom_name').value = tool['name']
        _custom_library_id = tool_id
        _select_modifier(inputs, 'Custom DXF')
        _send_custom_library(inputs, 'Loaded ' + tool['name'] + '. Edit its name or dimensions below, then Update saved tool or Save as new.')
    elif action == 'removeCustomTool':
        custom_tools.remove_tool(_custom_library_id)
        _custom_library_id = None
        _send_tool_scene(inputs)
        _send_custom_library(inputs, 'Removed from the library. The current tool and existing patterns are still usable.')
    elif action == 'refreshCustomLibrary':
        if _custom_library_id and not any(item['id'] == _custom_library_id for item in custom_tools.list_tools()):
            _custom_library_id = None
        _send_tool_scene(inputs)
        _send_custom_library(inputs, 'Library refreshed.')


def _tool_editor_focused(inputs):
    return _tool_editor_active


def _select_modifier(inputs, name):
    global _preview_result_valid, _edit_preview_active, _pattern_preview_requested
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
    _preview_result_valid = False
    _edit_preview_active = False
    _pattern_preview_requested = False
    _update_tool_input_visibility(inputs, _tool_editor_focused(inputs))
    _send_tool_scene(inputs)


def _set_tool_editor_focus(inputs, focused):
    global _tool_editor_active
    _tool_editor_active = bool(focused)
    if focused:
        _capture_selection_inputs(inputs)
    main_browser = _input(inputs, 'tool_preview')
    editor_browser = _input(inputs, 'tool_editor_preview')
    if main_browser:
        main_browser.isVisible = not focused
    if editor_browser:
        editor_browser.isVisible = focused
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
        modifier.isVisible = not focused
    tool_group = _input(inputs, 'group_tool')
    if tool_group:
        # CommandInput.name is read-only. Assigning it aborts editor setup
        # before the HTML receives its mode, gallery and live scene.
        if focused:
            tool_group.isExpanded = True
    for input_id in ('preview', 'update_pattern_preview', 'preview_status'):
        item = _input(inputs, input_id)
        if item:
            item.isVisible = not focused and not (input_id == 'preview' and _active_edit_feature)
    validation = _input(inputs, 'validation_status')
    if validation:
        validation.isVisible = not focused and bool(validation.text)
    if focused:
        _update_tool_input_visibility(inputs, True)
        _clear_selection_graphics()
        # Re-send the gallery in case the hidden editor page loaded before its
        # HTML event handler was attached.
        _send_gallery(inputs)
        _send_custom_library(inputs)
    else:
        _update_tool_input_visibility(inputs, False)
        _sync_border_inputs(inputs)
        _restore_selection_inputs(inputs)
        _update_selection_graphics(inputs)
    _send_tool_scene(inputs)


def _sync_border_inputs(inputs):
    borderless = not bool(_input(inputs, 'borderless').value)
    internal_borders = bool(_input(inputs, 'internal_borders').value)
    to_selected_face = _input(inputs, 'cut_depth').selectedItem.name == 'To selected face'
    _input(inputs, 'edge_margin').isVisible = not borderless
    _input(inputs, 'internal_borders').isEnabled = not borderless
    _input(inputs, 'internal_border_margin').isVisible = (
        not borderless and internal_borders
    )
    for field, clearance in (('bend_edges', 'bend_clearance'), ('fasteners', 'fastener_clearance')):
        _input(inputs, clearance).isVisible = bool(_selected_entities(inputs, field))
    fill_threshold = _input(inputs, 'fill_small_holes')
    fill_threshold.isVisible = not borderless
    # Keep the percentage control visible and interactive before the user
    # enables partial cuts so its purpose and current value are discoverable.
    # The value only affects placement when Allow partial cuts is checked.
    fill_threshold.isEnabled = not borderless
    _input(inputs, 'cut_extent_face').isVisible = to_selected_face
    boundary_help = _input(inputs, 'boundary_help')
    if boundary_help:
        boundary_help.isVisible = not borderless and internal_borders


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


def _add_group(inputs, group_id, title, expanded=True):
    group = inputs.addGroupCommandInput(group_id, title)
    group.isExpanded = expanded
    try:
        group.isEnabledCheckBoxDisplayed = False
    except Exception:
        pass
    return group


def _add_command_inputs(command, settings=None, editing=False):
    global _completed_settings, _preview_result_valid, _pattern_preview_requested, _edit_preview_active
    global _custom_library_id
    _custom_library_id = None
    _edit_preview_active = False
    _completed_settings = None
    _preview_result_valid = False
    _pattern_preview_requested = False
    inputs = command.commandInputs
    selection_group = _add_group(inputs, 'group_selection', 'Selection', True)
    groups = {'selection': selection_group.children}

    body = groups['selection'].addSelectionInput('body', 'Body', 'Select a solid body')
    body.addSelectionFilter('SolidBodies')
    body.setSelectionLimits(1, 1)
    body.tooltip = 'Blue overlay: the body that will be cut.'
    body.tooltipDescription = (
        'Select the main solid body. Additional bodies use the same blue overlay.'
    )

    face = groups['selection'].addSelectionInput(
        'pattern_faces',
        'Pattern faces',
        'Select one or more coplanar planar faces on the body',
    )
    face.addSelectionFilter('PlanarFaces')
    face.setSelectionLimits(1, 0)
    face.tooltip = 'Green overlay: the coplanar faces where the pattern is laid out.'
    face.tooltipDescription = (
        'Select adjacent or separate faces that lie on the same plane. The pattern '
        'boundary is the combined outline of the selected faces.'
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
        'modifier', 'Preset', adsk.core.DropDownStyles.TextListDropDownStyle
    )
    selected_modifier = (settings or {}).get('modifier_name', _modifier.name)
    if selected_modifier not in _modifier.names:
        selected_modifier = _modifier.name
    for modifier_name in _modifier.names:
        modifier_input.listItems.add(
            modifier_name, modifier_name == selected_modifier, ''
        )
    modifier_input.isVisible = True
    # Fusion fixes a BrowserCommandInput's practical viewport to the height it
    # was created with. Allocate a real editor viewport instead of trying to
    # resize the compact card after the command is open.
    inputs.addBrowserCommandInput(
        'tool_preview', '', _tool_editor_html(), 216, 176
    )
    editor_preview = inputs.addBrowserCommandInput(
        'tool_editor_preview', '', _tool_editor_html(), 216, 420
    )
    editor_preview.isFullWidth = True
    editor_preview.isVisible = False

    tool_group = _add_group(inputs, 'group_tool', 'Cutting Tool', True)
    placement_group = _add_group(inputs, 'group_placement', 'Placement', False)
    borders_group = _add_group(inputs, 'group_borders', 'Borders & Partial Cuts', True)
    output_group = _add_group(inputs, 'group_output', 'Cut Depth', False)
    groups.update({
        'tool': tool_group.children,
        'placement': placement_group.children,
        'border': borders_group.children,
        'output': output_group.children,
    })

    _modifier.create_inputs(inputs, groups)
    groups['tool'].addTextBoxCommandInput('tool_web', '', '', 1, True).isVisible = False

    for field, label, prompt, filters in (
        ('bend_edges', 'Bend keep-out edges', 'Select straight edges on the pattern plane',
         ('LinearEdges',)),
        ('fasteners', 'Fastener keep-outs', 'Select hole rims or centre points on the pattern plane',
         ('CircularEdges', 'Vertices', 'SketchPoints', 'ConstructionPoints')),
    ):
        selection = groups['border'].addSelectionInput(field, label, prompt)
        for selection_filter in filters:
            selection.addSelectionFilter(selection_filter)
        selection.setSelectionLimits(0, 0)
    boundary_help = groups['border'].addTextBoxCommandInput(
        'boundary_help',
        '',
        'Internal offsets follow holes in the selected faces. Overlapping offsets are merged.',
        2,
        True,
    )
    boundary_help.tooltip = (
        'Bend clearance is measured from the selected edge. Fastener clearance starts '
        'at the selected rim or centre point. Both apply in borderless mode.'
    )

    cut_extent_face = groups['output'].addSelectionInput(
        'cut_extent_face',
        'Cut extent face',
        'Select the face where the cut should stop',
    )
    cut_extent_face.addSelectionFilter('PlanarFaces')
    cut_extent_face.setSelectionLimits(0, 1)
    cut_extent_face.tooltip = 'Red overlay: the face where To selected face cuts stop.'

    inputs.addBoolValueInput('preview', 'Auto pattern preview', True, '', False)
    update_button = inputs.addBoolValueInput(
        'update_pattern_preview', '', False, '', False
    )
    update_button.text = 'Update Pattern Preview'
    inputs.addTextBoxCommandInput(
        'preview_status',
        '',
        _PREVIEW_STATUS_READY,
        3,
        True,
    )

    inputs.addTextBoxCommandInput('validation_status', '', '', 2, True)

    if settings:
        _apply_settings_to_inputs(inputs, settings)

    _update_tool_input_visibility(inputs, False)
    _sync_border_inputs(inputs)
    if editing:
        preview = _input(inputs, 'preview')
        preview.value = False
        preview.isVisible = False
        update_button.text = 'Preview Edited Openings'
        groups['output'].addTextBoxCommandInput(
            'edit_note',
            '',
            'Preview shows opening outlines before clipping. OK rebuilds the cut.',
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


def _cut_summary(result, context):
    parts = ['{} opening profiles'.format(result['hole_count'])]
    stats = result.get('stats')
    if stats:
        parts.append('{:.1f}% open on selected faces'.format(stats['open_percent']))
        if stats['min_web'] is not None:
            parts.append('min web {:.2f} mm'.format(10*stats['min_web']))
        if 'wall_thickness' in context:
            parts.append('wall {:.2f} mm'.format(10*context['wall_thickness']))
    return ' | '.join(parts)


def _confirm_pattern_size(context, count):
    # The user requested unrestricted previews and generation, with progress/cancel.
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


def _sketch_reference_face(design, sketch):
    """Read a legacy sketch's support at its creation point, then restore history.

    Current saved patterns use face tokens and do not need this fallback.
    Do not return the rolled-back face wrapper: later features may replace it.
    """
    timeline = design.timeline
    marker = timeline.markerPosition
    item = sketch.timelineObject
    group = item.parentGroup if item else None
    collapsed = group.isCollapsed if group else False
    face_token = body_token = signature = None
    try:
        if group and collapsed:
            group.isCollapsed = False
        if item and not item.rollTo(True):
            raise RuntimeError('Fusion could not roll back to the pattern sketch.')
        face = adsk.fusion.BRepFace.cast(sketch.referencePlane)
        if face:
            face_token = _entity_token(face)
            body_token = _entity_token(face.body)
            signature = _face_plane_signature(face)
    finally:
        try:
            timeline.markerPosition = marker
        finally:
            if group and group.isValid:
                group.isCollapsed = collapsed
    face = adsk.fusion.BRepFace.cast(_resolve_token(design, face_token))
    if face:
        return face
    body = adsk.fusion.BRepBody.cast(_resolve_token(design, body_token))
    return _matching_face_for_signature(body, signature)


def _edit_target_entities(target):
    design = active_design()
    metadata = target['metadata']
    fields = dict(metadata.get('selection_tokens', {}))
    fields['pattern_faces'] = metadata.get('pattern_face_tokens', [])
    fields.setdefault('additional_bodies', metadata.get('additional_body_tokens', []))
    for field, key in (('pattern_origin', 'origin_token'), ('alignment_edge', 'alignment_token'),
                       ('cut_extent_face', 'cut_extent_face_token')):
        fields.setdefault(field, [metadata[key]] if metadata.get(key) else [])
    entities = {}
    required = {}
    for field, tokens in fields.items():
        if not tokens:
            continue
        restored = [_resolve_selection_token(design, token) for token in tokens]
        available = [e for e in restored if e is not None]
        if len(available) < len(tokens):
            required[field] = len(tokens)
        if available:
            entities[field] = available
    if not fields['pattern_faces']:
        try:
            face = _sketch_reference_face(design, target['sketch'])
        except RuntimeError:
            face = None
        if face:
            entities['pattern_faces'] = [face]
        else:
            required['pattern_faces'] = 1
    if 'body' not in entities and entities.get('pattern_faces'):
        entities['body'] = entities['pattern_faces'][0].body
    target['repair_counts'] = required
    return entities


def _resolve_selection_token(design, token):
    # A split can map a single saved face to several current faces.
    try:
        found = design.findEntityByToken(token) if token else []
    except RuntimeError:
        return None
    return found[0] if found and len(found) == 1 else None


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
        if self.entities is None:
            return
        inputs = args.command.commandInputs
        for dependency_id, input_id in (
            ('body', 'body'),
            ('pattern_faces', 'pattern_faces'),
            ('additional_bodies', 'additional_bodies'),
            ('bend_edges', 'bend_edges'),
            ('fasteners', 'fasteners'),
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
        self.entities = None
        _capture_selection_inputs(inputs)
        _sync_border_inputs(inputs)
        _update_selection_graphics(inputs)


class ToolCardHTMLHandler(adsk.core.HTMLEventHandler):
    def __init__(self, inputs):
        super().__init__()
        self.inputs = inputs

    def notify(self, args):
        try:
            if args.action in ('importDXF', 'saveCustomTool', 'loadCustomTool', 'updateCustomTool',
                               'removeCustomTool', 'replaceCustomDXF', 'refreshCustomLibrary'):
                try:
                    _custom_tool_action(self.inputs, args.action, args.data)
                except (ValueError, OSError, PatternCancelled) as error:
                    _send_custom_library(self.inputs, str(error))
            elif args.action == 'openToolEditor':
                _set_tool_editor_focus(self.inputs, True)
            elif args.action == 'closeToolEditor':
                _set_tool_editor_focus(self.inputs, False)
            elif args.action == 'selectModifier':
                data = json.loads(args.data or '{}')
                _select_modifier(self.inputs, data.get('name', ''))
            elif args.action == 'ready':
                _send_gallery(self.inputs)
                _send_tool_scene(self.inputs)
                _send_custom_library(self.inputs)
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
        if _preview_result_valid or _edit_preview_active:
            try:
                params = _modifier.read_inputs(args.inputs)
                _modifier.validate({}, params)
                args.areInputsValid = True
                status = _input(args.inputs, 'validation_status')
                if status:
                    status.isVisible = False
                return
            except Exception:
                pass
        valid, message = _validate(args.inputs)
        status = _input(args.inputs, 'validation_status')
        if status:
            status.text = message
            status.isVisible = not valid and not _tool_editor_focused(args.inputs)
        args.areInputsValid = valid


class InputChangedHandler(adsk.core.InputChangedEventHandler):
    def notify(self, args):
        global _preview_result_valid, _pattern_preview_requested, _edit_preview_active
        if _operation_progress is not None:
            return
        # A grouped control can supply its local collection. Resolve the
        # owning command so the browser and controls in other groups are found.
        inputs = args.input.commandInputs.command.commandInputs
        input_id = args.input.id
        if input_id in _GROUP_IDS or input_id in ('tool_preview', 'tool_editor_preview', 'preview_status', 'validation_status', 'tool_web'):
            return
        _preview_result_valid = False
        _edit_preview_active = False
        if _tool_editor_focused(inputs):
            _pattern_preview_requested = False
            if input_id in ('modifier', 'gradient_spacing'):
                _update_tool_input_visibility(inputs, True)
            if input_id == 'modifier' or input_id in _modifier.tool_input_ids:
                _send_tool_scene(inputs)
            # No model selection or origin overlays while the editor is open.
            return
        if input_id == 'pattern_faces':
            body_input = _input(inputs, 'body')
            if body_input.selectionCount == 0 and args.input.selectionCount:
                body_input.addSelection(args.input.selection(0).entity.body)
        if input_id in _SELECTION_INPUT_IDS:
            _capture_selection_inputs(inputs, clear_empty=bool(args.input.isVisible))
            _update_selection_graphics(inputs)
        if input_id in ('origin_offset_x', 'origin_offset_y', 'cell_size'):
            _update_origin_graphics(inputs)
        if input_id == 'modifier':
            _update_tool_input_visibility(inputs, _tool_editor_focused(inputs))
        if input_id == 'gradient_spacing':
            _update_tool_input_visibility(inputs, _tool_editor_focused(inputs))
        if input_id == 'modifier' or input_id in _modifier.tool_input_ids:
            try:
                _send_tool_scene(inputs)
            except Exception:
                adsk.core.Application.get().log(
                    'Speed Holes tool preview failed:\n{}'.format(traceback.format_exc())
                )

        if input_id == 'update_pattern_preview':
            _pattern_preview_requested = True
            _set_preview_status(inputs, 'Updating full pattern preview...')
        elif input_id == 'preview':
            _pattern_preview_requested = False
            _set_preview_status(inputs, _PREVIEW_STATUS_READY)
        elif (
            input_id not in ('tool_preview', 'tool_editor_preview')
            and input_id not in _GROUP_IDS
        ):
            # Group expand/collapse and editor navigation are UI-only; they
            # must not mark the model preview stale.
            _pattern_preview_requested = False
            _set_preview_status(inputs, 'Pattern preview out of date. Click Update Pattern Preview.')

        if args.input.id in (
            'bend_edges', 'fasteners', 'borderless',
            'internal_borders',
            'allow_partial_cuts',
            'cut_depth',
        ):
            _sync_border_inputs(inputs)
            if args.input.id == 'cut_depth':
                _update_selection_graphics(inputs)


class PreviewHandler(adsk.core.CommandEventHandler):
    @_with_progress
    def notify(self, args):
        global _preview_result_valid, _pattern_preview_requested
        command = args.command
        try:
            _preview_result_valid = False
            if _tool_editor_focused(command.commandInputs):
                args.isValidResult = False
                return
            auto_preview = _input(command.commandInputs, 'preview').value
            if not auto_preview and not _pattern_preview_requested:
                args.isValidResult = False
                return
            context = _read_context(command.commandInputs)
            params = _modifier.read_inputs(command.commandInputs)
            _modifier.validate(context, params)
            manual_preview = _pattern_preview_requested
            include_partial_boundaries = True
            _pattern_preview_requested = False
            staged_params = _preview_params(params, include_partial_boundaries)
            if include_partial_boundaries:
                _set_preview_status(
                    command.commandInputs,
                    'Updating openings and boundary cuts...',
                )
            else:
                _set_preview_status(command.commandInputs, 'Previewing complete openings...')
            count = _modifier.estimate_hole_count(context, staged_params)
            complexity = context['pattern_plan']['complexity']
            blocked = _modifier.preview_block_reason(count, complexity, manual_preview)
            if blocked:
                _set_preview_status(
                    command.commandInputs,
                    blocked,
                )
                args.isValidResult = False
                return
            result = _generate_pattern_feature(context, staged_params, command.commandInputs)
            _update_origin_graphics(command.commandInputs)
            if include_partial_boundaries:
                # The preview contains the complete custom feature, so Fusion can keep it
                # as the final result if the user clicks OK without changing an input.
                args.isValidResult = True
                _preview_result_valid = True
                _set_preview_status(command.commandInputs, _cut_summary(result, context))
            else:
                # The fast partial-cut preview deliberately omits boundary clips, so
                # Fusion must execute the real single-operation cut if the user clicks OK.
                args.isValidResult = False
                _preview_result_valid = False
                _set_preview_status(command.commandInputs, _PREVIEW_STATUS_QUICK)
            _pattern_preview_requested = False
        except Exception as error:
            _preview_result_valid = False
            _pattern_preview_requested = False
            args.isValidResult = False
            _set_preview_status(command.commandInputs, 'Preview: {}'.format(error))
            adsk.core.Application.get().log(
                'Speed Holes preview failed:\n{}'.format(traceback.format_exc())
            )


class ExecuteHandler(adsk.core.CommandEventHandler):
    @_with_progress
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
            context['app'].log(
                'Speed Holes created {} {} openings.'.format(
                    result['hole_count'], params['modifier_name']
                )
            )
            context['app'].log(_cut_summary(result, context))
            _set_preview_status(command.commandInputs, _cut_summary(result, context))
        except Exception as error:
            args.executeFailed = True
            args.executeFailedMessage = str(error)
            _set_preview_status(command.commandInputs, 'Final cut failed.')
            if not isinstance(error, PatternCancelled):
                show_error('Speed Holes could not create the pattern.', traceback.format_exc())


def _remove_edit_geometry(context):
    target = _active_edit_feature
    if not target:
        raise RuntimeError('The original Speed Holes pattern is unavailable.')
    # Re-resolve after preview rollback: cached API wrappers can be invalid.
    entity = _resolve_token(context['design'], target['metadata']['feature_token'])
    edit_target = _native_target(entity, context['design']) if entity else None
    if not edit_target:
        raise RuntimeError('The original Speed Holes pattern could not be restored.')
    sketch = edit_target['sketch']
    feature = edit_target['feature']
    if not sketch.isValid or not feature.isValid:
        raise RuntimeError('The original Speed Holes geometry is no longer valid.')
    group = edit_target.get('group')
    if group and group.isValid and not group.deleteMe(False):
        raise RuntimeError('Fusion could not open the Speed Holes timeline group.')
    face_signatures = [
        _face_plane_signature(face)
        for face in context.get('faces', [context['face']])
    ]
    feature.timelineObject.rollTo(False)
    if not feature.deleteMe() or not sketch.deleteMe():
        raise RuntimeError('Fusion could not remove the previous pattern geometry.')
    _refresh_context_faces(context, face_signatures)
    for field, key in (('additional_bodies', 'target_bodies'), ('bend_edges', 'bend_edges'),
                       ('fasteners', 'fasteners'), ('pattern_origin', 'origin_entity'),
                       ('alignment_edge', 'alignment_edge'), ('cut_extent_face', 'cut_extent_face')):
        tokens = context['selection_tokens'].get(field, [])
        if not tokens:
            continue
        restored = [_resolve_selection_token(context['design'], token) for token in tokens]
        if not all(restored):
            raise ValueError('A reference in {} disappears when the old cut is removed. '
                             'Select geometry upstream of the pattern.'.format(field.replace('_', ' ')))
        if field == 'additional_bodies':
            context[key] = [context['body'], *restored]
        elif field in ('bend_edges', 'fasteners'):
            context[key] = restored
        else:
            context[key] = restored[0]
    context.pop('pattern_plan', None)  # Old topology no longer describes the restored face.


class EditPreviewHandler(adsk.core.CommandEventHandler):
    @_with_progress
    def notify(self, args):
        global _pattern_preview_requested, _edit_preview_active
        _edit_preview_active = False
        args.isValidResult = False  # Always rebuild the actual cut on OK.
        if _tool_editor_focused(args.command.commandInputs):
            return
        if not _pattern_preview_requested:
            return
        _pattern_preview_requested = False
        inputs = args.command.commandInputs
        try:
            context = _read_context(inputs)
            params = _modifier.read_inputs(inputs)
            _modifier.validate(context, params)
            _remove_edit_geometry(context)
            count = _modifier.estimate_hole_count(context, params, outline_only=True)
            blocked = _modifier.preview_block_reason(count, context['pattern_plan']['complexity'], True)
            if blocked:
                raise ValueError(blocked)
            _modifier.generate(context, params, outline_only=True)
            _edit_preview_active = True
            _set_preview_status(inputs, 'Edit preview: {} opening outlines; boundary clipping occurs on OK.'.format(count))
        except Exception as error:
            _set_preview_status(inputs, 'Edit preview: {}'.format(error))
            adsk.core.Application.get().log('Speed Holes edit preview: ' + traceback.format_exc())


class EditExecuteHandler(adsk.core.CommandEventHandler):
    @_with_progress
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
            _remove_edit_geometry(context)
            count = _modifier.estimate_hole_count(context, params)
            if not _confirm_pattern_size(context, count):
                raise PatternCancelled('Speed Holes editing was cancelled.')
            result = _modifier.generate(context, params)
            _finalize_native_feature(context, command.commandInputs, result)
            context['app'].log(_cut_summary(result, context))
            _set_preview_status(command.commandInputs, _cut_summary(result, context))
        except Exception as error:
            args.executeFailed = True
            args.executeFailedMessage = str(error)
            _set_preview_status(command.commandInputs, 'Rebuild failed.')
            if not isinstance(error, PatternCancelled):
                show_error('Speed Holes could not edit the pattern.', traceback.format_exc())


class DestroyHandler(adsk.core.CommandEventHandler):
    def __init__(self, editing=False):
        super().__init__()
        self.editing = editing

    def notify(self, args):
        global _active_edit_feature, _preview_result_valid, _pattern_preview_requested
        global _preserved_selection_entities, _gallery_items, _tool_editor_active, _completed_settings, _edit_preview_active, _custom_library_id
        _edit_preview_active = False
        if (args.terminationReason == adsk.core.CommandTerminationReason.CompletedTerminationReason
                and _completed_settings is not None):
            user_settings.save_last_settings(_completed_settings)
        _completed_settings = None
        if self.editing:
            _active_edit_feature = None
        _preview_result_valid = False
        _pattern_preview_requested = False
        _preserved_selection_entities = {}
        _gallery_items = None
        _tool_editor_active = False
        _custom_library_id = None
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
    activate_handler = CommandActivateHandler()
    command.activate.add(activate_handler)
    _command_handlers.append(activate_handler)
    if editing:
        pairs.extend([(command.execute, EditExecuteHandler()),
                      (command.executePreview, EditPreviewHandler())])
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


class CommandActivateHandler(adsk.core.CommandEventHandler):
    def notify(self, args):
        # The browser can finish loading before its HTML handler attaches.
        # Sending on activation closes that startup race; the page also asks
        # for its current scene from its ready callback.
        inputs = args.command.commandInputs
        _send_tool_scene(inputs)


class UpdateExecuteHandler(adsk.core.CommandEventHandler):
    def __init__(self, installation):
        super().__init__()
        self.installation = installation

    def notify(self, args):
        ui = adsk.core.Application.get().userInterface
        title = 'Speed Holes Updates'
        try:
            if (self.installation / '.git').exists():
                ui.messageBox('This copy of Speed Holes is managed by Git. Use Git to update this checkout.', title)
                return
            running = manifest_version(Path(__file__).resolve().parents[1])
            installed = manifest_version(runtime_directory(self.installation))
            latest, digest = updates.latest_release()
            if version_number(latest) <= version_number(installed):
                if installed != running:
                    message = f'Version {installed} is ready. Restart Fusion to use it.'
                else:
                    message = f'Speed Holes {running} is up to date.'
                ui.messageBox(message, title)
                return
            answer = ui.messageBox(
                f'You are running Speed Holes {running}. Download version {latest} for the next Fusion start?',
                title, adsk.core.MessageBoxButtonTypes.YesNoButtonType,
            )
            if answer == adsk.core.DialogResults.DialogYes:
                updates.stage_release(self.installation, latest, digest)
                ui.messageBox(f'Version {latest} is ready. Save your work and restart Fusion to use it.', title)
        except Exception as error:
            adsk.core.Application.get().log('Speed Holes update failed:\n' + traceback.format_exc())
            ui.messageBox(f'Speed Holes could not complete the update.\n\n{error}', title)


class UpdateCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def __init__(self, installation):
        super().__init__()
        self.execute_handler = UpdateExecuteHandler(installation)

    def notify(self, args):
        args.command.execute.add(self.execute_handler)


def start(installation=None):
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

    update_definition = command_definitions.itemById(UPDATE_COMMAND_ID)
    if not update_definition:
        update_definition = command_definitions.addButtonDefinition(
            UPDATE_COMMAND_ID, 'Check for Speed Holes Updates',
            'Check GitHub for a new Speed Holes release.', _resource_dir(),
        )
    update_created = UpdateCreatedHandler(Path(installation or Path(__file__).resolve().parents[1]))
    update_definition.commandCreated.add(update_created)
    _persistent_handlers.append(update_created)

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
    if not panel.controls.itemById(UPDATE_COMMAND_ID):
        panel.controls.addCommand(update_definition)


def stop():
    global _active_edit_feature
    ui = adsk.core.Application.get().userInterface
    workspace = ui.workspaces.itemById(WORKSPACE_ID)
    if workspace:
        panel = workspace.toolbarPanels.itemById(PANEL_ID)
        if panel:
            for command_id in (COMMAND_ID, EDIT_COMMAND_ID, UPDATE_COMMAND_ID):
                control = panel.controls.itemById(command_id)
                if control:
                    control.deleteMe()
    for command_id in (COMMAND_ID, EDIT_COMMAND_ID, UPDATE_COMMAND_ID):
        command_definition = ui.commandDefinitions.itemById(command_id)
        if command_definition:
            command_definition.deleteMe()
    _active_edit_feature = None
    _command_handlers.clear()
    _persistent_handlers.clear()
