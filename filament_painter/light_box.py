"""Logo light box: analysis, color assignment, geometry, and project output.

A light box has two printed pieces, on separate plates of one project:

* the face panel, printed front side down: one solid part per logo color,
  a white diffuser behind the logo, and an opaque black background;
* the enclosure, for an edge-lit LED strip along its inner walls.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from .bambu_project import FilamentSlot, Part, ProjectObject, write_project
from .image_modes import parse_filament, plan_mixed_recipes


# Logo analysis
ANALYSIS_MAX_SIDE = 512        # px; logos are analyzed at most this large
MAX_LOGO_COLORS = 16           # working palette before cleanup
MIN_COLOR_SHARE = 0.01         # clusters below this share of the logo are noise
MIN_COLOR_DISTANCE = 10.0      # Lab distance below which colors count as the same
ALPHA_THRESHOLD = 128          # alpha below this is background

BACKGROUND = -1                # label value for background cells


# ---------------------------------------------------------------------------
# Color helpers
# ---------------------------------------------------------------------------

def rgb_to_lab(rgb):
    """Convert sRGB values (0..255, last axis) to CIE Lab (D65)."""
    c = np.asarray(rgb, dtype=float) / 255
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    xyz = c @ np.array([
        [0.4124, 0.2126, 0.0193],
        [0.3576, 0.7152, 0.1192],
        [0.1805, 0.0722, 0.9505],
    ])
    xyz /= np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.stack([
        116 * f[..., 1] - 16,
        500 * (f[..., 0] - f[..., 1]),
        200 * (f[..., 1] - f[..., 2]),
    ], axis=-1)


def hex_color(rgb):
    return "#" + "".join(f"{int(channel):02X}" for channel in rgb)


def parse_hex(text):
    text = text.lstrip("#")
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def _nearest(lab_pixels, lab_palette):
    distances = np.sum((lab_pixels[..., None, :] - lab_palette) ** 2, axis=-1)
    return np.argmin(distances, axis=-1)


# ---------------------------------------------------------------------------
# Logo analysis
# ---------------------------------------------------------------------------

@dataclass
class LogoColor:
    index: int
    rgb: tuple
    share: float     # share of the logo's opaque area, 0..1

    @property
    def hex(self):
        return hex_color(self.rgb)


@dataclass
class LogoAnalysis:
    colors: list
    has_transparency: bool
    proposed_background: int | None   # color index, or None (transparency)
    width: int                        # source image size in pixels
    height: int


def _rgba(image):
    return image.convert("RGBA")


def _analysis_image(image):
    rgba = _rgba(image)
    scale = ANALYSIS_MAX_SIDE / max(rgba.size)
    if scale < 1:
        size = (max(1, round(rgba.width * scale)), max(1, round(rgba.height * scale)))
        rgba = rgba.resize(size, Image.LANCZOS)
    return np.asarray(rgba)


def _palette_labels(pixels, palette):
    """Assign every opaque pixel to the nearest palette color (Lab)."""
    return _nearest(rgb_to_lab(pixels), rgb_to_lab(palette))


def _mode_color(pixels):
    values, counts = np.unique(pixels.astype(np.int64), axis=0, return_counts=True)
    return values[np.argmax(counts)].astype(float)


def analyze_logo(image):
    """Reduce a logo to its few flat colors.

    Transparent pixels are background and are not listed as colors.
    Anti-aliased edge pixels and other small clusters are folded into the
    nearest remaining color.
    """
    pixels = _analysis_image(image)
    opaque = pixels[..., 3] >= ALPHA_THRESHOLD
    has_transparency = bool((~opaque).any())
    rgb = pixels[..., :3][opaque]
    if len(rgb) == 0:
        raise ValueError("The logo has no visible pixels.")

    strip = Image.fromarray(rgb.reshape(1, -1, 3).astype(np.uint8))
    quantized = strip.quantize(colors=MAX_LOGO_COLORS, method=Image.Quantize.MEDIANCUT,
                               dither=Image.Dither.NONE)
    palette = np.asarray(quantized.getpalette(), dtype=float).reshape(-1, 3)
    used = np.unique(np.asarray(quantized))
    palette = palette[used]

    labels = _palette_labels(rgb, palette)
    while True:
        counts = np.bincount(labels, minlength=len(palette)).astype(float)
        shares = counts / counts.sum()
        lab = rgb_to_lab(palette)
        distances = np.sqrt(np.sum((lab[:, None] - lab[None]) ** 2, axis=-1))
        np.fill_diagonal(distances, np.inf)
        smallest = int(np.argmin(shares))
        if len(palette) > 1 and shares[smallest] < MIN_COLOR_SHARE:
            drop = smallest
        elif len(palette) > 1 and distances.min() < MIN_COLOR_DISTANCE:
            a, b = np.unravel_index(np.argmin(distances), distances.shape)
            drop = a if shares[a] < shares[b] else b
        else:
            break
        palette = np.delete(palette, drop, axis=0)
        labels = _palette_labels(rgb, palette)
        # Recenter each color on the mean of its pixels.
        palette = np.array([
            rgb[labels == index].mean(axis=0) if (labels == index).any() else color
            for index, color in enumerate(palette)
        ])

    # Report each color as its most common exact pixel value, so flat brand
    # colors come back exactly instead of averaged with their edge pixels.
    palette = np.array([_mode_color(rgb[labels == index]) for index in range(len(palette))])
    labels = _palette_labels(rgb, palette)
    counts = np.bincount(labels, minlength=len(palette))
    order = np.argsort(-counts, kind="stable")
    palette = np.round(palette[order]).astype(int)
    shares = counts[order] / counts.sum()
    colors = [LogoColor(index, tuple(int(c) for c in color), float(share))
              for index, (color, share) in enumerate(zip(palette, shares))]

    proposed = None
    if not has_transparency:
        full = np.full(opaque.shape, BACKGROUND)
        full[opaque] = _palette_labels(rgb, palette)
        border = np.concatenate([full[0], full[-1], full[:, 0], full[:, -1]])
        proposed = int(np.bincount(border[border >= 0]).argmax())
    height, width = pixels.shape[:2]
    return LogoAnalysis(colors, has_transparency, proposed, width, height)


def label_logo(image, analysis, grid_width, grid_height):
    """Return a label grid (color index or BACKGROUND) at the given size."""
    rgba = np.asarray(_rgba(image).resize((grid_width, grid_height), Image.LANCZOS))
    palette = np.array([color.rgb for color in analysis.colors], dtype=float)
    labels = _palette_labels(rgba[..., :3].reshape(-1, 3), palette)
    labels = labels.reshape(grid_height, grid_width)
    labels[rgba[..., 3] < ALPHA_THRESHOLD] = BACKGROUND
    return labels


# ---------------------------------------------------------------------------
# Color assignment
# ---------------------------------------------------------------------------
#
# Physical slots are numbered from 1. White is always slot 1 (diffuser and
# enclosure) and black is always the last physical slot (background). The
# slots in between hold logo colors in the direct method. In the mixed
# method the five H3C slots are White, Cyan, Magenta, Yellow, Black, and each
# logo color gets its own mixed slot after them.

DIRECT = "direct"
MIXED = "mixed"
TARGET_BACKGROUND = "background"
TARGET_MIXED = "mixed"


def check_color_method(profile, method):
    """Raise ValueError if a printer cannot use a color method."""
    if method not in (DIRECT, MIXED):
        raise ValueError("Choose the direct or mixed color method.")
    if method == MIXED and not profile.supports_mixing:
        raise ValueError(f"The mixed color method needs the H3C; the {profile.name} "
                         "uses one filament slot per logo color.")


def white_slot():
    return 1


def black_slot(physical_slots):
    return physical_slots


def free_logo_slots(physical_slots):
    return physical_slots - 2


def merge_closest(colors, limit):
    """Merge the most similar colors until at most ``limit`` remain.

    Returns (kept, merges): ``kept`` maps every color index to the index it
    was merged into (itself if kept), ``merges`` lists (from, into) pairs in
    the order they happened. The color with more area survives each merge.
    """
    groups = {color.index: [color.index] for color in colors}
    share = {color.index: color.share for color in colors}
    lab = {color.index: rgb_to_lab(np.array(color.rgb)) for color in colors}
    merges = []
    while len(groups) > max(limit, 0) and len(groups) > 1:
        keys = list(groups)
        best = None
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                distance = float(np.sum((lab[a] - lab[b]) ** 2))
                if best is None or distance < best[0]:
                    best = (distance, a, b)
        _, a, b = best
        into, source = (a, b) if share[a] >= share[b] else (b, a)
        groups[into] += groups.pop(source)
        share[into] += share[source]
        merges.append((source, into))
    kept = {member: root for root, members in groups.items() for member in members}
    return kept, merges


def default_mapping(analysis, method, physical_slots, background=None):
    """Propose a target for every detected color.

    ``background`` is the color index treated as background (default: the
    analysis proposal). Returns (mapping, merges), where mapping holds
    "background", "mixed", or a physical slot number per color index.
    """
    if background is None:
        background = analysis.proposed_background
    logo = [color for color in analysis.colors if color.index != background]
    mapping = [None] * len(analysis.colors)
    if background is not None:
        mapping[background] = TARGET_BACKGROUND
    if method == MIXED:
        for color in logo:
            mapping[color.index] = TARGET_MIXED
        return mapping, []
    kept, merges = merge_closest(logo, free_logo_slots(physical_slots))
    roots = sorted(set(kept.values()))
    slot_of = {root: white_slot() + 1 + position for position, root in enumerate(roots)}
    for color in logo:
        mapping[color.index] = slot_of[kept[color.index]]
    return mapping, merges


def default_slot_colors(analysis, mapping, physical_slots):
    """Suggest a color for each physical slot from the logo colors on it."""
    colors = ["#F5F5F5"] + ["#808080"] * (physical_slots - 2) + ["#111111"]
    for index, target in enumerate(mapping):
        if isinstance(target, int) and 1 < target < physical_slots:
            if colors[target - 1] == "#808080":
                colors[target - 1] = analysis.colors[index].hex
    return colors


def validate_mapping(mapping, analysis, method, physical_slots):
    """Check a user mapping; raise ValueError with a clear message."""
    if not isinstance(mapping, list) or len(mapping) != len(analysis.colors):
        raise ValueError(
            f"Give a target for each of the {len(analysis.colors)} logo colors.")
    for index, target in enumerate(mapping):
        label = f"Logo color {index + 1}"
        if target == TARGET_BACKGROUND:
            continue
        if target == TARGET_MIXED:
            if method != MIXED:
                raise ValueError(f"{label} uses a mixed color, but the color method is direct.")
            continue
        if isinstance(target, bool) or not isinstance(target, int):
            raise ValueError(f"{label} needs a filament slot, mixed, or background.")
        if not 1 <= target <= physical_slots:
            raise ValueError(f"{label} uses slot {target}, but only slots 1 to "
                             f"{physical_slots} exist.")
    if all(target == TARGET_BACKGROUND for target in mapping) and not analysis.has_transparency:
        raise ValueError("At least one logo color must glow; not every color can be background.")


def merged_groups(mapping, analysis):
    """Return {target: [color indexes]} for targets shared by several colors."""
    groups = {}
    for index, target in enumerate(mapping):
        if isinstance(target, int):
            groups.setdefault(target, []).append(index)
    return {target: members for target, members in groups.items() if len(members) > 1}


# ---------------------------------------------------------------------------
# Dimensions
# ---------------------------------------------------------------------------
#
# Coordinates are in mm. The "assembly frame" is centered on the box, with
# the back panel at z = 0 and the face panel on top, seen from +z. The face
# is printed front side down, so its parts are built in a "print frame":
# x mirrored and z = 0 at the front surface.

LAYER_HEIGHT = 0.2
FACE_RESOLUTION = 0.2      # mm per logo cell (finest)
MAX_FACE_CELLS = 500_000   # coarser cells are used for very large logos
COLOR_T = 0.8              # colored logo layer (tuned by task 1.2)
DIFFUSER_T = 0.4           # white diffuser behind logo areas (tuned by task 1.2)
FACE_T = 3.0               # opaque background thickness, also face stiffness
LOGO_MARGIN = 12.0         # opaque border between logo and face edge

BACK_T = 2.0               # enclosure back panel
INNER_RADIUS = 8.0         # inner corner radius, gentle bend for the strip
STRIP_MARGIN = 0.5         # space above the strip under its lip
STRIP_LIP = 1.2            # lip protrusion over the strip (45-degree underside)
LIP_T = 0.8                # flat part of the lip above its chamfer
AIR_GAP = 8.0              # gap between strip lip and face support
LEDGE_W = 3.0              # drop-in ledge protrusion (45-degree underside)
LEDGE_T = 1.6              # flat part of the ledge
GROOVE_D = 1.2             # slide-in groove depth into the wall
RIM_T = 1.6                # wall above the slide-in groove chamfer
CABLE_D = 6.0              # cable hole diameter
SNAP_BEAM = 1.2            # spring tab beam width, from the face edge inward
SNAP_SLOT = 0.8            # slot that frees the beam from the face
SNAP_TAB_L = 25.0          # longest spring tab
SNAP_BUMP = 0.6            # how far the bump reaches past the face edge
SNAP_BUMP_L = 6.0          # bump length along the edge
SNAP_LEAD = 1.5            # lead-in ramp height on the bump's back side
SNAP_GROOVE = 0.8          # snap groove depth into the wall
SNAP_PLAY = 0.1            # vertical play of the face once snapped in
SNAP_RIM = 0.6             # wall above the face, holding the groove's top
PRY_W = 12.0               # pry notch width
PRY_D = 1.2                # pry notch depth into the wall
BRIGHTNESS_RATIO = 8.0     # warn when span / light depth exceeds this

STRIP_WIDTHS = (8, 10, 12)
MOUNT_SNAP = "snap"
MOUNT_LEDGE = "ledge"
MOUNT_SLIDE = "slide"
MOUNTS = (MOUNT_SNAP, MOUNT_LEDGE, MOUNT_SLIDE)
DEFAULT_WALL = 2.4
DEFAULT_CLEARANCE = 0.25


@dataclass
class BoxSettings:
    box_width: float                   # outer enclosure width (x)
    wall: float = DEFAULT_WALL
    strip_width: int = 10
    mount: str = MOUNT_SNAP
    clearance: float = DEFAULT_CLEARANCE


@dataclass
class Layout:
    settings: BoxSettings
    cols: int
    rows: int
    resolution: float
    inner_w: float
    inner_h: float
    outer_w: float
    outer_h: float
    face_w: float
    face_h: float
    face_center_y: float        # assembly frame
    z_lip: float                # top of the strip channel
    z_seat: float               # underside of the face panel
    height: float               # enclosure height

    @property
    def light_depth(self):
        return self.z_seat - BACK_T

    @property
    def strip_length(self):
        r = INNER_RADIUS
        return 2 * (self.inner_w + self.inner_h) - 8 * r + 2 * np.pi * r

    @property
    def dim_center(self):
        return max(self.inner_w, self.inner_h) / self.light_depth > BRIGHTNESS_RATIO

    @property
    def pry_notch(self):
        """(x0, x1) of the pry notch in the bottom wall, assembly frame."""
        right = self.inner_w / 2 - INNER_RADIUS - 1
        return right - PRY_W, right

    def snap_tabs(self):
        """Spring tabs as (side, center, half length) along each face edge.

        ``side`` is "bottom", "top", "left", or "right" (seen from the front);
        ``center`` is the position along the edge in the assembly frame.
        """
        corner = max(INNER_RADIUS - self.settings.clearance, 1.0) + 2
        tabs = []
        for side, length in (("bottom", self.face_w), ("top", self.face_w),
                             ("left", self.face_h), ("right", self.face_h)):
            half = min(SNAP_TAB_L, length / 3) / 2
            half = min(half, length / 2 - corner)
            center = 0.0
            if side == "bottom":
                # Keep the tab clear of the pry notch.
                half = min(half, (self.pry_notch[0] - 1 + half) / 2)
                center = self.pry_notch[0] - 1 - half
            if half >= SNAP_BUMP_L / 2 + SNAP_SLOT + 1:
                tabs.append((side, center, half))
        return tabs


def plan_layout(settings, image_width, image_height):
    """Work out face and enclosure dimensions from the box width."""
    s = settings
    if s.mount not in MOUNTS:
        raise ValueError("Choose a supported face mount (snap-in, drop-in ledge, or slide-in slot).")
    if s.strip_width not in STRIP_WIDTHS:
        raise ValueError("Strip width must be 8, 10, or 12 mm.")
    if s.mount == MOUNT_SNAP and SNAP_BEAM + SNAP_SLOT > LEDGE_W - s.clearance:
        raise ValueError("The clearance is too large for the snap-in tabs to stay over the ledge.")
    if s.mount == MOUNT_SNAP and s.wall < SNAP_GROOVE + 0.8:
        raise ValueError(f"The snap-in mount needs walls of at least {SNAP_GROOVE + 0.8:g} mm.")
    if s.mount == MOUNT_SLIDE and s.wall < GROOVE_D + 0.8:
        raise ValueError(f"The slide-in slot needs walls of at least {GROOVE_D + 0.8:g} mm.")

    inner_w = s.box_width - 2 * s.wall
    if s.mount != MOUNT_SLIDE:
        face_w = inner_w - 2 * s.clearance
    else:
        face_w = inner_w + 2 * GROOVE_D - 2 * s.clearance
    logo_w = face_w - 2 * LOGO_MARGIN
    if logo_w < 10:
        raise ValueError("The box is too narrow for a logo; make it wider.")
    aspect = image_height / image_width
    resolution = max(FACE_RESOLUTION, np.sqrt(logo_w * logo_w * aspect / MAX_FACE_CELLS))
    cols = max(2, round(logo_w / resolution))
    rows = max(2, round(cols * aspect))
    face_h = rows * resolution + 2 * LOGO_MARGIN
    logo_w = cols * resolution

    if s.mount != MOUNT_SLIDE:
        inner_h = face_h + 2 * s.clearance
        face_center_y = 0.0
    else:
        # Grooves at the back and both sides; the face slides in through the
        # open front wall and ends flush with its outer surface.
        inner_h = face_h - GROOVE_D - s.wall + s.clearance
        face_front = -inner_h / 2 - s.wall
        face_center_y = face_front + face_h / 2
    outer_w = inner_w + 2 * s.wall
    outer_h = inner_h + 2 * s.wall

    z_lip = BACK_T + s.strip_width + STRIP_MARGIN
    lip_top = z_lip + STRIP_LIP + LIP_T
    if s.mount == MOUNT_LEDGE:
        z_seat = lip_top + AIR_GAP + LEDGE_W + LEDGE_T
        height = z_seat + FACE_T
    elif s.mount == MOUNT_SNAP:
        z_seat = lip_top + AIR_GAP + LEDGE_W + LEDGE_T
        height = z_seat + FACE_T + SNAP_RIM
    else:
        z_seat = lip_top + AIR_GAP
        height = z_seat + FACE_T + 2 * s.clearance + GROOVE_D + RIM_T
    return Layout(s, cols, rows, resolution, inner_w, inner_h, outer_w, outer_h,
                  face_w, face_h, face_center_y, z_lip, z_seat, height)


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _manifold():
    import manifold3d
    return manifold3d


def rounded_rect(width, height, radius):
    m = _manifold()
    radius = min(radius, width / 2 - 1e-3, height / 2 - 1e-3)
    core = m.CrossSection.square((width - 2 * radius, height - 2 * radius), center=True)
    return core.offset(radius, m.JoinType.Round, quality=64)


def _prism(section, z0, z1):
    m = _manifold()
    return m.Manifold.extrude(section, z1 - z0).translate((0, 0, z0))


def mask_section(mask, x0, y_top, cell):
    """Return a CrossSection covering the True cells of a 2D mask.

    Row 0 is the top of the image (largest y); column 0 is at ``x0``.
    """
    m = _manifold()
    contours = []
    for row in range(mask.shape[0]):
        line = np.concatenate([[False], mask[row], [False]])
        changes = np.flatnonzero(line[1:] != line[:-1])
        y1 = y_top - row * cell
        y0 = y1 - cell
        for start, end in zip(changes[::2], changes[1::2]):
            xa, xb = x0 + start * cell, x0 + end * cell
            contours.append([(xa, y0), (xb, y0), (xb, y1), (xa, y1)])
    if not contours:
        return m.CrossSection()
    return m.CrossSection(contours)


def mesh_arrays(solid):
    mesh = solid.to_mesh()
    vertices = np.asarray(mesh.vert_properties)[:, :3].astype(float)
    faces = np.asarray(mesh.tri_verts).astype(np.int64)
    return vertices, faces


# ---------------------------------------------------------------------------
# Face panel
# ---------------------------------------------------------------------------

@dataclass
class FacePart:
    name: str
    slot: int
    solid: object   # manifold3d.Manifold, print frame


def build_face(layout, labels, targets, background_slot):
    """Build the face panel parts in the print frame (front at z = 0).

    ``labels`` is the logo label grid (rows x cols). ``targets`` maps each
    color index to (slot, name), or None for background. Returns a list of
    FaceParts: one per logo slot, the diffuser, and the background.
    """
    m = _manifold()
    cell = layout.resolution
    x0 = -layout.cols * cell / 2
    y_top = layout.face_center_y + layout.rows * cell / 2

    slot_masks, names = {}, {}
    for index, target in enumerate(targets):
        if target is None:
            continue
        slot, name = target
        mask = labels == index
        if not mask.any():
            continue
        slot_masks[slot] = slot_masks.get(slot, np.zeros_like(mask)) | mask
        names.setdefault(slot, name)
    logo_mask = np.zeros(labels.shape, dtype=bool)
    for mask in slot_masks.values():
        logo_mask |= mask
    if not logo_mask.any():
        raise ValueError("No logo area is left to glow; map at least one color to a slot.")

    mirror = (1.0, 0.0)
    footprint = rounded_rect(layout.face_w, layout.face_h,
                             max(INNER_RADIUS - layout.settings.clearance, 1.0))
    footprint = footprint.translate((0, layout.face_center_y))
    logo_section = mask_section(logo_mask, x0, y_top, cell)

    parts = []
    for slot in sorted(slot_masks):
        section = mask_section(slot_masks[slot], x0, y_top, cell).mirror(mirror)
        parts.append(FacePart(names[slot], slot, _prism(section, 0, COLOR_T)))
    diffuser = _prism(logo_section.mirror(mirror), COLOR_T, COLOR_T + DIFFUSER_T)
    parts.append(FacePart("Diffuser", white_slot(), diffuser))

    border = footprint - logo_section
    bumps = []
    if layout.settings.mount == MOUNT_SNAP:
        cuts, bumps = _snap_tab_geometry(layout)
        border = border - cuts
    background = _prism(border.mirror(mirror), 0, FACE_T)
    for bump in bumps:
        background += bump.mirror((1.0, 0.0, 0.0))
    parts.append(FacePart("Background", background_slot, background))
    return parts


def _side_frame(layout, side):
    """Map (along, inward) edge coordinates of a face side to assembly x, y.

    Returns (to_xy, along_axis, outward) for the side.
    """
    hw, hh, cy = layout.face_w / 2, layout.face_h / 2, layout.face_center_y
    frames = {
        "bottom": (lambda t, n: (t, cy - hh + n), (1, 0), (0, -1)),
        "top": (lambda t, n: (t, cy + hh - n), (1, 0), (0, 1)),
        "left": (lambda t, n: (-hw + n, cy + t), (0, 1), (-1, 0)),
        "right": (lambda t, n: (hw - n, cy + t), (0, 1), (1, 0)),
    }
    return frames[side]


def _snap_tab_geometry(layout):
    """Return (cuts, bumps) for the face's spring tabs, assembly frame.

    ``cuts`` is a CrossSection removed from the face border: for each tab a
    slot parallel to the edge and an end cut through the edge, leaving a
    cantilever beam. ``bumps`` are solids (print-frame z) on each beam's free
    end that reach past the face edge.
    """
    m = _manifold()
    contours, bumps = [], []
    profile = m.CrossSection([[
        (-0.2, 0.0), (0.0, 0.0), (SNAP_BUMP, SNAP_BUMP),
        (SNAP_BUMP, FACE_T - SNAP_LEAD), (0.0, FACE_T), (-0.2, FACE_T),
    ]])
    for side, center, half in layout.snap_tabs():
        to_xy, along, outward = _side_frame(layout, side)

        def rect(t0, t1, n0, n1):
            return [to_xy(t0, n0), to_xy(t1, n0), to_xy(t1, n1), to_xy(t0, n1)]

        start, end = center - half, center + half
        contours.append(rect(start, end, SNAP_BEAM, SNAP_BEAM + SNAP_SLOT))
        contours.append(rect(start, start + SNAP_SLOT, -1.0, SNAP_BEAM + SNAP_SLOT))

        # Profile axes: u = outward, v = print z; extruded along w = edge.
        bump = m.Manifold.extrude(profile, SNAP_BUMP_L)
        t0 = start + SNAP_SLOT + 1.0
        ex, ey = to_xy(t0, 0.0)
        ax, ay = along
        ox, oy = outward
        bump = bump.transform([
            [ox, 0.0, ax, ex],
            [oy, 0.0, ay, ey],
            [0.0, 1.0, 0.0, 0.0],
        ])
        bumps.append(bump)
    # Normalize orientation, so every contour adds area.
    sections = [m.CrossSection([c]) if _area(c) > 0 else m.CrossSection([c[::-1]])
                for c in contours]
    return m.CrossSection.batch_boolean(sections, m.OpType.Add), bumps


def _area(points):
    x = np.array([p[0] for p in points])
    y = np.array([p[1] for p in points])
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def face_preview(labels, colors_by_index, dim_center):
    """Render the face lit from behind, as seen from the front."""
    image = np.zeros(labels.shape + (3,), dtype=float)
    for index, color in colors_by_index.items():
        image[labels == index] = np.array(color, dtype=float) * 0.85 + 255 * 0.15
    if dim_center:
        rows, cols = labels.shape
        yy, xx = np.mgrid[0:rows, 0:cols]
        edge = np.minimum.reduce([xx, cols - 1 - xx, yy, rows - 1 - yy]).astype(float)
        closeness = edge / max(edge.max(), 1)
        image *= (1 - 0.35 * closeness)[..., None]
    return np.clip(np.round(image), 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Enclosure
# ---------------------------------------------------------------------------

def _chamfered_band(outer, inset, z0, z1, chamfer):
    """Solid band inside ``outer`` that protrudes ``inset`` inward.

    The band has a 45-degree underside starting at z0 and is flat on top at
    z1, so it prints without supports.
    """
    m = _manifold()
    inner = outer.offset(-inset, m.JoinType.Round, quality=64)
    block = _prism(outer, z0, z1)
    thin = 0.01
    funnel = m.Manifold.batch_hull([
        _prism(outer, z0 - thin, z0),
        _prism(inner, z0 + chamfer - thin, z0 + chamfer),
    ])
    cutter = funnel + _prism(inner, z0 + chamfer - thin, z1 + 1)
    return block - cutter


def build_enclosure(layout):
    """Build the enclosure in the assembly frame (back panel on the bed)."""
    m = _manifold()
    s = layout.settings
    cavity = rounded_rect(layout.inner_w, layout.inner_h, INNER_RADIUS)
    outer = rounded_rect(layout.outer_w, layout.outer_h, INNER_RADIUS + s.wall)
    box = _prism(outer, 0, layout.height) - _prism(cavity, BACK_T, layout.height + 1)

    # Lip over the strip channel.
    box += _chamfered_band(cavity, STRIP_LIP, layout.z_lip,
                           layout.z_lip + STRIP_LIP + LIP_T, STRIP_LIP)

    if s.mount in (MOUNT_LEDGE, MOUNT_SNAP):
        box += _chamfered_band(cavity, LEDGE_W, layout.z_seat - LEDGE_T - LEDGE_W,
                               layout.z_seat, LEDGE_W)
    if s.mount == MOUNT_SNAP:
        # Groove the bumps click into; its top is 45 degrees and sits just
        # above the bumps' 45-degree tops, leaving SNAP_PLAY of lift.
        groove = cavity.offset(SNAP_GROOVE, m.JoinType.Round, quality=64)
        z_top = layout.z_seat + FACE_T - SNAP_GROOVE - s.clearance + SNAP_PLAY
        z_bottom = layout.z_seat + 0.5
        thin = 0.01
        cut = _prism(groove, z_bottom, z_top)
        cut += m.Manifold.batch_hull([
            _prism(groove, z_top - thin, z_top),
            _prism(cavity, z_top + SNAP_GROOVE - thin, z_top + SNAP_GROOVE),
        ])
        x0, x1 = layout.pry_notch
        depth = min(PRY_D, s.wall - 0.8)
        notch = m.CrossSection.square((x1 - x0, depth + 1)).translate(
            (x0, -layout.inner_h / 2 - depth))
        cut += _prism(notch, layout.z_seat, layout.height + 1)
        box -= cut
    elif s.mount == MOUNT_SLIDE:
        slot_h = FACE_T + 2 * s.clearance
        grooves = rounded_rect(layout.inner_w + 2 * GROOVE_D, layout.inner_h + 2 * GROOVE_D,
                               INNER_RADIUS + GROOVE_D)
        thin = 0.01
        cut = _prism(grooves, layout.z_seat, layout.z_seat + slot_h)
        cut += m.Manifold.batch_hull([
            _prism(grooves, layout.z_seat + slot_h - thin, layout.z_seat + slot_h),
            _prism(cavity, layout.z_seat + slot_h + GROOVE_D - thin,
                   layout.z_seat + slot_h + GROOVE_D),
        ])
        # Open the front wall from the groove floor upwards.
        front = m.CrossSection.square((layout.inner_w + 2 * GROOVE_D, s.wall + GROOVE_D + 1))
        front = front.translate((-(layout.inner_w / 2 + GROOVE_D),
                                 -layout.outer_h / 2 - 1))
        cut += _prism(front, layout.z_seat, layout.height + 1)
        box -= cut

    hole = m.Manifold.cylinder(s.wall + 2, CABLE_D / 2, quality=48)
    hole = hole.rotate((-90, 0, 0)).translate(
        (-layout.inner_w / 2 + INNER_RADIUS + CABLE_D,
         -layout.outer_h / 2 - 1,
         BACK_T + s.strip_width / 2))
    return box - hole


# ---------------------------------------------------------------------------
# Project generation
# ---------------------------------------------------------------------------

H3C_BASE_COLORS = ["#FFFFFF", "#0090DA", "#E24585", "#FCE300", "#000000"]
H3C_BASE_NAMES = ["White", "Cyan", "Magenta", "Yellow", "Black"]


@dataclass
class LightBoxResult:
    lines: list
    model_path: object
    preview_path: object
    notes_path: object
    layout: Layout
    merges: list       # [(slot, [color hex, ...]), ...]


def _slot_targets(analysis, mapping, method, physical, slot_colors):
    """Return per-color (slot, part name) targets, the slot list, and recipes."""
    slots = [FilamentSlot(color.upper()) for color in slot_colors]
    targets, recipes = [], {}
    mixed_colors = [index for index, target in enumerate(mapping) if target == TARGET_MIXED]
    if mixed_colors:
        filaments = [parse_filament(f"{name}:{color}:1")
                     for name, color in zip(H3C_BASE_NAMES, slot_colors)]
        planned = plan_mixed_recipes([analysis.colors[i].rgb for i in mixed_colors], filaments)
        for position, (index, (components, ratios)) in enumerate(zip(mixed_colors, planned)):
            slot = physical + 1 + position
            slots.append(FilamentSlot(analysis.colors[index].hex, components, ratios))
            recipes[slot] = (index, components, ratios)
    mixed_slot = {index: physical + 1 + position for position, index in enumerate(mixed_colors)}
    for index, target in enumerate(mapping):
        color = analysis.colors[index]
        if target == TARGET_BACKGROUND:
            targets.append(None)
        elif target == TARGET_MIXED:
            targets.append((mixed_slot[index], f"Logo {color.hex} (mixed)"))
        else:
            targets.append((target, f"Logo slot {target}"))
    return targets, slots, recipes


def generate_light_box(image_path, out, profile, box, method=DIRECT, ams_units=None,
                       slot_colors=None, mapping=None, background=None,
                       image_name=None):
    """Generate a two-plate light box project, a backlit preview, and notes."""
    check_color_method(profile, method)
    physical = profile.physical_slots(ams_units)
    if method == MIXED and physical != len(H3C_BASE_COLORS):
        raise ValueError("The mixed color method needs the five H3C base filaments.")

    image = Image.open(image_path)
    image.load()
    analysis = analyze_logo(image)
    if background is not None and not 0 <= background < len(analysis.colors):
        raise ValueError("The chosen background color does not exist in this logo.")
    if mapping is None:
        mapping, _ = default_mapping(analysis, method, physical, background)
    validate_mapping(mapping, analysis, method, physical)
    if slot_colors is None:
        slot_colors = (list(H3C_BASE_COLORS) if method == MIXED
                       else default_slot_colors(analysis, mapping, physical))
    if len(slot_colors) != physical:
        raise ValueError(f"Give a color for each of the {physical} filament slots.")

    layout = plan_layout(box, image.width, image.height)
    profile.check_fits(layout.outer_w, layout.outer_h, "enclosure")
    profile.check_fits(layout.face_w, layout.face_h, "face panel")

    labels = label_logo(image, analysis, layout.cols, layout.rows)
    targets, slots, recipes = _slot_targets(analysis, mapping, method, physical, slot_colors)
    face_parts = build_face(layout, labels, targets, black_slot(physical))
    enclosure = build_enclosure(layout)

    def part(name, solid, slot):
        vertices, faces = mesh_arrays(solid)
        return Part(name, vertices, faces, extruder=slot)

    face = ProjectObject("Face panel", [part(p.name, p.solid, p.slot) for p in face_parts],
                         plate=1, extruder=black_slot(physical))
    box_object = ProjectObject("Enclosure", [part("Enclosure", enclosure, white_slot())],
                               plate=2, extruder=white_slot())

    name = Path(image_name or image_path).name
    out = Path(out)
    model_path = Path(f"{out}.3mf")
    preview_path = Path(f"{out}_preview.png")
    notes_path = Path(f"{out}_light_box.txt")
    write_project(model_path, [face, box_object], profile, slots, LAYER_HEIGHT,
                  f"{name} light box", plate_names={1: "Face panel", 2: "Enclosure"})

    preview_colors = {}
    for index, target in enumerate(targets):
        if target is not None:
            slot = target[0]
            preview_colors[index] = (analysis.colors[index].rgb if slot > physical
                                     else parse_hex(slots[slot - 1].color))
    Image.fromarray(face_preview(labels, preview_colors, layout.dim_center)).save(preview_path)

    merges = [
        (slot, [analysis.colors[i].hex for i in members])
        for slot, members in sorted(merged_groups(mapping, analysis).items())
    ]
    lines = light_box_notes(name, profile, physical, ams_units, method, layout,
                            analysis, mapping, slots, recipes, merges)
    notes_path.write_text("\n".join(lines) + "\n")
    return LightBoxResult(lines, model_path, preview_path, notes_path, layout, merges)


def light_box_notes(name, profile, physical, ams_units, method, layout, analysis,
                    mapping, slots, recipes, merges):
    s = layout.settings
    units = f", {ams_units} AMS" if profile.slots_per_ams else ""
    lines = [
        f"Light box for {name}",
        f"Printer: {profile.name} ({physical} filament slots{units})",
        f"Color method: {'mixed H3C colors' if method == MIXED else 'one filament per color'}",
        f"Enclosure: {layout.outer_w:.1f} x {layout.outer_h:.1f} x {layout.height:.1f} mm "
        f"(plate 2)",
        f"Face panel: {layout.face_w:.1f} x {layout.face_h:.1f} x {FACE_T:g} mm "
        "(plate 1, printed front side down)",
        "",
        "Filament slots:",
    ]
    for number in range(1, physical + 1):
        colors = [analysis.colors[i].hex for i, t in enumerate(mapping) if t == number]
        if method == MIXED:
            role = H3C_BASE_NAMES[number - 1] + " base"
        elif number == white_slot():
            role = "White: diffuser and enclosure"
        elif number == black_slot(physical):
            role = "Black: opaque background"
        else:
            role = "Translucent logo filament" if colors else "Unused"
        if number == white_slot() and method == MIXED:
            role += ", diffuser and enclosure"
        if number == black_slot(physical) and method == MIXED:
            role += ", opaque background"
        if colors:
            role += f" (logo {', '.join(colors)})"
        lines.append(f"  Slot {number} {slots[number - 1].color}: {role}")
    for slot, (index, components, ratios) in recipes.items():
        mix = ", ".join(
            f"{H3C_BASE_NAMES[int(c) - 1]} {float(r):.0%}"
            for c, r in zip(components.split(","), ratios.split(",")))
        lines.append(f"  Mixed slot {slot} {analysis.colors[index].hex}: {mix}")
    background = [analysis.colors[i].hex for i, t in enumerate(mapping) if t == TARGET_BACKGROUND]
    if background:
        lines.append(f"  Background (black): logo {', '.join(background)}")

    lines += ["", "LED strip (edge-lit):",
              f"  Use a {s.strip_width} mm wide strip and cut it to about "
              f"{layout.strip_length:.0f} mm (the inner perimeter).",
              "  Stick it to the inner walls under the lip, LEDs facing inward. Bend it "
              "around the rounded corners, or cut it and use corner connectors.",
              "  Start and end it at the cable hole in the bottom wall, near the left corner "
              "(seen from the front)."]

    lines += ["", "Assembly:"]
    if s.mount == MOUNT_SNAP:
        lines.append("  Press the face panel into the opening, front side out, until the "
                     "spring tabs click into the groove.")
        lines.append("  To take it out, put a flat screwdriver in the notch in the bottom "
                     "wall and lever the face up.")
    elif s.mount == MOUNT_LEDGE:
        lines.append("  Drop the face panel into the opening, front side out. It rests on "
                     "the inner ledge.")
    else:
        lines.append("  Slide the face panel, front side out, into the grooves through the "
                     "open front wall.")
    lines.append(f"  Fit clearance: {s.clearance:g} mm per side.")

    warnings = []
    for slot, colors in merges:
        warnings.append(f"Logo colors {', '.join(colors)} share slot {slot} and print as one color.")
    if layout.dim_center:
        warnings.append("The box is wide compared to its depth; the center of the face may "
                        "look dimmer than the edges.")
    if method == MIXED:
        warnings.append("Mixed colors are estimated for front lighting and may look darker "
                        "or more saturated when lit from behind. Print a test swatch first.")
    if warnings:
        lines += ["", "Warnings:"] + [f"  - {warning}" for warning in warnings]
    return lines
