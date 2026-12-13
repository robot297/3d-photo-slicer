# Design

## Context

See proposal.md for motivation and specs/ for the required behavior.

The current code shapes this design in four ways:

- `heightmap_to_indexed_mesh` builds one surface mesh and gives each top triangle a material. In Bambu Studio that works like color painting, which colors only a shallow surface depth. A backlit panel needs color through the full thickness, so the face must be built from separate solid parts.
- `write_h3c_3mf` already writes a Bambu Studio project: `3D/Objects/object_1.model`, `Metadata/model_settings.config` with one `<plate>`, project, process and filament settings, and mixed-filament recipes. This is the starting point for a multi-part, multi-plate writer.
- `plan_mixed_recipes` fits recipes as a linear RGB blend. That matches front lighting, not light passing through layers.
- The web app sends one JSON request to `/api/generate` with the image as base64 and keeps one download in memory (`DOWNLOADS`, cleared on each request). There is no server-side upload state.

## Goals / Non-Goals

**Goals:**
- A light box pipeline that sits beside the existing image modes without changing them.
- A project writer that can hold several objects, several parts per object, and several plates, driven by a printer profile.
- Geometry that prints without supports in its default orientation: the face prints front-side down, the enclosure prints open side up.

**Non-Goals:**
- A command-line entry point for light boxes. The color mapping step is interactive, so this change targets the web UI. The service function can still be called from code and tests.
- A transmission-based mixing model. This change reuses the existing recipe fit and adds a test-print spike to measure how wrong it is.
- Calibrated brightness prediction. The center-brightness warning uses a simple width-to-depth ratio.

## Decisions

### 1. Stateless analyze, then generate
`/api/analyze-logo` receives the image and returns the detected colors (index, RGB, area share, proposed background). `/api/generate` receives the image again, with `output_type: "light_box"` and the color mapping keyed by color index. The analysis is deterministic, so generation repeats it and gets the same color indexes.

- *Alternative:* store the upload on the server and return a token. Rejected: it adds expiring state, and the existing single-slot download store shows the app is built to stay stateless. Re-sending a logo-sized PNG costs little.

### 2. Logo analysis without dithering
Composite or mask transparent pixels first: alpha below 50% means background. Quantize the opaque pixels with Pillow's median cut and **no dithering**, up to a small working palette. Then drop clusters with a tiny area share (anti-aliased edges and JPEG noise) by reassigning their pixels to the nearest remaining color in Lab space. The proposed background for opaque logos is the color that covers most of the image border.

- *Alternative:* reuse `quantize_color_image`. Rejected because it dithers, which scatters edge pixels across colors.

### 3. Face panel as stacked solid parts
Analysis produces a label grid (one color index or background per cell). The face is printed front side down, with these layers from z = 0:

```
z = 0      front:  logo color parts | black background (full thickness)
           middle: white diffuser behind logo areas only
           back:   (black background continues to full thickness)
```

Each part is a closed solid built by extruding its mask between two heights: a top and bottom grid for the masked cells, plus side walls only where a masked cell borders an unmasked one. Neighboring parts share boundary positions, so Bambu Studio sees touching parts with no gaps. Layer thicknesses start from fixed defaults (color layer about 0.8 mm, diffuser about 0.4 mm, background solid at the full panel thickness). The first spike tunes these values.

Face resolution defaults to a finer grid than photos (about 0.2 mm per cell) because logo edges show stair steps. A pixel limit like `MAX_OUTPUT_PIXELS` still applies.

- *Alternative:* trace contours into polygons and extrude them. This gives smoother edges but needs contour simplification and polygon triangulation. Kept as a later improvement, together with SVG input.

### 4. Enclosure built with a geometry library
The enclosure needs rounded rectangles, ledges, chamfered grooves, a snap groove, a pry notch, and a cable hole through a wall. These are boolean operations on simple shapes. Building them by hand from triangles is error-prone and hard to test. This change adds **`manifold3d`**, which provides robust booleans and guaranteed closed meshes, and builds the enclosure as:

```
outer rounded box
  - inner cavity (rounded inner corners, radius >= strip bend radius)
  - strip ledge pocket around the inner walls (height = strip width + margin)
  - mount cut: drop-in ledge | snap-in (ledge + snap groove + pry notch) |
    slide-in grooves with 45-degree chamfered tops
  - cable hole in one corner wall
```

Box depth comes from the strip width plus a gap and the back panel thickness. The inner opening comes from the face size plus clearance.

- *Alternative:* hand-built meshes, to avoid a new dependency. Rejected: pockets and holes would need custom triangulation for every option.
- *Alternative:* `trimesh`. Rejected: its booleans need an external engine anyway, and that engine is usually manifold.

### 5. Printer profiles as data
A small table describes each printer: name and Bambu Studio printer IDs, plate size, number of physical slots (H3C: 5; P2S: 4 x AMS units), whether mixing is available, and base process and filament settings. Validation, slot reservation (black and white are always reserved), plate checks, and the 3MF settings all read from this table. Supporting another printer later means adding a row.

### 6. Generalized Bambu Studio project writer
Split `write_h3c_3mf` into a writer that takes:

- a list of objects, each with a name, a plate number, and parts (mesh + filament slot),
- the printer profile,
- the filament slots, including mixed recipes when the mixed method is used.

Each part is written as its own mesh with its own `extruder` metadata in `model_settings.config`. Each plate gets a `<plate>` block that lists its object instances. H3C image mode moves to the new writer with identical output. A regression test compares the important settings before and after.

Plate 2 objects must be placed at the model-space offset where Bambu Studio shows plate 2. The exact offset is checked in a spike against a two-plate project saved from Bambu Studio itself.

### 7. Color assignment and merging
- **Direct:** the user picks a physical slot for each logo color. Black and white keep their reserved slots.
- **Mixed (H3C only):** each logo color gets a mixed slot with a recipe from `plan_mixed_recipes`.
- **Too many colors (direct):** repeatedly merge the two closest logo colors (Lab distance, keeping the color with more area) until they fit. Analysis reports the planned merges, so the UI can show them before generation.

### 8. Snap-in mount with spring tabs in the face
The default mount holds the face on the drop-in ledge with spring tabs. Each side of the face has one tab, centered on that side:

```
  face border, seen from the back (print frame)

  face edge  ----+=================[bump]+-----
                 | beam (1.2 mm)          |   <- end cut frees the beam
  slot (0.8 mm)  +========================+
                 |      face body / logo margin
```

- A slot parallel to the edge and a short cut through the edge turn a strip of the border into a cantilever beam. The bump near the beam's free end reaches past the face edge into a groove that runs around the enclosure's inner walls.
- The face prints flat, so the beam bends within the print layers. That is far stronger than a printed hook that bends across layers (tabs in the walls were rejected for that reason).
- The beam and slot lie within the clearance plus the ledge width, so the ledge hides them from the LEDs and no light leaks through.
- The bump has a long ramp on its back side as a lead-in and a 45-degree top that catches the groove. The face prints front side down, so both faces of the bump print without supports. The groove has a 45-degree top for the same reason. The wall rises a little above the face to hold the groove's top.
- A pry notch in the bottom wall's rim, next to the face edge, lets a flat screwdriver lever the face out.

- *Alternative:* magnets glued into corner pockets. Rejected: it needs bought hardware, glue, and correct pole orientation, and the corner blocks made the box about 8 mm deeper.
- *Alternative:* a retaining ridge around the rim. Rejected: the whole wall has to flex, so the fit changes with box size, and the face is hard to remove.

### 9. Backlit preview
The preview draws the label grid with each logo color's display color on a black background, slightly brightened, and dims toward the center when the width-to-depth ratio triggers the warning. It is a guide, not a physical simulation.

### 10. Web UI
A new "What are you making?" selector at the top of the page switches between the existing form and a light box form. The light box form calls `/api/analyze-logo` when a logo is chosen, renders the swatches and mapping rows, and then calls `/api/generate`. The existing image modes keep their markup and behavior.

## Risks / Trade-offs

- [Mixed recipes look wrong when backlit, because light passing through layers multiplies instead of averaging] → The mixed method is optional and the direct method is the default. A swatch test print is an early task. The UI and notes call mixed colors estimates.
- [Wrong plate 2 offset puts the enclosure on plate 1 or off the bed] → A spike against a project saved from Bambu Studio, before building on the writer.
- [Refactoring `write_h3c_3mf` breaks H3C image mode] → Regression test on the generated settings and model files before and after.
- [Snap tabs too stiff, too loose, or breaking after repeated use] → Tab sizes are named constants. Tune them from the first assembled print (task 8.2).
- [Default layer thicknesses glow too much or too little] → Keep them as named constants and tune them from the face test print.
- [Raster face edges look stepped] → Finer default grid for logos. Contour extrusion is noted as a later improvement.
- [New dependency `manifold3d`] → It is a widely used library with prebuilt wheels. It is pinned in `requirements.txt` and used only for enclosure geometry.
- [Large faces at a fine grid create big meshes] → Reuse the pixel limit and return a clear error.
- [Strip adhesive on a curved corner] → Rounded corners use a radius larger than the strip's minimum bend radius. Notes suggest cutting and using corner connectors as an alternative.

## Open Questions

- Exact default clearance, wall thickness, and snap tab sizes (bump height, beam thickness). These are tunable defaults and do not change the approach.
- Which wall gets the cable hole by default (bottom edge for wall hanging, or back panel for a desk stand).
