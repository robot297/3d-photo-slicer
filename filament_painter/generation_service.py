"""Application service for generating filament-painter print files."""

import base64
import io
import math
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from . import light_box
from .bambu_project import printer_profile
from .image_modes import (
    MAX_H3C_MIXED_FILAMENTS,
    MIN_H3C_MIXED_FILAMENTS,
    generate,
    generate_cmyk,
    generate_h3c,
    parse_filament,
)


MAX_OUTPUT_PIXELS = 500_000


@dataclass
class GenerationResult:
    preview: str
    swaps: str
    details_heading: str
    download_label: str
    result_hint: str
    download_name: str
    archive: bytes


def _number(settings, key, minimum, maximum):
    value = settings.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key.replace('_', ' ').capitalize()} must be a number.")
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{key.replace('_', ' ').capitalize()} must be between {minimum} and {maximum}.")
    return float(value)


def _optional_number(settings, key, default, minimum, maximum):
    if key not in settings:
        return float(default)
    return _number(settings, key, minimum, maximum)


def generate_output(payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid request data.")
    output_type = payload.get("output_type", "image")
    if output_type == "light_box":
        return _generate_light_box(payload)
    if output_type != "image":
        raise ValueError("Choose a supported output type.")
    image_data = payload.get("image")
    if not isinstance(image_data, str):
        raise ValueError("Choose an image file.")
    image_bytes = base64.b64decode(image_data, validate=True)
    if len(image_bytes) > 20 * 1024 * 1024:
        raise ValueError("Image must be 20 MB or smaller.")

    filename = Path(str(payload.get("filename", "image"))).name
    stem = Path(filename).stem
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "image"
    settings = payload.get("settings")
    if not isinstance(settings, dict):
        raise ValueError("Invalid print settings.")
    width = _number(settings, "width", 1, 500)
    resolution = _number(settings, "resolution", 0.05, 2)
    layer_height = _number(settings, "layer_height", 0.01, 1)
    base = _number(settings, "base", 0.01, 10)
    max_height = _number(settings, "max_height", 0.02, 20)
    if base >= max_height:
        raise ValueError("Base height must be smaller than max height.")

    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image_width, image_height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("The selected file is not a supported image.") from exc

    pixel_width = max(2, round(width / resolution))
    pixel_height = max(2, round(image_height * pixel_width / image_width))
    if pixel_width * pixel_height > MAX_OUTPUT_PIXELS:
        raise ValueError(
            "These settings would create too many pixels. Increase resolution "
            "or reduce the print width.")

    raw_filaments = payload.get("filaments")
    color_mode = payload.get("color_mode", "tonal")
    if color_mode not in ("tonal", "cmyk", "h3c"):
        raise ValueError("Choose a supported color mode.")
    color_rendering = payload.get("color_rendering", "dithered")
    if color_rendering not in ("dithered", "solid"):
        raise ValueError("Choose a supported multi-color rendering style.")
    if not isinstance(raw_filaments, list):
        raise ValueError("Filament settings are missing.")
    if color_mode == "cmyk" and len(raw_filaments) != 4:
        raise ValueError("Dithered multi-material mode needs exactly four filaments.")
    if color_mode == "h3c" and len(raw_filaments) != 5:
        raise ValueError(
            "H3C color mixing needs five base filaments in White, Cyan, "
            "Magenta, Yellow, Black order.")
    h3c_max_colors = payload.get(
        "h3c_max_colors", MAX_H3C_MIXED_FILAMENTS)
    if color_mode == "h3c" and (
        isinstance(h3c_max_colors, bool)
        or not isinstance(h3c_max_colors, int)
        or not MIN_H3C_MIXED_FILAMENTS <= h3c_max_colors <= MAX_H3C_MIXED_FILAMENTS
    ):
        raise ValueError(
            "H3C mixed colors must be an integer between "
            f"{MIN_H3C_MIXED_FILAMENTS} and {MAX_H3C_MIXED_FILAMENTS}.")
    if color_mode == "tonal" and not 2 <= len(raw_filaments) <= 16:
        raise ValueError("The tonal stack needs between 2 and 16 filaments.")
    filaments = []
    for item in raw_filaments:
        if not isinstance(item, dict):
            raise ValueError("Invalid filament settings.")
        name = str(item.get("name", "")).strip()
        color = str(item.get("color", ""))
        td = item.get("td")
        if not name or len(name) > 40 or ":" in name:
            raise ValueError("Filament names must be 1–40 characters and cannot contain colons.")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"Invalid color for filament {name}.")
        if isinstance(td, bool) or not isinstance(td, (int, float)) or not math.isfinite(td) or not 0.01 <= td <= 100:
            raise ValueError(f"Transmission distance for {name} must be between 0.01 and 100 mm.")
        filaments.append(parse_filament(f"{name}:{color}:{td}"))

    if color_mode == "h3c" and (
        pixel_width * resolution > 330 or pixel_height * resolution > 320
    ):
        raise ValueError("H3C projects must fit within its 330 × 320 mm build area.")

    swap_at = payload.get("swap_at")
    if color_mode == "tonal" and swap_at is not None:
        if not isinstance(swap_at, list) or len(swap_at) != len(filaments) - 1:
            raise ValueError(f"Enter exactly {len(filaments) - 1} custom swap heights.")
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or not base <= value <= max_height
               for value in swap_at):
            raise ValueError(f"Swap heights must be between {base:g} and {max_height:g} mm.")

    with tempfile.TemporaryDirectory(prefix="filament-painter-") as workdir:
        work = Path(workdir)
        image_path = work / f"{stem}{Path(filename).suffix}"
        image_path.write_bytes(image_bytes)
        output = work / stem
        if color_mode == "cmyk":
            lines, model_path, preview_path, notes_path = generate_cmyk(
                image_path, output, width, resolution, layer_height, base,
                max_height, filaments, bool(settings.get("invert", False)),
                filename, color_rendering)
            archive_files = (model_path, preview_path, notes_path)
            details_heading = "Surface color assignments"
            download_label = "Download multi-material 3MF bundle (.zip)"
            result_hint = (
                f"Open the 3MF in Bambu Studio and assign its four materials to "
                f"matching AMS filaments. Rendering: {color_rendering}. The 3MF "
                "contains colored regions, not printer-specific AMS slot assignments.")
        elif color_mode == "h3c":
            lines, model_path, preview_path, notes_path = generate_h3c(
                image_path, output, width, resolution, layer_height, base,
                max_height, filaments, bool(settings.get("invert", False)),
                filename, h3c_max_colors)
            archive_files = (model_path, preview_path, notes_path)
            details_heading = "H3C mixed-color recipes"
            download_label = "Download H3C mixed-color 3MF bundle (.zip)"
            result_hint = (
                "Open the project in Bambu Studio with the Bambu Lab H3C selected. "
                "Check the White/Cyan/Magenta/Yellow/Black assignments and confirm "
                "mixed-color sublayers are enabled. H3C mixes can span a continuous "
                f"color range, but this project is quantized to up to {h3c_max_colors} "
                "target colors. Generated ratios are estimates "
                "and may need calibration.")
        else:
            lines, model_path, preview_path, notes_path, _ = generate(
                image_path, output, width, resolution, layer_height, base,
                max_height, filaments, swap_at,
                bool(settings.get("invert", False)), filename)
            archive_files = (model_path, preview_path, notes_path)
            details_heading = "Filament changes"
            download_label = "Download STL, preview, and swap list (.zip)"
            result_hint = (
                "Import the STL into Bambu Studio and set up AMS color changes "
                "using the swap list.")
        preview_data = base64.b64encode(preview_path.read_bytes()).decode("ascii")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in archive_files:
                archive.write(path, path.name)

    return GenerationResult(
        preview=preview_data,
        swaps="\n".join(lines),
        details_heading=details_heading,
        download_label=download_label,
        result_hint=result_hint,
        download_name=f"{stem}_filament_painter.zip",
        archive=buffer.getvalue(),
    )


# ---------------------------------------------------------------------------
# Light box
# ---------------------------------------------------------------------------

def _logo_upload(payload):
    """Decode and check an uploaded PNG logo. Returns (bytes, filename, stem)."""
    if not isinstance(payload, dict):
        raise ValueError("Invalid request data.")
    image_data = payload.get("image")
    if not isinstance(image_data, str):
        raise ValueError("Choose a PNG logo.")
    image_bytes = base64.b64decode(image_data, validate=True)
    if len(image_bytes) > 20 * 1024 * 1024:
        raise ValueError("Image must be 20 MB or smaller.")
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("The selected file is not a readable PNG image.") from exc
    if image_format != "PNG":
        raise ValueError("The logo must be a PNG image.")
    filename = Path(str(payload.get("filename", "logo.png"))).name
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).stem).strip("._") or "logo"
    return image_bytes, filename, stem


def _printer_and_method(settings):
    profile = printer_profile(settings.get("printer", "h3c"))
    method = settings.get("color_method", light_box.DIRECT)
    light_box.check_color_method(profile, method)
    ams_units = settings.get("ams_units") if profile.slots_per_ams else None
    physical = profile.physical_slots(ams_units)
    return profile, method, ams_units, physical


def _background_choice(settings, analysis):
    if "background" not in settings:
        return analysis.proposed_background
    background = settings["background"]
    if background is None:
        return None
    if (isinstance(background, bool) or not isinstance(background, int)
            or not 0 <= background < len(analysis.colors)):
        raise ValueError("The chosen background color does not exist in this logo.")
    return background


def analyze_logo_output(payload):
    """Analyze a logo and propose a color mapping for the chosen printer."""
    image_bytes, _, _ = _logo_upload(payload)
    settings = payload.get("light_box", {})
    if not isinstance(settings, dict):
        raise ValueError("Invalid light box settings.")
    profile, method, _, physical = _printer_and_method(settings)
    with Image.open(io.BytesIO(image_bytes)) as image:
        image.load()
        analysis = light_box.analyze_logo(image)
    background = _background_choice(settings, analysis)
    mapping, merges = light_box.default_mapping(analysis, method, physical, background)
    if method == light_box.MIXED:
        slot_colors = list(light_box.H3C_BASE_COLORS)
    else:
        slot_colors = light_box.default_slot_colors(analysis, mapping, physical)
    hex_of = {color.index: color.hex for color in analysis.colors}
    return {
        "colors": [
            {"index": color.index, "color": color.hex, "share": round(color.share, 4)}
            for color in analysis.colors
        ],
        "has_transparency": analysis.has_transparency,
        "proposed_background": analysis.proposed_background,
        "background": background,
        "printer": profile.key,
        "color_method": method,
        "slot_count": physical,
        "slot_colors": slot_colors,
        "mapping": mapping,
        "merges": [{"from": hex_of[a], "into": hex_of[b]} for a, b in merges],
    }


def _light_box_settings(settings):
    if not isinstance(settings, dict):
        raise ValueError("Invalid light box settings.")
    strip_width = settings.get("strip_width", 10)
    if isinstance(strip_width, bool) or strip_width not in light_box.STRIP_WIDTHS:
        raise ValueError("Strip width must be 8, 10, or 12 mm.")
    mount = settings.get("mount", light_box.MOUNT_SNAP)
    if mount not in light_box.MOUNTS:
        raise ValueError("Choose a supported face mount (snap-in, drop-in ledge, or slide-in slot).")
    return light_box.BoxSettings(
        box_width=_number(settings, "box_width", 40, 400),
        wall=_optional_number(settings, "wall_thickness", light_box.DEFAULT_WALL, 1.6, 6),
        strip_width=int(strip_width),
        mount=mount,
        clearance=_optional_number(settings, "clearance", light_box.DEFAULT_CLEARANCE, 0.05, 1),
    )


def _slot_colors(settings, physical):
    colors = settings.get("slots")
    if colors is None:
        return None
    if not isinstance(colors, list) or len(colors) != physical:
        raise ValueError(f"Give a color for each of the {physical} filament slots.")
    for number, color in enumerate(colors, start=1):
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"Invalid color for filament slot {number}.")
    return colors


def _generate_light_box(payload):
    image_bytes, filename, stem = _logo_upload(payload)
    settings = payload.get("light_box")
    if not isinstance(settings, dict):
        raise ValueError("Invalid light box settings.")
    profile, method, ams_units, physical = _printer_and_method(settings)
    box = _light_box_settings(settings)
    slot_colors = _slot_colors(settings, physical)
    mapping = settings.get("mapping")

    with tempfile.TemporaryDirectory(prefix="filament-painter-") as workdir:
        work = Path(workdir)
        image_path = work / f"{stem}.png"
        image_path.write_bytes(image_bytes)
        with Image.open(image_path) as image:
            image.load()
            analysis = light_box.analyze_logo(image)
        background = _background_choice(settings, analysis)
        result = light_box.generate_light_box(
            image_path, work / stem, profile, box, method, ams_units,
            slot_colors, mapping, background, filename)
        preview_data = base64.b64encode(result.preview_path.read_bytes()).decode("ascii")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in (result.model_path, result.preview_path, result.notes_path):
                archive.write(path, path.name)

    return GenerationResult(
        preview=preview_data,
        swaps="\n".join(result.lines),
        details_heading="Light box notes",
        download_label="Download light box project, preview, and notes (.zip)",
        result_hint=(
            f"Open the 3MF in Bambu Studio with the {profile.name} selected. Plate 1 "
            "holds the face panel and plate 2 the enclosure. Check the filament slot "
            "assignments before slicing."),
        download_name=f"{stem}_light_box.zip",
        archive=buffer.getvalue(),
    )
