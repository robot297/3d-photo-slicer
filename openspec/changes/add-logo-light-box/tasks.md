# Tasks

## 1. Spikes and setup

- [ ] 1.1 Save a two-plate project from Bambu Studio for the H3C and for the P2S, record the model-space offset of plate 2 and the `<plate>` metadata format in design.md, and verify that a hand-edited copy with an object moved to plate 2 opens on plate 2
- [ ] 1.2 Print a backlit swatch card (direct translucent spools and five H3C mixed recipes from `plan_mixed_recipes`, each with and without a white diffuser layer), photograph it on an edge-lit strip, and record the findings and tuned color, diffuser, and background thicknesses in design.md
- [x] 1.3 Add `manifold3d` to `requirements.txt` and verify `pip install -r requirements.txt` succeeds and `python -c "import manifold3d"` runs in the devcontainer

## 2. Printer profiles and project writer

- [x] 2.1 Add a printer profile table for the H3C (5 slots, 330 x 320 mm, mixing) and the P2S (4 slots per AMS, at least 1 AMS, 256 x 256 mm, no mixing), and verify unit tests cover slot counts, plate sizes, and rejection of zero AMS units
- [x] 2.2 Add a regression test that captures the settings and model files H3C image mode writes today, and verify it passes on the current code
- [x] 2.3 Generalize `write_h3c_3mf` into a project writer that takes objects with parts, plates, a printer profile, and filament slots (with optional mixed recipes), then move H3C image mode onto it, and verify the regression test from 2.2 still passes
- [ ] 2.4 Verify with a unit test that a two-object, two-plate project contains one `<plate>` block per plate, one part per mesh with its own extruder, and plate 2 objects at the offset from 1.1, and that the file opens in Bambu Studio

## 3. Logo analysis and color assignment

- [x] 3.1 Implement logo analysis (alpha masking, median cut without dithering, removal of tiny clusters, border-based background proposal), and verify tests on generated PNGs: a three-color anti-aliased logo reports three colors, a transparent logo reports background, and a non-PNG is rejected
- [x] 3.2 Implement direct and mixed color assignment, including reserved black and white slots and rejection of the mixed method on the P2S, and verify unit tests for both printers
- [x] 3.3 Implement closest-color merging for too many colors (Lab distance, keeping the larger area), and verify a test where a four-color logo on a P2S with one AMS merges to two colors and reports the merges

## 4. Face panel geometry

- [x] 4.1 Implement mask extrusion into closed solid parts with shared boundaries, and verify tests that each part is watertight and that touching parts have matching boundary vertices
- [ ] 4.2 Build the face panel from the label grid (logo color parts, white diffuser behind logo areas, full-thickness black background, printed front side down) with the thicknesses from 1.2, and verify a test that checks each part's z range and that the parts together cover the full panel footprint
- [x] 4.3 Implement the backlit preview image, and verify a test that the preview has the label grid's dimensions and shows background cells as black

## 5. Enclosure geometry and face mounts

- [x] 5.1 Build the edge-lit enclosure with `manifold3d` (rounded outer box, cavity with rounded inner corners, strip ledge for the chosen strip width, back panel, cable hole), and verify tests that the mesh is closed and that its inner opening and ledge height match the inputs
- [x] 5.2 Add the drop-in ledge mount with adjustable clearance, and verify a test that the face panel's footprint plus clearance fits the enclosure opening
- [x] 5.3 Add the slide-in slot mount (grooves on three walls with 45-degree chamfered tops, open on the fourth side), and verify a test that the groove overhang never exceeds 45 degrees
- [x] 5.4 Replace the magnet pockets with the snap-in mount as the default (spring tabs with bumps in the face border, a snap groove with a 45-degree top in the enclosure walls, a pry notch in the bottom wall), remove all magnet code, and verify tests that the bumps reach into the groove, the tab slots lie over the ledge, the pry notch exists, and the 45-degree rule and closed-mesh tests pass for every mount
- [x] 5.5 Add per-printer plate checks for the face panel and the enclosure, and verify tests that a 260 mm box is rejected for the P2S with an error naming the limit and accepted for the H3C

## 6. Light box generation and notes

- [x] 6.1 Add a light box generation entry point that combines analysis, assignment, face, enclosure, and the project writer into one 3MF with the face on plate 1 and the enclosure on plate 2, and verify an end-to-end test on a generated logo
- [x] 6.2 Write the notes file (strip length from the inner perimeter, slot per color, merges, assembly steps for the chosen mount, center-brightness warning), and verify tests for the strip length and for the warning on a wide, shallow box
- [x] 6.3 Add light box request validation and an analysis entry point in `generation_service.py` (output type, printer, AMS units, color method, mapping by color index, box, strip, mount, clearance), and verify `test_generation_service.py` covers valid requests and each rejection message
- [x] 6.4 Document light box generation, printer and color method limits, and assembly in `README.md`, and verify the documented steps match the generated notes for a sample logo

## 7. Web UI

- [x] 7.1 Add the `/api/analyze-logo` endpoint returning colors, area shares, proposed background, and planned merges, and verify endpoint tests for a valid logo, an invalid file, and an oversized request
- [x] 7.2 Add the "What are you making?" selector and the light box form (printer, AMS units for P2S only, color method with mixed disabled on P2S, box width, wall thickness, strip width, mount with snap-in, drop-in ledge, and slide-in, advanced clearance) with H3C, direct, and snap-in preselected, and verify in the browser that the image modes still work unchanged
- [x] 7.3 Show the detected color swatches and mapping rows after upload (slot, mixed recipe, or background per color, with merge warnings), and verify in the browser that changing a mapping changes the generate request payload
- [x] 7.4 Show the light box result (backlit preview, notes with warnings, download of 3MF and notes) and keep settings on errors, and verify in the browser with a successful run and with a box too large for the P2S
- [x] 7.5 Update the browser section of `README.md` for the Light box flow, and verify the described steps match the UI

## 8. Integration check

- [ ] 8.1 Generate a light box for a sample logo on the H3C (direct and mixed) and the P2S (direct), open each project in Bambu Studio, and verify both plates, the slot assignments, and slicing without errors
- [ ] 8.2 Print one face and enclosure, assemble it with an edge-lit strip and the default mount, and verify the fit and the backlit appearance against the preview
