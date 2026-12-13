# Spec Delta

## Purpose

Turns a multi-color logo image into a printable, edge-lit LED light box: a multi-color face panel and a matching enclosure, delivered as one Bambu Studio project with assembly notes.

## ADDED Requirements

### Requirement: Logo color analysis
The system SHALL accept a PNG logo and reduce it to a small set of flat logo colors. Each detected color SHALL be reported with its RGB value and its share of the logo area. Pixels from anti-aliased edges SHALL be assigned to the nearest detected color instead of becoming colors of their own.

#### Scenario: Flat logo with anti-aliased edges
- **WHEN** a PNG logo containing three flat colors with anti-aliased edges is analyzed
- **THEN** the analysis reports three colors with their RGB values and area shares
- **AND** no extra colors are reported for the edge pixels

#### Scenario: Unsupported input
- **WHEN** a file that is not a readable PNG image is submitted for analysis
- **THEN** the system rejects it with an error message and produces no output

### Requirement: Background detection
The system SHALL treat transparent pixels as background. When the logo has no transparency, the system SHALL propose the color that covers most of the image border as background. The user SHALL be able to mark any detected color as background instead.

#### Scenario: Transparent logo
- **WHEN** a PNG logo with a transparent background is analyzed
- **THEN** the transparent area is reported as background and is not listed as a logo color

#### Scenario: Opaque logo with background override
- **WHEN** an opaque logo on a white field is analyzed and the user marks a different detected color as background
- **THEN** generation uses the user's choice as background and treats white as a logo color

### Requirement: Printer selection
The system SHALL support the Bambu Lab H3C and the Bambu Lab P2S with AMS as target printers. The H3C SHALL provide 5 physical filament slots and a 330 x 320 mm plate. The P2S SHALL provide 4 slots per AMS unit, with at least one AMS unit, and a 256 x 256 mm plate.

#### Scenario: P2S with two AMS units
- **WHEN** the user selects the P2S with two AMS units
- **THEN** 8 physical filament slots are available for the project

#### Scenario: P2S without AMS
- **WHEN** a request selects the P2S with zero AMS units
- **THEN** the system rejects the request with an error message

### Requirement: Direct color method
The system SHALL support a direct color method on both printers, where each logo color is printed with one physical filament slot chosen by the user. Two slots SHALL be reserved for the black background and the white diffuser and enclosure.

#### Scenario: Direct method on the H3C
- **WHEN** a three-color logo is generated for the H3C with the direct method
- **THEN** each logo color is assigned to its own physical slot
- **AND** the black background and white diffuser use the two reserved slots

### Requirement: Mixed color method
The system SHALL offer a mixed color method only for the H3C. Each logo color SHALL then be produced by a mixed-filament recipe from the white, cyan, magenta, yellow, and black base filaments. Requests for the mixed method on the P2S SHALL be rejected.

#### Scenario: Mixed method on the H3C
- **WHEN** a five-color logo is generated for the H3C with the mixed method
- **THEN** the project contains one mixed filament slot with a recipe for each logo color

#### Scenario: Mixed method on the P2S
- **WHEN** a request selects the mixed method for the P2S
- **THEN** the system rejects the request with an error message

### Requirement: Too many logo colors
When the direct method has fewer free slots than the logo has colors, the system SHALL merge the most similar logo colors until they fit. It SHALL list every merge in the notes file and in the generation result.

#### Scenario: Four-color logo on a P2S with one AMS
- **WHEN** a four-color logo is generated with the direct method on a P2S with one AMS unit
- **THEN** the logo colors are merged down to two
- **AND** the notes file names which colors were merged into which

### Requirement: Two-plate project output
The system SHALL produce one Bambu Studio 3MF project that contains the face panel on plate 1 and the enclosure on plate 2, with the filament slots and the target printer set in the project.

#### Scenario: Opening the project
- **WHEN** a generated light box project is opened in Bambu Studio
- **THEN** plate 1 holds only the face panel and plate 2 holds only the enclosure
- **AND** the project shows the target printer and the assigned filament slots

### Requirement: Solid color parts in the face panel
The face panel SHALL be built from separate solid parts: one per logo color, one for the opaque black background, and a white diffuser layer behind the logo areas. Each part SHALL carry its color through its full thickness.

#### Scenario: Backlit color
- **WHEN** a face panel with a red logo area is sliced
- **THEN** the red area is printed in the red slot through the whole colored layer, not only on the outer surface
- **AND** a white diffuser layer is printed behind it

### Requirement: Edge-lit enclosure
The enclosure SHALL be a single-filament box sized to the face panel for an edge-lit LED strip. It SHALL have a strip ledge on the inner walls matching the chosen strip width, rounded inner corners, a cable hole, and a closed back panel.

#### Scenario: Enclosure for a 10 mm strip
- **WHEN** a light box is generated with a 10 mm strip width
- **THEN** the enclosure's inner walls have a ledge that holds a 10 mm strip
- **AND** the enclosure includes a cable hole and rounded inner corners

### Requirement: Face mount options
The system SHALL offer three ways to attach the face panel to the enclosure: snap-in (the default), drop-in ledge, and slide-in slot. None of them SHALL need extra hardware. The fit clearance SHALL be adjustable.

#### Scenario: Default mount
- **WHEN** a light box is generated without a mount choice
- **THEN** the face panel uses the snap-in mount with the default clearance

#### Scenario: Drop-in ledge
- **WHEN** the drop-in ledge mount is chosen
- **THEN** the enclosure has an inner ledge the face panel drops onto, with no retaining features

#### Scenario: Slide-in slot
- **WHEN** the slide-in slot mount is chosen
- **THEN** the enclosure has grooves on three walls with chamfered tops that print without supports
- **AND** the face panel slides in from the open side

### Requirement: Snap-in mount
The snap-in mount SHALL hold the face panel on the inner ledge with spring tabs in the face's border that click into a groove in the enclosure walls. The tabs SHALL flex within the face's plane, sit over the ledge so no light leaks through them, and print without supports. A pry notch SHALL let the face be removed.

#### Scenario: Snapping the face in
- **WHEN** a snap-in light box is generated
- **THEN** each side of the face panel has a spring tab with a bump that reaches past the face edge
- **AND** the enclosure walls have a groove at the bump height, deep enough for the bump and with a 45-degree top

#### Scenario: No light through the tabs
- **WHEN** a snap-in face panel is mounted
- **THEN** the slots that free the spring tabs lie entirely over the inner ledge

#### Scenario: Removing the face
- **WHEN** a snap-in light box is generated
- **THEN** the enclosure has a pry notch in the bottom wall next to the face edge

### Requirement: Plate size limits
The system SHALL check each plate against the selected printer's plate size and reject a light box whose face panel or enclosure does not fit.

#### Scenario: Box too large for the P2S
- **WHEN** a light box whose enclosure exceeds 256 mm in width is requested for the P2S
- **THEN** the system rejects the request with an error message naming the limit

#### Scenario: Same box on the H3C
- **WHEN** the same light box fits within 330 x 320 mm and is requested for the H3C
- **THEN** the project is generated

### Requirement: Light box notes and preview
The system SHALL produce a notes file listing the strip length to cut, the slot assigned to each color, assembly steps, and any warnings. It SHALL also produce a preview image of the face panel lit from behind.

#### Scenario: Notes content
- **WHEN** a light box is generated
- **THEN** the notes file states the inner-perimeter strip length and the slot of every color
- **AND** a backlit preview image of the face panel is produced

#### Scenario: Center brightness warning
- **WHEN** the face panel is wide compared to the enclosure depth
- **THEN** the notes file warns that the center may look dimmer than the edges
