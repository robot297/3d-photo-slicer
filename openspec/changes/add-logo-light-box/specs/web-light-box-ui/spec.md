# Spec Delta

## Purpose

Lets users build a logo light box from the browser: upload a logo, review and map its colors to filaments, choose printer, box, strip, and mount settings, and download the generated project.

## ADDED Requirements

### Requirement: Light box output type
The web interface SHALL let the user choose between the existing image print modes and a Light box output type. Choosing Light box SHALL show only the light box settings and hide settings that do not apply, such as relief height and swap heights.

#### Scenario: Switching to Light box
- **WHEN** the user selects the Light box output type
- **THEN** the logo, printer, color, box, strip, and face mount settings are shown
- **AND** the image print settings for relief and swap heights are hidden

#### Scenario: Existing modes unchanged
- **WHEN** the user selects the image print output type
- **THEN** the tonal, four-color, and H3C image modes work as before

### Requirement: Logo analysis step
The web interface SHALL analyze an uploaded logo before generation and show the detected colors as swatches with their area shares and the proposed background. Analysis SHALL be a separate request from generation.

#### Scenario: Uploading a logo
- **WHEN** the user uploads a PNG logo in Light box mode
- **THEN** the detected colors and the proposed background are shown before any project is generated

#### Scenario: Invalid upload
- **WHEN** the uploaded file cannot be analyzed
- **THEN** the interface shows the error message and does not show the color mapping

### Requirement: Color mapping controls
For each detected color, the web interface SHALL let the user pick a target: a physical filament slot with an editable color in the direct method, a mixed recipe in the mixed method, or background. Merges and slot limits SHALL be shown before generating.

#### Scenario: Direct mapping
- **WHEN** the direct method is selected and the user assigns each logo color to a slot
- **THEN** the generate request uses exactly those assignments

#### Scenario: Not enough slots
- **WHEN** the logo has more colors than the free slots of the selected printer
- **THEN** the interface shows which colors will be merged before the user generates

#### Scenario: Mixed method availability
- **WHEN** the P2S is selected
- **THEN** the mixed color method cannot be selected

### Requirement: Printer, box, strip, and mount settings
The web interface SHALL let the user choose the printer (H3C or P2S), the number of AMS units for the P2S, the box width, the wall thickness, the strip width, the face mount (drop-in ledge, slide-in slot, plus optional magnet pockets), and, under advanced settings, the fit clearance.

#### Scenario: Default settings
- **WHEN** the user opens Light box mode
- **THEN** the H3C, the direct color method, and the drop-in ledge mount are preselected

#### Scenario: AMS units field
- **WHEN** the user selects the P2S
- **THEN** a field for the number of AMS units is shown with a minimum of 1

### Requirement: Light box results
After generation, the web interface SHALL show the backlit face preview, the notes text including any warnings, and a download of the project and notes.

#### Scenario: Successful generation
- **WHEN** a light box is generated in the browser
- **THEN** the backlit preview and notes are shown
- **AND** the user can download the 3MF project and the notes file

#### Scenario: Generation error
- **WHEN** generation is rejected, for example because the box does not fit the plate
- **THEN** the interface shows the error message and keeps the user's settings
