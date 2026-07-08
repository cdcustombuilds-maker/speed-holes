# Speed Holes

Speed Holes is a Fusion 360 Python add-in that creates editable perforation and
mesh patterns in sheet-like solid bodies. It generates native sketch geometry and
one extrude-cut feature, with no STL or mesh operations.

## Install

1. Keep this entire `Speed Holes` directory together.
2. In Fusion, open **Utilities > Add-Ins > Scripts and Add-Ins**.
3. Open the **Add-Ins** tab, click the green **+**, and select this directory.
4. Select **Speed Holes**, optionally enable **Run on Startup**, then click **Run**.

The **Speed Holes** button appears in the Design workspace's Add-Ins panel. If an
older script copy was previously registered, remove it and add this folder again
so Fusion reads the updated `type: addin` manifest.

## Use

The dialog is organized into five sections:

1. **Selection** — pick the solid body, the planar pattern face, and any
   additional bodies that should participate in the same cut.
2. **Cutting Tool** — the live tool card. Click the card to enter the focused
   tool editor: a gallery of all presets grouped by category, with only the
   controls relevant to the selected preset visible. The card updates on every
   keystroke, shows dimension callouts for the key sizes, and turns red with an
   inline message when a value is invalid. Click **Done** to return.
3. **Placement** — optional origin point, alignment edge, X/Y origin offsets,
   and the pattern angle. Rotation is measured from the alignment edge when one
   is supplied.
4. **Borders & Partial Cuts** — external border margin, internal borders around
   existing cutouts, partial-cut behaviour, and the fill-small-holes filter.
5. **Cut Depth & Preview** — Selected wall / To selected face / Through All,
   plus the pattern preview controls. Click **Update Pattern Preview** to
   recompute the full model; enable **Auto pattern preview** only for small
   patterns.

Click **OK** to create the pattern. The sketch and cut are grouped under
`Speed Holes - <Preset>` in the timeline. To change a pattern, select its sketch
or cut and run **Edit Speed Holes**; if the design contains only one Speed Holes
pattern the edit command finds it automatically. Editing rebuilds the native
sketch and cut in a single transaction.

Your settings are remembered: every successful cut saves the dialog state to
`~/.speed_holes/last_settings.json`, and the next new pattern starts from those
values. Editing an existing pattern always restores that pattern's own saved
settings from its feature attributes.

## Presets

| Category | Presets |
|---|---|
| Grids | Round Hole Grid, Staggered Round Holes, Square Grid, Teardrop Holes, Hexagon Hole Grid, Rounded Rectangle Grid (with brick stagger), Cross Grid |
| Slots | Rounded Slots, Staggered Rounded Slots, Chevron Slots |
| Meshes | Honeycomb Hex Pattern, Diamond Mesh, Triangle Mesh |
| Radial | Radial Spoke Pattern |
| Gradient | Gradient Hole Pattern (horizontal / vertical / radial sizing, square-grid or radial-ring layout, fixed or size-following spacing) |

Cell size is the centre-to-centre pitch for grid presets. Tool-specific inputs
control the opening itself (diameter, slot length/width, hexagon width, teardrop
length, rectangle size and corner radius, cross size and arm width, chevron
angle, spoke radii, gradient diameters).

## Current Behaviour

- Any planar face on a selected solid body
- Sampled planar face borders with margins that follow curved and spline edges
- Optional partial cuts clipped by the selected face border
- Optional internal borders with a separate margin around existing cutouts
- Rotated layouts and cuts limited to the selected participant bodies
- Optional point-based pattern origin, X/Y origin offsets, and straight-edge alignment
- Selected-wall, user-selected extent face, and Through All cut depth modes
- Borderless mode across split faces and selected bodies/components, bounded to
  one cell beyond their combined rectangle; overrun never changes cut scope
- Persistent Speed Holes metadata and a dedicated edit command
- Live SVG cutting-tool card with dimension callouts and invalid-input messages
- Transactional live preview for patterns up to 500 openings
- Warning above 500 holes and a hard safety limit of 1500
- One sketch and one cut feature per command execution

Fusion stores length values internally in centimetres; value command inputs and
the units manager handle conversion from displayed expressions such as `40 mm`.

## Architecture

```
Speed Holes.py                  entry point
commands/speed_holes_command.py dialog, handlers, HTML bridge, persistence
modifiers/engine.py             shared machinery: region checks, partial
                                boundaries, profile filtering, cut extents
modifiers/pattern_library.py    registry adapter: inputs, validation, and
                                geometry dispatch driven by the preset registry
modifiers/presets/              one pure-Python module per preset + descriptors
lib/spec_clipping.py            pure 2D helpers (no adsk imports)
lib/preview_model.py            pure SVG-scene builder for the tool cards
lib/user_settings.py            last-used settings persistence
resources/tool_editor/          clickable tool card + preset gallery (SVG)
resources/tool_selected/        read-only selected-tool banner (SVG)
```

Preset modules never import `adsk`, so all pattern geometry is unit-testable
outside Fusion:

```
py -3 -m unittest discover -s tests
```

## Add Another Preset

Create one module under `modifiers/presets/` exposing a `Preset` descriptor:

1. Write a pure `generate_specs(frame, params)` that emits openings through
   `frame.emit(spec, sample_points)`. Specs are dicts of type `circle`, `slot`,
   `polygon`, `teardrop`, or `rounded_rect`; `frame.grid_centers(...)` and
   `frame.radial_centers(...)` provide layouts.
2. Add a `validate(params)` raising `ValueError` with clear messages.
3. Declare any new dialog inputs as `InputDef`s owned by the preset. The input
   `id` doubles as the persisted-settings key — never rename existing ids or
   preset display names; saved designs depend on them.
4. Register the preset in `PRESETS` in `modifiers/presets/__init__.py`.

Everything else — dropdown/gallery entries, input visibility, settings
persistence, defaults, validation dispatch, and the SVG preview — derives from
the registry automatically.

## Known Limitations

- Normal mode samples the selected face loops to follow irregular outside edges
  and internal cutouts. If Fusion cannot supply usable loop geometry, Speed Holes
  falls back to rectangular face bounds and logs that fallback.
- Partial cuts are generated by sketch boundary splitting. This keeps the cut
  scope native and editable, but very small or highly tangled boundary fragments
  can still be sensitive to Fusion's profile solver. The fill-small-holes filter
  compares the actual split profile area against the original cutter area.
- The selected face must be planar. Selected-wall cut depth estimates the nearest
  opposite parallel face as the local wall thickness; To selected face and
  selected-wall modes try the cut in both extrusion directions.
- Very dense native sketches can still be slow even below the safety limit.
- Autodesk's preview Custom Feature API rejects this pattern in the current
  Fusion build (`make params invalid`), so Speed Holes uses a stable native
  timeline group and a dedicated edit command instead.
- User-selected keep-out regions, automatic recompute after source-face
  resizing, and custom cut depth are roadmap items. Good next presets include
  expanded-metal openings, louver/vent slats, and custom imported profiles.
