# Proposal

## Why

Filament Painter turns images into relief prints that are lit from the front. Users also want backlit signs: a multi-color logo that glows inside a printed LED light box. Today they have to design the face panel and the enclosure by hand. The existing modes also cannot produce a usable face. Their 3MF output colors only the top surface of the model, but light passing through the panel shows the color of the whole thickness.

## What Changes

- Add a **logo light box** generator. It takes a logo PNG and produces one Bambu Studio project with two plates:
  - **Plate 1: face panel.** One solid part per logo color, a black opaque background, and a white diffuser layer behind the logo areas.
  - **Plate 2: enclosure.** A single-filament box for an **edge-lit LED strip**: a strip ledge on the inner walls, rounded inner corners, a cable hole, a white back panel, and the chosen face mount.
- Reduce the logo to its few flat colors and let the user assign each one to a filament before generating.
- Support two printers: **Bambu Lab H3C** (primary, 330 × 320 mm, 5 slots) and **Bambu Lab P2S with AMS** (secondary, 256 × 256 × 256 mm, 4 slots per AMS, at least one AMS).
- Support two color methods: **direct** (one physical spool per logo color, both printers) and **mixed** (logo colors from H3C mixed-filament recipes, H3C only, optional).
- When a logo has more colors than the slots allow, merge the closest colors and warn.
- Offer three face mounts: **snap-in** (the default: spring tabs in the face that click into a groove in the walls, with a pry notch to remove it), **drop-in ledge** (loose), and **slide-in slot** (chamfered grooves). Clearance is adjustable. No hardware such as magnets is needed.
- Write a notes file with the strip length to cut, slot assignments, assembly steps, and warnings.
- Add a **Light box** output type to the web UI, with a two-step flow: analyze the logo, map its colors to filaments, then generate.

Out of scope for this change: SVG input, magnets, snap clips in the walls, bezel frames, press fit, mixing direct and mixed colors in one project, back-lit strip rows, and colored or addressable LEDs.

## Capabilities

### New Capabilities
- `logo-light-box`: generating a light box project from a logo. Covers logo color analysis, color assignment (direct and mixed), face panel and enclosure geometry, face mounts, printer limits, and the notes file.
- `web-light-box-ui`: the web interface for light boxes. Covers the Light box output type, the analyze-then-generate flow, the color mapping controls, and downloading results.

### Modified Capabilities
None. No existing specs are recorded, and the existing tonal, four-color, and H3C image modes keep their current behavior.

## Impact

- `filament_painter.py`: new logo analysis, per-color solid face parts, enclosure mesh, printer profiles, and a multi-plate, multi-part Bambu Studio 3MF writer. It reuses parts of `write_h3c_3mf` and `plan_mixed_recipes`.
- `generation_service.py`: new light box request validation and an analysis entry point.
- `web_frontend.py`: a new output type selector, the light box form, a new `/api/analyze-logo` endpoint, and the result view.
- `test_generation_service.py`: new tests for validation, analysis, and generation.
- `README.md`: light box usage and assembly instructions.
- `requirements.txt`: adds `manifold3d` for the enclosure's boolean geometry (pockets, grooves, cable hole). NumPy and Pillow still cover logo analysis and the face panel.
