# Filament Painter

A small HueForge-style tool. Give it an image and it makes:

- `NAME.stl`: the 3D model to slice and print
- `NAME_swaps.txt`: which layers to change filament at
- `NAME_preview.png`: an estimate of what the finished print will look like

## Setup

You need Python 3.9 or newer. Install the project dependencies with:

```
pip install -r requirements.txt
```

## Running it

```
python filament_painter.py my_photo.jpg
```

That uses the defaults: 100 mm wide, 0.08 mm layers, and a Black, Gray, White stack.

### Browser interface

Start the local Flask web app with:

```
python web_frontend.py
```

Open `http://127.0.0.1:8000` in your browser. Upload an image, adjust print
settings and choose a color mode. Tonal mode generates an STL, preview, and
swap list. The four-color mode generates a multi-material 3MF; H3C mode
generates a mixed-color Bambu Studio project. Choose **Light box** at the top
of the page to make a logo light box instead (see below). Stop the server with
Ctrl+C.

### Four-color image mode

Select **Four-color image** in the browser interface and set the four filament
colors to match the filaments in your AMS. Choose dithered rendering to
approximate intermediate colors using small regions, or **No dithering** to
assign each area to its single nearest filament color. No dithering avoids the
dot pattern but produces larger flat color regions and more visible
posterization. Image brightness still controls the raised relief. Open the
generated 3MF in Bambu Studio and assign its four material colors to the
corresponding AMS filaments.

This is a four-filament approximation, not ink-style CMYK mixing. Without a
white filament, light colors are limited by the selected palette, and the 3MF
does not save printer-specific AMS slot assignments. Use the actual colors of
your spools for the best preview.

### H3C mixed-color image mode

Select **H3C mixed-color image** to create a Bambu Studio project for the H3C.
Set the physical filament colors in this order: white, cyan, magenta, yellow,
black. H3C mixes can span a continuous color range, and the service calculates
continuous recipes rather than using fixed ratio steps. Bambu Studio supports
up to 64 mixed-filament slots per project. Choose the maximum number of target
colors with the slider (16–64); the 3MF includes only colors used by the image,
up to that limit. The project includes the H3C profile name, physical filament
slots, and mixed-color sublayer settings.

Open the project in Bambu Studio and verify the H3C and PLA Palette filament
assignments before slicing. Recipes are estimated from the RGB colors entered
for the base filaments; real filament and lighting differences mean the
resulting colors may need calibration. The generated 3MF is capped to the H3C
330 × 320 mm build area.

To choose your own filaments, list them **bottom to top** (darkest first, usually):

```
python filament_painter.py my_photo.jpg --width 120 ^
    --filament Black:#111111:0.6 ^
    --filament Blue:#2255CC:1.2 ^
    --filament White:#F5F5F5:2.5
```

(On Mac or Linux, use `\` instead of `^` at the line ends, or put it all on one line.)

Each filament is `NAME:#HEXCOLOR:TD`. TD is the "transmission distance," the
thickness in mm at which that filament stops letting light through. Dark
filaments have small TDs and white has a big one. Measured TD values for many
real filaments are shared online; using real numbers for your spools makes
the preview much more accurate.

## Logo light box

Turns a PNG logo into an edge-lit LED light box: a multi-color face panel and
an enclosure for an LED strip. Both come in one Bambu Studio project:

- **Plate 1: face panel**, printed front side down. Each logo color is its own
  solid part, so the color goes all the way through and shows when lit from
  behind. A thin white diffuser sits behind the logo, and the rest of the face
  is opaque black.
- **Plate 2: enclosure**, printed in white with the open side up. It has a
  ledge on the inner walls for the LED strip, rounded inner corners for the
  strip to bend around, a cable hole in the bottom wall, and a white back
  panel that bounces the light up to the face.

### Making one in the browser

1. Start the web app (`python web_frontend.py`) and choose **Light box (logo
   with LED strip)** at the top of the page.
2. Under **Printer and colors**, pick the printer (**H3C**, or **P2S** with the
   number of AMS units) and the color method:
   - **Direct** (both printers): each logo color prints with one filament slot.
   - **Mixed** (H3C only): each logo color is mixed from the white, cyan,
     magenta, yellow, and black base filaments.
3. Under **Logo**, choose a PNG file. The detected colors appear as swatches.
   Transparent pixels are background. For logos without transparency, the
   color around the edge is proposed as background.
4. For each logo color, choose a filament slot, **Mixed color**, or
   **Background (dark)**. If two colors share a slot, a warning shows that they
   will print as one color. Set each **Filament slot** to the color of the spool
   you will load.
5. Under **Box, strip, and face mount**, set the box width, wall thickness, LED
   strip width (8, 10, or 12 mm), and face mount, then click **Generate light
   box**.

The download contains the `.3mf` project, a backlit preview, and a
`_light_box.txt` file with the slot assignments, the strip length to cut, and
assembly steps.

### Filament slots and limits

| Printer | Plate | Physical slots | Logo colors (direct) |
|---|---|---|---|
| H3C | 330 × 320 mm | 5 | 3 |
| P2S | 256 × 256 mm | 4 per AMS (1–4 AMS) | 4 × AMS units − 2 |

Slot 1 is always white (diffuser and enclosure), and the last slot is always
black (background). The slots in between hold logo colors, so a P2S with one
AMS has 2 logo slots, two AMS units give 6, and the H3C gives 3. When a logo
has more colors than that, the most similar colors are merged, and the notes
say which colors share a slot. The mixed method has no such limit.

The enclosure and face must each fit the printer's plate, so a box can be at
most 256 mm wide on the P2S.

Mixed colors are estimated for front lighting. Backlit, they can look darker
or more saturated, so print a small test before a full box.

### Face mounts

No extra hardware is needed for any of them.

- **Snap-in** (default): each side of the face has a spring tab, a thin strip
  of the face's border freed by a slot, with a small bump. Press the face in
  and the bumps click into a groove around the inner walls. The tabs bend
  within the print layers, so they don't crack, and they sit over the ledge,
  so no light leaks through the slots. To remove the face, lever it up with a
  flat screwdriver in the notch in the bottom wall.
- **Drop-in ledge**: the face rests loose on a ledge inside the opening.
- **Slide-in slot**: the face slides into grooves on three walls through the
  open bottom wall. The grooves have 45-degree tops, so they print without
  supports.

The fit clearance (0.25 mm per side by default) is under advanced settings.

### Assembling it

1. Cut the LED strip to the length in the notes and stick it to the inner
   walls under the lip, LEDs facing inward. Start and end at the cable hole.
2. Put the face panel in, front side out. With the snap-in mount, press it
   down until the tabs click.

On a wide, shallow box, the center can look dimmer than the edges. The notes
warn when this is likely.

## Options

| Option | What it does | Default |
|---|---|---|
| `--width` | Print width in mm | 100 |
| `--resolution` | mm per pixel. Smaller means more detail but a bigger file | 0.25 |
| `--layer-height` | Must match your slicer setting | 0.08 |
| `--base` | Thinnest spot, in mm. Always the first filament | 0.48 |
| `--max-height` | Tallest spot, in mm. Raise it if the lightest areas look dull | 2.4 |
| `--swap-at` | Pick swap heights yourself, e.g. `--swap-at 0.8 1.6` | spread by TD |
| `--invert` | Dark areas become tall (for light-to-dark stacks) | off |
| `--out` | Output file name | image name |

## Printing it

1. Open the STL in your slicer (PrusaSlicer, Bambu Studio, Orca, Cura...).
2. Set the layer height to the same value you used here (0.08 mm by default).
3. Set infill to 100%.
4. Use the slicer's layer slider to add a color change or pause at each layer
   listed in `NAME_swaps.txt`. Slicers count layers starting at 1, the same as
   the swap list.
5. Load the first filament, print, and swap when the printer pauses.

## How it works

1. The image is converted to brightness, and brightness becomes height:
   dark pixels are thin, light pixels are tall.
2. The filaments are stacked by height. Where the print is thin, only the
   bottom (dark) filament is there. Where it's tall, lighter filaments cover it.
3. Thin layers of filament are partly see-through, so a thin bit of white over
   black looks gray. That's how a few filaments make many shades.
4. The preview estimates this with each filament's TD value.
5. The height map is turned into a closed mesh (top surface, flat bottom,
   four walls) and saved as a binary STL.
