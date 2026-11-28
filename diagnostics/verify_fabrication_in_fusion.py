"""Exercise the installed add-in engine in a disposable, unsaved Fusion document."""
import json
import math
import sys
from pathlib import Path

import adsk.core
import adsk.fusion


def run(context):
    app = adsk.core.Application.get()
    if app.userInterface.activeCommand != 'SelectCommand':
        raise RuntimeError('Finish the active modelling command before this diagnostic.')
    previous = app.activeDocument
    root_path = str(Path(__file__).resolve().parents[1])
    prefixes = ('lib', 'modifiers', 'commands')
    def local_module(name):
        return name.split('.')[0] in prefixes
    cached = {name: module for name, module in sys.modules.items() if local_module(name)}
    for name in cached:
        del sys.modules[name]
    sys.path.insert(0, root_path)
    doc = None
    try:
        from lib.preview_model import default_preview_params
        from modifiers.pattern_library import PatternLibraryModifier
        from modifiers.presets import PRESETS
        from commands import speed_holes_command as command
        doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        design = adsk.fusion.Design.cast(app.activeProduct)
        root = design.rootComponent
        sketch = root.sketches.add(root.xYConstructionPlane)
        p = adsk.core.Point3D.create
        sketch.sketchCurves.sketchLines.addTwoPointRectangle(p(-6,-4,0), p(6,4,0))
        features = root.features.extrudeFeatures
        base = features.addSimple(sketch.profiles.item(0), adsk.core.ValueInput.createByReal(.3),
                                  adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
        body = base.bodies.item(0)
        engine = PatternLibraryModifier()
        results = []
        tools = [preset.name for preset in PRESETS if 'fillet_radius' in preset.inputs]
        for name in tools + ['Round Hole Grid', 'Staggered Round Holes']:
            face = max(body.faces, key=lambda f: f.pointOnFace.z)
            context = {'root_component':root, 'face':face, 'faces':[face], 'body':body,
                       'target_bodies':[body], 'app':app, 'design':design}
            params = default_preview_params()
            params.update(modifier_name=name, cell_size=2.5, web_thickness=.6, cross_size=1.9,
                          hole_diameter=1., edge_margin=.35, tool_rotation=.05,
                          teardrop_length=2.0, hex_width=1.6, fillet_radius=.12,
                          allow_partial_cuts=True)
            if name == 'Round Hole Grid':
                context['bend_edges'] = [face.edges.item(0)]
                context['fasteners'] = [face.edges.item(0).startVertex]
                params.update(bend_clearance=.8, fastener_clearance=1.1, borderless=True)
            if name == 'Staggered Round Holes':
                body.convertToSheetMetal(face, design.librarySheetMetalRules.item(0))
                face = max(body.faces, key=lambda f: f.pointOnFace.z)
                context.update(face=face, faces=[face])
            engine.validate(context, params)
            before = body.volume
            count = engine.estimate_hole_count(context, params)
            result = engine.generate(context, params)
            stats = result['stats']
            removed = before-body.volume
            if result['feature'].healthState != adsk.fusion.FeatureHealthStates.HealthyFeatureHealthState:
                raise AssertionError(result['feature'].errorOrWarningMessage)
            if not count or not (removed > 0 and 0 < stats['open_percent'] <= 100):
                raise AssertionError((name, removed, stats))
            if name in tools and result['sketch'].sketchCurves.sketchArcs.count == 0:
                raise AssertionError(name+' lost its native fillets')
            if name != 'Staggered Round Holes':
                measured = removed/(96*.3)*100
                if abs(measured-stats['open_percent']) > .1:
                    raise AssertionError((name, 'volume vs open area', measured, stats))
            results.append((name, command._cut_summary(result, context)))
            if not result['feature'].deleteMe() or not result['sketch'].deleteMe():
                raise RuntimeError('Could not reset the disposable test design.')
        print(json.dumps(results))
    finally:
        try:
            if doc:
                doc.close(False)
            if previous and previous.isValid:
                previous.activate()
        finally:
            sys.path.remove(root_path)
            for name in list(sys.modules):
                if local_module(name):
                    del sys.modules[name]
            sys.modules.update(cached)
