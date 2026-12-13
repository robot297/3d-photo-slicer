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

from filament_painter import (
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


def generate_output(payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid request data.")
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
