# Speed Holes

Speed Holes is a Fusion 360 Python add-in that creates editable perforation and
mesh patterns in sheet-like solid bodies. It generates native sketch geometry and
one extrude-cut feature, with no STL or mesh operations.

## Install from Fusion

1. In Fusion, open **File > View > Show Text Commands**. The shortcut is
   **Ctrl+Alt+C** on Windows or **Option+Command+C** on Mac.
2. Select **Py** at the bottom right of the panel. Copy the entire line below,
   paste it into the command field and press **Enter**.

   ```python
   import hashlib, urllib.request; installer = urllib.request.urlopen("https://raw.githubusercontent.com/cdcustombuilds-maker/speed-holes/bc8ca0e3da4a6e6b63f97c72301facfe1c2b3477/distribution/fusion_install.py", timeout=20).read(32769); exec(installer, {"__name__": "__main__"}) if hashlib.sha256(installer).hexdigest() == "5b535dcfc83f69de41deac043358a094b6165c058ba569dca2abad12c2b828a5" else print("Installer verification failed. Copy the command again from the Speed Holes repository.")
   ```

3. The installer verifies the latest public release, installs it in Fusion's
   configured add-ins folder and starts **Speed Holes**. Find it under
   **Design > Utilities > Add-Ins**. For automatic startup, open **Scripts and
   Add-Ins**, select **Speed Holes**, and enable **Run on Startup**.

The command verifies the installer itself before running it. You can inspect
the exact version it uses. [Installer source](https://github.com/cdcustombuilds-maker/speed-holes/blob/bc8ca0e3da4a6e6b63f97c72301facfe1c2b3477/distribution/fusion_install.py)

You can also install the release ZIP on Windows or macOS. Extract it to a permanent
location, then choose **Scripts and Add-Ins > + > Script or add-in from device**
and select the extracted **Speed Holes** folder containing `Speed Holes.manifest`.
If migrating from a linked Git checkout, stop and unlink that copy in Fusion first.
[Download Speed-Holes.zip](https://github.com/cdcustombuilds-maker/speed-holes/releases/latest/download/Speed-Holes.zip)

## Update from Fusion

In the Design workspace, open **Utilities > Add-Ins > Check for Speed Holes Updates**.
The command shows your version and checks the latest published release. When it
offers a newer version, choose **Yes**, save your work, and restart Fusion.
If **Run on Startup** is off, run Speed Holes again from **Scripts and Add-Ins**.
Your patterns, custom tools and saved settings carry over.

Development checkouts use `git pull --ff-only`. To publish an update for the
in-Fusion command, bump the three-part version in `Speed Holes.manifest`, commit
and push it, then create and push the matching tag (for example, `v2.1.1`).
From the project root, package and publish that tag as a stable GitHub release.

```sh
git archive --format=zip --prefix="Speed Holes/" -o Speed-Holes.zip v2.1.1 -- "Speed Holes.py" "Speed Holes.manifest" speed_holes_loader.py ScriptIcon.svg commands lib modifiers resources
gh release create v2.1.1 Speed-Holes.zip --verify-tag --generate-notes --latest
```

## Use

The dialog is organized into five sections:

1. **Selection** — pick the solid body, the planar pattern face, and any
   additional bodies that should participate in the same cut.
2. **Cutting Tool**: select the native **Preset** dropdown and edit the relevant
   dimensions directly in the main form. The live SVG card updates with the tool;
   click it for the optional visual preset gallery. Search by name, filter by
   category, and select a thumbnail in the full-width gallery. Use the orange
   **Done — back to pattern settings** button to return. The selected
   gallery thumbnail and the tool card both follow dimension changes. Tool dimensions stay below the gallery. Model previews pause while
   the tool editor is open.
3. **Placement** — optional origin point, alignment edge, X/Y origin offsets,
   and the pattern angle. Rotation is measured from the alignment edge when one
   is supplied.
4. **Borders & Partial Cuts** — external border margin, internal borders around
   existing cutouts, partial-cut behaviour, and the fill-small-holes filter.
5. **Cut Depth**: Selected wall / To selected face / Through All.

Preview controls and validation messages are always outside the collapsed groups.
Click **Update Pattern Preview** to recompute; automatic preview is optional.
Changes to placement or dimensions mark the preview out of date. Full preview
status includes the opening count. Automatic and explicit model previews and final
generation have no opening-count, candidate-count or curve-count cutoff. Curve counts use the actual
merged boundary loops; those loops are reused when drawing. Edit-outline previews
use the same clearance checks and show the cutters before boundary splitting.

### Custom DXF cutting tools

Open the cutting-tool editor, expand **Custom tool library**, and choose **Import
DXF...**. Importing uses the file for this pattern; it does not add it to the
library automatically. Set **Tool name**, **Tool width** (proportional scaling),
**Horizontal gap**, **Vertical gap**, **Stagger alternate rows**, and **Tool
rotation** below the gallery. Gaps are measured between rotated tool bounding
boxes, preventing neighbouring copies from overlapping. Both gaps must be positive.
The main form's pattern angle and origin controls also apply to custom tools.

Use **Save as new** to add a named library entry with these settings and the
pattern angle. **Load saved tool...** restores an entry without changing face
selections, borders or cut depth. Edit the name or dimensions below the editor,
then click **Update saved tool** to modify that entry. Renaming keeps its identity.
**Replace DXF...** replaces the working geometry while retaining its name, width
and spacing; click **Update saved tool** to store the replacement, or **Save as
new** to create a separate copy. **Remove...** asks you to confirm the named entry
before deleting it. The current working tool and placed features remain usable
after removal. **Refresh library** reloads changes made elsewhere. Duplicate names
show a short identifier so you can distinguish them.

Library writes happen immediately and are independent of the command's OK/Cancel
buttons. Updates use atomic file replacement; failed saves preserve the previous
entry. Existing patterns keep their own geometry and settings. Library files live in
`~/.speed_holes/custom_tools/`. Geometry is embedded in the Speed Holes feature
and the library entry: the source DXF is not needed when reopening or editing.

Supported DXF: planar ASCII `LINE`, `ARC`, `CIRCLE`, `LWPOLYLINE`, and ordinary
2D `POLYLINE`/`VERTEX`, including bulged arc segments. Closed outlines can be
separate or nested; nested outlines alternate cut and retained material.
DXF units are read from `$INSUNITS`; unitless files assume millimetres and show
an import message. Always check Tool width. Circles remain single native circles;
arcs (including polyline bulges) remain native arcs through scaling, rotation,
patterning, SVG previews, and library/feature persistence. Separate ARC/LINE
entities may form a closed outline; no closing chord or other edge is added.
Sampled loops are used only for numerical boundary/topology checks, never drawn
as replacement sketch geometry. Open, branching, crossing, touching, non-planar and unsupported
geometry is rejected without replacing the current tool. Explode blocks/text
and convert splines/ellipses to 2D polylines in the source CAD program before
exporting. Binary DXF is not supported.

Tools imported with the earlier polygon-only format still load as stored.
Reimport their original DXF and save a new library copy to retain native curves;
the original arcs cannot be recovered reliably from the old sampled data.

You can select a pattern face first: its body is selected automatically when the
body field is empty. Additional participant bodies remain explicit selections.

Long operations show progress and allow cancellation at preparation stages and
between drawing/profile batches. Fusion's individual solver and cut API calls
cannot be interrupted by these checkpoints.

Click **OK** to create the pattern. The sketch and cut are grouped under
`Speed Holes - <Preset>` in the timeline. To change a pattern, select its sketch
or cut and run **Edit Speed Holes**; if the design contains only one Speed Holes
pattern the edit command finds it automatically. Editing rebuilds the native
sketch and cut in a single transaction. **Preview Edited Openings** temporarily
shows opening outlines on the restored source face; clipping and the cut are
applied on OK. Cancel discards the preview through Fusion's command transaction.

Your settings are remembered: successful command completion, including accepting
a full preview, saves the dialog state to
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

### Corner fillets and sheet-metal clearances

In **Cutting Tool**, set **Corner fillet radius** on Honeycomb, Square, Triangle,
Diamond, Hexagon, Cross or Teardrop. Zero keeps the sharp outline. A positive
radius creates tangent sketch arcs, including the four inside corners of a cross
or the tip of a teardrop. Dimensions refer to the original sharp outline. The
Rounded Rectangle preset has its own **Corner radius**. Slots and round holes
already have curved outlines. Imported DXFs retain their source contours.

In **Borders & Partial Cuts**, select **Bend keep-out edges** to protect strips
along straight coplanar edges. Select **Fastener keep-outs** to protect circular
hole rims or points. Set a separate clearance for each group. Clearance starts at
the edge, rim or point selected. Both groups also apply in borderless mode.
Enable **Allow partial cuts** to trim openings at these boundaries.

The tool preview shows the smallest gap between cutters in its sample. The full
model preview reports the number of retained sketch profiles, minimum web between
those profiles, projected open area as a percentage of the selected face material,
and the measured thickness for **Selected wall**. Touching or overlapping cutters
are flagged before drawing. Split-profile webs and borderless open area are
geometric estimates using sampled boundaries. Editing identifies missing or
ambiguous saved references and allows replacement selections in the dialog.

## Current Behaviour

- One or more coplanar planar faces on the selected solid body; their outlines
  are combined into one pattern region
- Sampled planar face borders with margins that follow curved and spline edges
- Optional partial cuts clipped by the selected face border
- Optional internal borders with a separate margin around existing cutouts;
  overlapping offset loops are unioned before sketching
- Rotated layouts and cuts limited to the selected participant bodies
- Optional point-based pattern origin, X/Y origin offsets, and straight-edge alignment
- Selected-wall, user-selected extent face, and Through All cut depth modes
- Borderless mode across split faces and selected bodies/components, bounded to
  one cell beyond their combined rectangle; overrun never changes cut scope
- Persistent Speed Holes metadata and a dedicated edit command
- Live SVG cutting-tool card with dimension callouts and invalid-input messages
- Transactional automatic and explicit model previews without count limits
- Cancellable progress during preparation and between drawing/profile batches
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
  rejects the selection instead of cutting a rectangular approximation.
- Partial cuts are generated by sketch boundary splitting. This keeps the cut
  scope native and editable, but very small or highly tangled boundary fragments
  can still be sensitive to Fusion's profile solver. The fill-small-holes filter
  compares the actual split profile area against the original cutter area.
- Selected wall uses the sheet-metal rule for a native sheet-metal body. For
  an ordinary solid it measures from an interior point of each selected face
  toward the first back surface of the same body. This samples local thickness.
  Use To selected face for a tapered or stepped wall with varying thickness.
- Very dense native sketches can be slow; the illustrative SVG tool cards remain
  bounded to a small sample, independently of the unrestricted model preview.
- Boundary unions match near-coincident endpoints by distance across neighbouring
  spatial cells and adapt inside/outside probes to local edge spacing. Genuine
  gaps are not repaired by stretching or inventing edges; unresolved topology
  still raises an error.
- Counting and creation reuse a geometry plan within one execution, with transform
  and parameter checks. Polygon unions and cutter matching use bounding-box trees.
- Fragment classification uses a point inside Fusion's actual profile face, and
  the retained-area filter measures profile area against the cutter's area.
  Native boundary splitting and external inset topology still need care on highly
  concave or tiny geometry; this is not a replacement polygon-boolean engine.
- Autodesk's preview Custom Feature API rejects this pattern in the current
  Fusion build (`make params invalid`), so Speed Holes uses a stable native
  timeline group and a dedicated edit command instead.
- Automatic recompute after source-face resizing and custom cut depth are roadmap
  items. Possible additional presets include expanded-metal openings and louver
  slats.
