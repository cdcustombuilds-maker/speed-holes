# Speed Holes — Codex Project Prompt

## Project Name

**Speed Holes**

## Project Goal

Build a **Fusion 360 Python add-in** called **Speed Holes**.

The add-in should let a user select a solid body of uniform sheet thickness, choose from a list of pre-made perforation / mesh modifiers, adjust the modifier values parametrically in a Fusion command dialog, preview the result, and then apply the modifier as editable CAD geometry.

This is intended for sheet-metal-style fabrication work such as laser cutting, plasma cutting, decorative panels, vents, guards, trays, logos, honeycomb panels, and other cut-through patterns.

The first working version should implement one modifier:

**Honeycomb / hex speed holes**

Future versions should support more modifiers such as round holes, slots, diamonds, expanded-metal style openings, louvers, vents, and custom keep-out regions.

---

## Important Direction

Build this as a **Fusion 360 Python add-in**, not just a one-shot script.

Use the Autodesk Fusion 360 Python API.

The add-in should install into Fusion 360 as a normal add-in and create a toolbar button named:

**Speed Holes**

The initial code should be clean, modular, and easy to expand with new modifier styles later.

Do **not** use STL mesh operations. This project should generate real Fusion CAD geometry using sketches, profiles, parameters, and extrude-cut features.

---

## Core User Workflow

The target user workflow is:

1. User runs the **Speed Holes** command from the Fusion toolbar.
2. Add-in opens a command dialog.
3. User selects a body.
4. User selects a face on that body to apply the pattern.
5. User chooses a modifier type from a dropdown.
6. User adjusts modifier values.
7. Add-in generates a preview.
8. User clicks OK.
9. Add-in creates the sketch pattern and cuts the holes through the selected body.
10. Generated sketches and features are named clearly in the Fusion timeline.

---

## First Modifier To Implement

### Modifier Name

**Honeycomb Hex Pattern**

### Parameters

The command dialog should include these inputs:

- **Body selector**
- **Face selector**
- **Modifier dropdown**
  - For version 1, only include `Honeycomb Hex Pattern`
- **Cell size**
  - Default: `40 mm`
  - The approximate across-flats or centre-to-centre size of the honeycomb cells
- **Web thickness**
  - Default: `6 mm`
  - Material left between holes
- **Edge margin**
  - Default: `20 mm`
  - Minimum distance from outer face boundary to generated cuts
- **Rotation angle**
  - Default: `0 deg`
  - Rotates the honeycomb pattern on the selected face
- **Cut depth**
  - Default: through all
  - Prefer through-all cut where possible
- **Preview checkbox**
  - Default: enabled if practical

---

## Geometry Requirements

For the first version, keep the geometry reliable and simple.

The add-in should:

1. Create a sketch on the selected planar face.
2. Determine a rectangular working boundary from the selected face bounding box.
3. Offset inward by the edge margin.
4. Generate a honeycomb pattern inside that boundary.
5. Create closed hexagonal cut profiles.
6. Use those profiles to cut through the selected body.

The generated honeycomb does not need to perfectly clip to complex face outlines in version 1, but it should avoid placing holes outside the basic face bounding region and should respect the margin.

If exact clipping to irregular outlines is too complex, include TODO comments for later improvement.

---

## Body / Face Assumptions

The selected body will usually be a body of uniform thickness, similar to a sheet-metal part.

Version 1 can assume:

- The selected face is planar.
- The cut direction is normal to the selected face.
- The selected body has enough thickness for a through cut.
- The pattern is applied to one face at a time.

Add error handling for non-planar faces.

---

## Add-in Structure

Create a proper Fusion 360 add-in folder structure similar to:

```text
Speed Holes/
  Speed Holes.py
  Speed Holes.manifest
  commands/
    speed_holes_command.py
  modifiers/
    __init__.py
    base_modifier.py
    honeycomb_hex.py
  lib/
    fusion_helpers.py
    geometry_helpers.py
  resources/
    speed_holes/
      16x16.png
      32x32.png
      64x64.png
  README.md
```

If Fusion requires a different structure, use the standard Fusion 360 Python add-in structure and explain it in the README.

---

## Code Design

Use modular design.

Create a base modifier interface/class that future modifiers can follow.

Example concept:

```python
class BaseModifier:
    name = "Base Modifier"

    def create_inputs(self, command_inputs):
        pass

    def read_inputs(self, inputs):
        pass

    def generate(self, context, params):
        pass
```

Create a honeycomb modifier class:

```python
class HoneycombHexModifier(BaseModifier):
    name = "Honeycomb Hex Pattern"

    def generate(self, context, params):
        # create sketch
        # generate hexagons
        # find profiles
        # cut through body
        pass
```

Create a shared context object or dictionary containing:

- app
- ui
- design
- root component
- selected body
- selected face
- units manager
- command inputs
- generated sketch
- generated features

---

## Fusion API Requirements

Use the Autodesk Fusion 360 API correctly for:

- Add-in startup and shutdown
- Toolbar panel creation
- Command definition
- Command inputs
- Selection inputs
- Dropdown inputs
- Value inputs
- Bool inputs
- Event handlers
- Sketch creation
- Sketch lines
- Profile detection
- Extrude cut features
- Naming sketches and features

Keep event handlers in a global list to prevent garbage collection.

Add useful comments explaining why Fusion event handlers must be retained.

---

## Error Handling

Handle these cases gracefully:

- No active Fusion design
- Active product is not a Fusion design
- No body selected
- No face selected
- Selected face is not planar
- Invalid cell size
- Invalid web thickness
- Invalid margin
- Web thickness too large compared to cell size
- No valid profiles generated
- Extrude cut fails
- User cancels command

Show helpful Fusion message boxes where appropriate.

---

## Naming Requirements

Generated objects should be named clearly.

Examples:

- Sketch name: `Speed Holes - Honeycomb Sketch`
- Extrude feature name: `Speed Holes - Honeycomb Cut`
- User parameter names, if used:
  - `speed_holes_cell_size`
  - `speed_holes_web_thickness`
  - `speed_holes_edge_margin`
  - `speed_holes_rotation_angle`

---

## Preview Requirements

If real-time preview is practical, implement it.

If real-time preview is too complex for the first version, implement one of these simpler options:

1. Generate preview sketch only, then cut on OK.
2. Add a `Generate Preview` button.
3. Skip preview for version 1 but leave clear TODO comments.

Do not make the add-in unstable just to force live preview.

---

## Future Modifier Roadmap

Design the code so the following modifiers can be added later:

### Round Hole Pattern

Parameters:

- Hole diameter
- Hole spacing
- Staggered rows on/off
- Edge margin
- Rotation angle

### Slot Pattern

Parameters:

- Slot length
- Slot width
- Spacing
- Row spacing
- Stagger
- Rotation angle
- Edge margin

### Diamond Pattern

Parameters:

- Diamond width
- Diamond height
- Web thickness
- Rotation angle
- Edge margin

### Expanded Metal Style

Parameters:

- Opening length
- Opening width
- Strand thickness
- Stagger
- Rotation angle
- Edge margin

### Louvers / Vents

Parameters:

- Louver length
- Louver width
- Spacing
- Direction
- Count
- Edge margin

### Keep-Out Regions

Future feature.

Allow the user to select one or more sketches, profiles, or projected outlines where no holes should be generated.

This is important for decorative panels with logos, badges, text, mounting tabs, or protected centre regions.

For example, a logo plate could have honeycomb holes around a centre business logo while leaving the logo/text untouched.

---

## Performance Requirements

Patterns may create many profiles, so performance matters.

Use a reasonable default limit for generated holes.

If the selected face is very large or the cell size is very small, warn the user before creating thousands of profiles.

Suggested version 1 limit:

- Warn above 500 holes
- Block or require confirmation above 1500 holes

Use clean geometry generation and avoid unnecessary timeline features.

Prefer one sketch and one cut feature where possible.

---

## Units

Use Fusion's units manager.

Display user inputs in millimetres by default.

Avoid hard-coding centimetres/inches conversions incorrectly.

Make sure value inputs work correctly inside Fusion, where internal units may differ from displayed units.

---

## README Requirements

Create a README that explains:

- What Speed Holes does
- How to install the add-in in Fusion 360
- How to run it
- Current features
- Known limitations
- Roadmap
- How to add a new modifier module

---

## Development Notes

I will be using **Codex in VS Code** to help build this project.

Please produce complete working code, not fragments.

Where Fusion API calls are uncertain, use comments and explain assumptions.

Prioritise a stable first version over advanced features.

The first milestone is:

**A working Fusion 360 Python add-in that creates a honeycomb cut pattern through a selected sheet-like body face.**

---

## Suggested Milestones

### Milestone 1 — Add-in Skeleton

- Create Fusion add-in folder
- Add manifest
- Add toolbar button
- Add command dialog
- Add body and face selection inputs
- Add honeycomb parameter inputs
- Validate selected body and face

### Milestone 2 — Honeycomb Sketch Generator

- Create sketch on selected face
- Generate hexagons inside rectangular boundary
- Respect edge margin
- Respect cell size and web thickness
- Name the sketch

### Milestone 3 — Cut Feature

- Find valid closed profiles
- Extrude cut through selected body
- Name cut feature
- Show success/failure message

### Milestone 4 — Safer Geometry

- Improve clipping to selected face boundary
- Add warnings for too many holes
- Add better validation

### Milestone 5 — Modifier System

- Refactor honeycomb into a modifier module
- Add base modifier class
- Make dropdown modifier-driven
- Prepare for round holes and slots

---

## Output Requested From Codex

Please generate:

1. The full Fusion 360 add-in folder structure.
2. Complete source code for all files.
3. A README.md.
4. Installation instructions.
5. Notes on any Fusion API limitations or assumptions.
6. A short explanation of how to add more modifier styles later.

Project name: **Speed Holes**

Primary language: **Python**

Target platform: **Autodesk Fusion 360**

Primary first feature: **Honeycomb / hex cut pattern modifier**
