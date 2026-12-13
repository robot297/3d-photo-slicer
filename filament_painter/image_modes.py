"""
Image print modes: a tiny HueForge-style tool.

Turns an image into:
  1. a 3D-printable STL height map (dark = thin, light = tall)
  2. a list of filament swaps (which layer to change color at)
  3. a preview PNG estimating what the print will look like

Usage example:
  python -m filament_painter photo.jpg --width 100 \
      --filament Black:#111111:0.6 --filament Gray:#808080:1.5 --filament White:#F5F5F5:2.5

Each --filament is NAME:HEXCOLOR:TD, listed bottom (first, usually darkest)
to top (last, usually lightest). TD = "transmission distance" in mm, the
thickness at which that filament becomes fully opaque.
"""

import argparse
import html
import struct
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from .bambu_project import (
    H3C,
    MAX_PAINT_SLOTS,
    FilamentSlot,
    Part,
    ProjectObject,
    paint_color_code,
    write_project,
)


MAX_H3C_MIXED_FILAMENTS = 64
MIN_H3C_MIXED_FILAMENTS = 16
MAX_H3C_FILAMENTS = MAX_PAINT_SLOTS


# ---------------------------------------------------------------------------
# Filaments
# ---------------------------------------------------------------------------

@dataclass
class Filament:
    name: str
    color: np.ndarray  # RGB as floats 0..1
    td: float          # transmission distance in mm


def parse_filament(text: str) -> Filament:
    try:
        name, hex_color, td = text.split(":")
        hex_color = hex_color.lstrip("#")
        rgb = np.array([int(hex_color[i:i + 2], 16) for i in (0, 2, 4)], dtype=float) / 255
        return Filament(name, rgb, float(td))
    except Exception:
        raise argparse.ArgumentTypeError(
            f"Bad filament '{text}'. Use NAME:#RRGGBB:TD, e.g. White:#FFFFFF:2.5")


# ---------------------------------------------------------------------------
# Step 1: image -> height map
# ---------------------------------------------------------------------------

def load_heightmap(path, width_mm, mm_per_px, base_mm, max_mm, layer_h, invert):
    """Return (heights in mm, a 2D array, one value per pixel)."""
    img = Image.open(path).convert("RGB")

    # Resize so each pixel is mm_per_px wide.
    px_w = max(2, round(width_mm / mm_per_px))
    px_h = max(2, round(img.height * px_w / img.width))
    img = img.resize((px_w, px_h), Image.LANCZOS)

    # Perceived brightness, 0 (black) .. 1 (white).
    rgb = np.asarray(img, dtype=float) / 255
    lum = rgb @ np.array([0.299, 0.587, 0.114])
    if invert:
        lum = 1 - lum

    heights = base_mm + lum * (max_mm - base_mm)
    # Snap to whole layers so the preview matches what actually gets printed.
    heights = np.round(heights / layer_h) * layer_h
    return heights


# ---------------------------------------------------------------------------
# Step 2: plan filament swaps
# ---------------------------------------------------------------------------

def plan_swaps(filaments, base_mm, max_mm, layer_h, custom_heights=None):
    """Return a list of start heights (mm), one per filament.

    The first filament always starts at 0 and fills the base. By default the
    rest share the height above the base in proportion to their TD values:
    a more see-through filament (bigger TD, usually white) needs more
    thickness before its color shows, so it gets more room.
    """
    n = len(filaments)
    if custom_heights:
        if len(custom_heights) != n - 1:
            sys.exit(f"--swap-at needs {n - 1} heights for {n} filaments")
        starts = [0.0] + sorted(custom_heights)
    else:
        upper = filaments[1:]
        total_td = sum(f.td for f in upper)
        starts, h = [0.0], base_mm
        for fil in upper:
            starts.append(h)
            h += (max_mm - base_mm) * fil.td / total_td
    # Snap every swap to a layer boundary.
    return [round(s / layer_h) * layer_h for s in starts]


# ---------------------------------------------------------------------------
# Step 3: color preview
# ---------------------------------------------------------------------------

def preview(heights, filaments, starts, background=np.array([1.0, 1.0, 1.0])):
    """Estimate print colors when viewed from the front in room light.

    We build up from the bottom: each filament is painted over what's below.
    Light goes in through a layer, bounces off what's underneath, and comes
    back out, so it crosses each layer twice. With x = thickness / TD,
    one pass lets (1 - x) through, two passes let (1 - x)^2 through, and
    the filament's own color covers the rest.
    """
    color = np.broadcast_to(background, heights.shape + (3,)).copy()
    ends = starts[1:] + [np.inf]
    for fil, start, end in zip(filaments, starts, ends):
        thickness = np.clip(np.minimum(heights, end) - start, 0, None)
        x = np.clip(thickness / fil.td, 0, 1)
        alpha = (1 - (1 - x) ** 2)[..., None]
        color = color * (1 - alpha) + fil.color * alpha
    return (np.clip(color, 0, 1) * 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Step 4: height map -> watertight STL mesh
# ---------------------------------------------------------------------------

def heightmap_to_triangles(heights, mm_per_px):
    """Build a closed solid: textured top, flat bottom, four side walls."""
    rows, cols = heights.shape
    # x goes right, y goes up. Row 0 of the image is the TOP of the picture,
    # so flip rows so the print isn't upside down.
    xs = np.arange(cols) * mm_per_px
    ys = (rows - 1 - np.arange(rows)) * mm_per_px
    X, Y = np.meshgrid(xs, ys)

    top = np.stack([X, Y, heights], axis=-1)
    bottom = np.stack([X, Y, np.zeros_like(heights)], axis=-1)

    # Corners of every grid square (r = row, c = col).
    # Because y is flipped, "row + 1" is lower on the plate.
    def quads(grid):
        a = grid[1:, :-1]   # lower-left
        b = grid[1:, 1:]    # lower-right
        c = grid[:-1, 1:]   # upper-right
        d = grid[:-1, :-1]  # upper-left
        return a, b, c, d

    tris = []
    a, b, c, d = quads(top)          # counter-clockwise seen from above
    tris += [np.stack([a, b, c], -2), np.stack([a, c, d], -2)]
    a, b, c, d = quads(bottom)       # clockwise seen from above = faces down
    tris += [np.stack([a, c, b], -2), np.stack([a, d, c], -2)]

    # Side walls: walk each edge, connect top edge to bottom edge.
    for t_edge, b_edge in [
        (top[0, :], bottom[0, :]),      # back
        (top[-1, :], bottom[-1, :]),    # front
        (top[:, 0], bottom[:, 0]),      # left
        (top[:, -1], bottom[:, -1]),    # right
    ]:
        p0, p1 = t_edge[:-1], t_edge[1:]
        q0, q1 = b_edge[:-1], b_edge[1:]
        tris += [np.stack([p0, q0, q1], -2), np.stack([p0, q1, p1], -2)]

    tris = np.concatenate([t.reshape(-1, 3, 3) for t in tris])

    # Make sure wall triangles face outward. The part is a rectangle, so
    # "outward" just means away from the center in x/y.
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    center = np.array([X.max() / 2, Y.max() / 2])
    outward = tris.mean(axis=1)[:, :2] - center
    is_wall = np.abs(normals[:, 2]) < 1e-9
    flip = is_wall & ((normals[:, :2] * outward).sum(axis=1) < 0)
    tris[flip] = tris[flip][:, [0, 2, 1]]

    # Drop zero-area triangles (can't happen with base > 0, but be safe).
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return tris[np.linalg.norm(normals, axis=1) > 1e-12]


def write_binary_stl(path, tris):
    tris = tris.astype(np.float32)
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)

    record = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")])
    data = np.zeros(len(tris), dtype=record)
    data["n"] = normals
    data["v"] = tris
    with open(path, "wb") as f:
        f.write(b"filament_painter".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        f.write(data.tobytes())


def load_color_map(path, width_mm, mm_per_px):
    """Return the input image resized to the same grid used by the height map."""
    img = Image.open(path).convert("RGB")
    px_w = max(2, round(width_mm / mm_per_px))
    px_h = max(2, round(img.height * px_w / img.width))
    return np.asarray(img.resize((px_w, px_h), Image.LANCZOS), dtype=np.uint8)


def dither_to_palette(rgb, filaments):
    """Approximate source colors using the configured opaque filament palette."""
    palette = np.stack([filament.color for filament in filaments])
    pixels = rgb.astype(float) / 255
    result = np.empty(rgb.shape[:2], dtype=np.uint8)
    for row in range(pixels.shape[0]):
        for col in range(pixels.shape[1]):
            old = np.clip(pixels[row, col], 0, 1)
            distances = np.sum((palette - old) ** 2, axis=1)
            selected = int(np.argmin(distances))
            result[row, col] = selected
            error = old - palette[selected]
            if col + 1 < pixels.shape[1]:
                pixels[row, col + 1] += error * (7 / 16)
            if row + 1 < pixels.shape[0]:
                if col > 0:
                    pixels[row + 1, col - 1] += error * (3 / 16)
                pixels[row + 1, col] += error * (5 / 16)
                if col + 1 < pixels.shape[1]:
                    pixels[row + 1, col + 1] += error * (1 / 16)
    return result


def map_to_palette(rgb, filaments):
    """Assign each pixel to its nearest filament color without dithering."""
    palette = np.stack([filament.color for filament in filaments])
    pixels = rgb.astype(float) / 255
    distances = np.sum((pixels[..., None, :] - palette) ** 2, axis=-1)
    return np.argmin(distances, axis=-1).astype(np.uint8)


def quantize_color_image(rgb, max_colors=MAX_H3C_MIXED_FILAMENTS):
    """Reduce an image to an adaptive palette and return its color labels."""
    indexed = Image.fromarray(rgb).quantize(
        colors=max_colors,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.FLOYDSTEINBERG,
    )
    labels = np.asarray(indexed, dtype=np.uint8)
    used = np.unique(labels)
    palette = np.asarray(indexed.getpalette(), dtype=np.uint8).reshape(-1, 3)[used]
    remap = np.full(256, -1, dtype=np.int16)
    remap[used] = np.arange(len(used))
    return remap[labels].astype(np.uint8), palette


def _project_to_simplex(values):
    ordered = np.sort(values)[::-1]
    cumulative = np.cumsum(ordered)
    indices = np.arange(1, len(values) + 1)
    active = np.flatnonzero(ordered - (cumulative - 1) / indices)
    threshold = (cumulative[active[-1]] - 1) / (active[-1] + 1)
    return np.maximum(values - threshold, 0)


def plan_mixed_recipes(target_colors, filaments):
    """Find continuous five-filament recipes that approximate target RGB colors."""
    base_colors = np.stack([filament.color for filament in filaments])
    lipschitz = np.linalg.norm(base_colors, ord=2) ** 2
    step_size = 1 / lipschitz if lipschitz else 0
    recipes = []
    for target in np.asarray(target_colors, dtype=float) / 255:
        recipe = np.full(len(filaments), 1 / len(filaments))
        for _ in range(500):
            updated = _project_to_simplex(
                recipe - ((recipe @ base_colors - target) @ base_colors.T) * step_size
            )
            if np.max(np.abs(updated - recipe)) < 1e-10:
                recipe = updated
                break
            recipe = updated

        recipe[recipe < 1e-6] = 0
        recipe /= recipe.sum()
        components = np.flatnonzero(recipe > 0)
        if len(components) == 1:
            primary = int(components[0])
            alternatives = np.delete(np.arange(len(filaments)), primary)
            secondary = alternatives[
                np.argmin(np.sum((base_colors[alternatives] - target) ** 2, axis=1))
            ]
            recipe[primary] = 0.9999
            recipe[secondary] = 0.0001
            components = np.flatnonzero(recipe > 0)

        rounded = np.round(recipe[components], 6)
        rounded /= rounded.sum()
        recipes.append((
            ",".join(str(int(component) + 1) for component in components),
            ",".join(f"{ratio:.6f}" for ratio in rounded),
        ))
    return recipes


def heightmap_to_indexed_mesh(heights, mm_per_px, top_materials, base_material):
    """Build indexed mesh vertices, faces, and one material index per face."""
    rows, cols = heights.shape
    xs = np.arange(cols) * mm_per_px
    ys = (rows - 1 - np.arange(rows)) * mm_per_px
    X, Y = np.meshgrid(xs, ys)
    top = np.stack([X, Y, heights], axis=-1)
    bottom = np.stack([X, Y, np.zeros_like(heights)], axis=-1)
    vertices = np.concatenate([top.reshape(-1, 3), bottom.reshape(-1, 3)])
    top_indices = np.arange(rows * cols).reshape(rows, cols)
    bottom_indices = top_indices + rows * cols

    def quads(grid):
        return grid[1:, :-1], grid[1:, 1:], grid[:-1, 1:], grid[:-1, :-1]

    faces = []
    materials = []
    a, b, c, d = quads(top_indices)
    top_faces = np.stack([np.stack([a, b, c], -1),
                          np.stack([a, c, d], -1)], axis=-2).reshape(-1, 3)
    faces.append(top_faces)
    materials.extend(np.repeat(top_materials[:-1, :-1].reshape(-1), 2))

    a, b, c, d = quads(bottom_indices)
    faces.append(np.stack([np.stack([a, c, b], -1),
                           np.stack([a, d, c], -1)], axis=-2).reshape(-1, 3))

    for t_edge, b_edge in [
        (top_indices[0, :], bottom_indices[0, :]),
        (top_indices[-1, :], bottom_indices[-1, :]),
        (top_indices[:, 0], bottom_indices[:, 0]),
        (top_indices[:, -1], bottom_indices[:, -1]),
    ]:
        p0, p1 = t_edge[:-1], t_edge[1:]
        q0, q1 = b_edge[:-1], b_edge[1:]
        faces.append(np.stack([np.stack([p0, q0, q1], -1),
                               np.stack([p0, q1, p1], -1)], axis=-2).reshape(-1, 3))

    faces = np.concatenate(faces)
    top_face_count = top_faces.shape[0]
    face_materials = np.full(len(faces), base_material, dtype=np.uint8)
    face_materials[:top_face_count] = materials

    triangles = vertices[faces]
    normals = np.cross(triangles[:, 1] - triangles[:, 0],
                       triangles[:, 2] - triangles[:, 0])
    center = np.array([X.max() / 2, Y.max() / 2])
    outward = triangles.mean(axis=1)[:, :2] - center
    is_wall = np.abs(normals[:, 2]) < 1e-9
    flip = is_wall & ((normals[:, :2] * outward).sum(axis=1) < 0)
    faces[flip] = faces[flip][:, [0, 2, 1]]
    keep = np.linalg.norm(normals, axis=1) > 1e-12
    return vertices, faces[keep], face_materials[keep]


def write_3mf(path, vertices, faces, material_ids, filaments):
    """Write a 3MF model with per-triangle base-material assignments."""
    colors = []
    for filament in filaments:
        rgb = np.clip(np.round(filament.color * 255), 0, 255).astype(int)
        color = "".join(f"{channel:02X}" for channel in rgb)
        colors.append((html.escape(filament.name, quote=True), color))

    def write_model(archive):
        with archive.open("3D/3dmodel.model", "w") as model:
            model.write(
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b'<model unit="millimeter" xml:lang="en-US" '
                b'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                b'<resources><basematerials id="1">')
            for name, color in colors:
                model.write(
                    f'<base name="{name}" displaycolor="#{color}"/>'.encode("utf-8"))
            model.write(b'</basematerials><object id="2" type="model" name="Filament painting"><mesh><vertices>')
            for start in range(0, len(vertices), 4096):
                chunk = vertices[start:start + 4096]
                model.write("".join(
                    f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>'
                    for x, y, z in chunk
                ).encode("ascii"))
            model.write(b'</vertices><triangles>')
            for start in range(0, len(faces), 4096):
                face_chunk = faces[start:start + 4096]
                material_chunk = material_ids[start:start + 4096]
                model.write("".join(
                    f'<triangle v1="{a}" v2="{b}" v3="{c}" pid="1" p1="{material}"/>'
                    for (a, b, c), material in zip(face_chunk, material_chunk)
                ).encode("ascii"))
            model.write(
                b'</triangles></mesh></object></resources>'
                b'<build><item objectid="2"/></build></model>')

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            '</Types>')
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            '</Relationships>')
        write_model(archive)


def _paint_color_code(filament_index):
    """Encode a 1-based Bambu Studio triangle paint slot."""
    return paint_color_code(filament_index)


def write_h3c_3mf(path, vertices, faces, material_ids, filaments, palette,
                  recipes, name, layer_height):
    """Write a Bambu Studio H3C project with physical and mixed filament slots."""
    if len(palette) > MAX_H3C_MIXED_FILAMENTS:
        raise ValueError(
            f"H3C projects support up to {MAX_H3C_MIXED_FILAMENTS} mixed colors.")
    slots = [FilamentSlot(_hex_color(filament.color)) for filament in filaments]
    slots += [
        FilamentSlot("#" + "".join(f"{int(channel):02X}" for channel in color),
                     components, ratios)
        for color, (components, ratios) in zip(palette, recipes)
    ]
    part = Part(name, vertices, faces, paint=np.asarray(material_ids) + 1)
    obj = ProjectObject(name, [part], plate=1, extruder=len(filaments) + 1)
    write_project(path, [obj], H3C, slots, layer_height, name)


def _hex_color(rgb):
    """Format a 0..1 RGB array as #RRGGBB."""
    return "#" + "".join(
        f"{int(channel):02X}"
        for channel in np.clip(np.round(np.asarray(rgb) * 255), 0, 255).astype(int))


def generate_h3c(image_path, out, width, resolution, layer_height, base,
                 max_height, filaments, invert=False, image_name=None,
                 max_colors=MAX_H3C_MIXED_FILAMENTS):
    """Generate an H3C image project with image-adaptive mixed color slots."""
    heights = load_heightmap(image_path, width, resolution, base, max_height,
                             layer_height, invert)
    if heights.shape[1] * resolution > 330 or heights.shape[0] * resolution > 320:
        raise ValueError("H3C projects must fit within its 330 × 320 mm build area.")
    color_map = load_color_map(image_path, width, resolution)
    labels, palette = quantize_color_image(color_map, max_colors)
    recipes = plan_mixed_recipes(palette, filaments)
    top_materials = labels + len(filaments)
    vertices, faces, material_ids = heightmap_to_indexed_mesh(
        heights, resolution, top_materials, len(filaments) - 1)

    preview_path = Path(f"{out}_preview.png")
    model_path = Path(f"{out}.3mf")
    notes_path = Path(f"{out}_colors.txt")
    Image.fromarray(palette[labels]).save(preview_path)
    write_h3c_3mf(
        model_path, vertices, faces, material_ids, filaments, palette,
        recipes, Path(image_name or image_path).name, layer_height)

    lines = [
        f"H3C mixed-color print for {Path(image_name or image_path).name}",
        f"The image was quantized to up to {max_colors} target colors.",
        "Mix ratios are continuous estimates using the five physical filaments.",
        "",
    ]
    lines.extend(
        f"Base {index + 1}: {filament.name} #{''.join(f'{int(channel):02X}' for channel in np.round(filament.color * 255).astype(int))}"
        for index, filament in enumerate(filaments)
    )
    lines.append("")
    for index, (color, recipe) in enumerate(zip(palette, recipes), start=1):
        color_text = "".join(f"{int(channel):02X}" for channel in color)
        components = recipe[0].split(",")
        ratios = recipe[1].split(",")
        mix = ", ".join(
            f"{filaments[int(component) - 1].name} {float(ratio):.0%}"
            for component, ratio in zip(components, ratios)
        )
        lines.append(f"Mixed color {index} #{color_text}: {mix}")
    lines += [
        "",
        "Open this project in Bambu Studio with the Bambu Lab H3C selected.",
        "Check the CMYKW assignments and enable mixed-color sublayers before slicing.",
        "Mix ratios are estimated from the configured RGB colors and may need calibration.",
    ]
    notes_path.write_text("\n".join(lines) + "\n")
    return lines, model_path, preview_path, notes_path


def generate_cmyk(image_path, out, width, resolution, layer_height, base,
                  max_height, filaments, invert=False, image_name=None,
                  rendering="dithered"):
    """Generate a four-material 3MF image with brightness relief."""
    heights = load_heightmap(image_path, width, resolution, base, max_height,
                             layer_height, invert)
    color_map = load_color_map(image_path, width, resolution)
    if rendering == "dithered":
        material_map = dither_to_palette(color_map, filaments)
    elif rendering == "solid":
        material_map = map_to_palette(color_map, filaments)
    else:
        raise ValueError(f"Unsupported palette rendering: {rendering}")
    vertices, faces, material_ids = heightmap_to_indexed_mesh(
        heights, resolution, material_map, len(filaments) - 1)

    preview_colors = np.round(
        np.stack([filament.color for filament in filaments])[material_map] * 255
    ).astype(np.uint8)
    preview_path = Path(f"{out}_preview.png")
    model_path = Path(f"{out}.3mf")
    notes_path = Path(f"{out}_colors.txt")
    Image.fromarray(preview_colors).save(preview_path)
    write_3mf(model_path, vertices, faces, material_ids, filaments)

    rendering_description = (
        "Color is approximated by dithering across these four filament colors."
        if rendering == "dithered"
        else "Each surface area uses its nearest filament color, with no dithering."
    )
    lines = [f"Multi-material print for {Path(image_name or image_path).name}",
             rendering_description,
             ""]
    lines.extend(f"Material {index + 1}: {filament.name}"
                 for index, filament in enumerate(filaments))
    lines += ["", "Open the 3MF in Bambu Studio and assign each material to its "
              "matching AMS filament.",
              "This is a four-color filament approximation, not ink-style CMYK "
              "mixing; a white filament is not included."]
    notes_path.write_text("\n".join(lines) + "\n")
    return lines, model_path, preview_path, notes_path


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def generate(image_path, out, width, resolution, layer_height, base, max_height,
             filaments, swap_at=None, invert=False, image_name=None):
    """Generate an STL, preview, and filament swap list."""
    heights = load_heightmap(image_path, width, resolution, base, max_height,
                             layer_height, invert)
    starts = plan_swaps(filaments, base, max_height, layer_height, swap_at)

    preview_path = Path(f"{out}_preview.png")
    swaps_path = Path(f"{out}_swaps.txt")
    stl_path = Path(f"{out}.stl")
    Image.fromarray(preview(heights, filaments, starts)).save(preview_path)

    lines = [f"Filament swaps for {Path(image_name or image_path).name}",
             f"Layer height: {layer_height} mm  |  "
             f"Size: {heights.shape[1] * resolution:.1f} x "
             f"{heights.shape[0] * resolution:.1f} x {heights.max():.2f} mm",
             ""]
    for fil, start in zip(filaments, starts):
        layer = round(start / layer_height) + 1
        if start == 0:
            lines.append(f"Start with {fil.name}")
        else:
            lines.append(f"Layer {layer:4d} ({start:.2f} mm): swap to {fil.name}")
    lines += ["", "Tip: print with 100% infill so light passes through evenly."]
    swaps_path.write_text("\n".join(lines) + "\n")

    tris = heightmap_to_triangles(heights, resolution)
    write_binary_stl(stl_path, tris)
    return lines, stl_path, preview_path, swaps_path, len(tris)


def main():
    p = argparse.ArgumentParser(prog="python -m filament_painter",
                                description="Make a HueForge-style filament painting.")
    p.add_argument("image", help="input image (jpg, png, ...)")
    p.add_argument("--width", type=float, default=100, help="print width in mm (default 100)")
    p.add_argument("--resolution", type=float, default=0.25,
                   help="mm per pixel; smaller = more detail, bigger file (default 0.25)")
    p.add_argument("--layer-height", type=float, default=0.08, help="mm (default 0.08)")
    p.add_argument("--base", type=float, default=0.48,
                   help="minimum thickness in mm, all first filament (default 0.48)")
    p.add_argument("--max-height", type=float, default=2.4,
                   help="tallest point in mm (default 2.4)")
    p.add_argument("--filament", type=parse_filament, action="append",
                   help="NAME:#RRGGBB:TD, bottom to top. Repeat for each filament.")
    p.add_argument("--swap-at", type=float, nargs="+",
                   help="custom swap heights in mm (one fewer than filaments)")
    p.add_argument("--invert", action="store_true",
                   help="make dark areas tall instead (for light-to-dark stacks)")
    p.add_argument("--out", default=None, help="output name (default: image name)")
    args = p.parse_args()

    filaments = args.filament or [
        parse_filament("Black:#111111:0.6"),
        parse_filament("Gray:#808080:1.5"),
        parse_filament("White:#F5F5F5:2.5"),
    ]
    if args.base >= args.max_height:
        sys.exit("--base must be smaller than --max-height")

    out = Path(args.out or Path(args.image).stem)
    lines, stl_path, preview_path, swaps_path, triangle_count = generate(
        args.image, out, args.width, args.resolution, args.layer_height,
        args.base, args.max_height, filaments, args.swap_at, args.invert)
    print("\n".join(lines))
    print(f"\nWrote {stl_path} ({triangle_count:,} triangles), "
          f"{preview_path}, {swaps_path}")


if __name__ == "__main__":
    main()
