"""Printer profiles and a Bambu Studio project (3MF) writer.

A project holds one or more objects. Each object sits on one plate and is made
of one or more parts. A part is a closed mesh printed with one filament slot
(its ``extruder``), and can optionally carry per-triangle paint codes.
"""

from __future__ import annotations

import html
import json
import math
import zipfile
from dataclasses import dataclass, field

import numpy as np


MAX_PAINT_SLOTS = 96

# Bambu Studio lays plates out in a grid. Each plate is offset from the
# previous one by its own size plus this fraction of it. This matches Bambu
# Studio's plate layout (LOGICAL_PART_PLATE_GAP); confirm it against a
# project saved by Bambu Studio (light box task 1.1) before relying on it.
PLATE_GAP_RATIO = 1 / 5


# ---------------------------------------------------------------------------
# Printer profiles
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PrinterProfile:
    key: str
    name: str
    printer_settings_id: str
    plate_width: float
    plate_depth: float
    supports_mixing: bool
    fixed_slots: int = 0          # physical slots built into the printer
    slots_per_ams: int = 0        # physical slots per AMS unit
    max_ams_units: int = 0
    process_inherits: str = ""
    filament_inherits: str = ""
    filament_settings_id: str = ""
    filament_id: str = ""

    def physical_slots(self, ams_units=None):
        """Return the number of physical filament slots for this printer."""
        if self.slots_per_ams == 0:
            return self.fixed_slots
        if (isinstance(ams_units, bool) or not isinstance(ams_units, int)
                or not 1 <= ams_units <= self.max_ams_units):
            raise ValueError(
                f"The {self.name} needs between 1 and {self.max_ams_units} AMS units.")
        return self.slots_per_ams * ams_units

    def plate_origin(self, plate, plate_count):
        """Return the model-space (x, y) of a 1-based plate's lower-left corner."""
        if plate == 1:
            return 0.0, 0.0
        value = math.sqrt(plate_count)
        columns = round(value) + 1 if value > round(value) else round(value)
        row, column = divmod(plate - 1, columns)
        return (column * self.plate_width * (1 + PLATE_GAP_RATIO),
                -row * self.plate_depth * (1 + PLATE_GAP_RATIO))

    def plate_center(self, plate, plate_count):
        x, y = self.plate_origin(plate, plate_count)
        return x + self.plate_width / 2, y + self.plate_depth / 2

    def check_fits(self, width, depth, what):
        """Raise ValueError if a footprint does not fit on one plate."""
        if width > self.plate_width or depth > self.plate_depth:
            raise ValueError(
                f"The {what} ({width:.1f} × {depth:.1f} mm) does not fit the "
                f"{self.name} plate of {self.plate_width:g} × {self.plate_depth:g} mm.")


H3C = PrinterProfile(
    key="h3c",
    name="Bambu Lab H3C",
    printer_settings_id="Bambu Lab H3C 0.4 nozzle",
    plate_width=330,
    plate_depth=320,
    supports_mixing=True,
    fixed_slots=5,
    process_inherits="0.20mm Standard @BBL H3C",
    filament_inherits="Bambu PLA Palette @BBL H3C",
    filament_settings_id="Bambu PLA Palette @BBL H3C",
    filament_id="GFA20",
)

# Profile names below follow Bambu Studio's naming pattern for the P2S; check
# them when opening a generated project (light box task 2.4).
P2S = PrinterProfile(
    key="p2s",
    name="Bambu Lab P2S",
    printer_settings_id="Bambu Lab P2S 0.4 nozzle",
    plate_width=256,
    plate_depth=256,
    supports_mixing=False,
    slots_per_ams=4,
    max_ams_units=4,
    process_inherits="0.20mm Standard @BBL P2S",
    filament_inherits="Bambu PLA Basic @BBL P2S",
    filament_settings_id="Bambu PLA Basic @BBL P2S",
    filament_id="GFA00",
)

PRINTERS = {profile.key: profile for profile in (H3C, P2S)}


def printer_profile(key):
    try:
        return PRINTERS[key]
    except KeyError:
        raise ValueError("Choose a supported printer (H3C or P2S).") from None


# ---------------------------------------------------------------------------
# Project contents
# ---------------------------------------------------------------------------

@dataclass
class FilamentSlot:
    color: str              # "#RRGGBB"
    components: str = ""    # mixed recipe slots, e.g. "2,4"; empty if physical
    ratios: str = ""        # mixed recipe ratios, e.g. "0.3,0.7"

    @property
    def mixed(self):
        return bool(self.components)


@dataclass
class Part:
    name: str
    vertices: np.ndarray
    faces: np.ndarray
    extruder: int | None = None       # 1-based filament slot
    paint: np.ndarray | None = None   # optional 1-based slot per triangle


@dataclass
class ProjectObject:
    name: str
    parts: list
    plate: int = 1
    extruder: int | None = None
    metadata: dict = field(default_factory=dict)

    @property
    def face_count(self):
        return sum(len(part.faces) for part in self.parts)

    def bounds(self):
        points = np.concatenate([part.vertices for part in self.parts])
        return points.min(axis=0), points.max(axis=0)


def paint_color_code(slot):
    """Encode a 1-based Bambu Studio triangle paint slot."""
    if not 1 <= slot <= MAX_PAINT_SLOTS:
        raise ValueError(
            f"Bambu Studio supports paint slots 1 through {MAX_PAINT_SLOTS}.")
    if slot == 1:
        return "4"
    if slot == 2:
        return "8"
    extension, remainder = divmod(slot - 3, 15)
    return f"{remainder:X}{'F' * extension}C"


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def project_settings(profile, slots, layer_height):
    """Return Bambu Studio project settings for a printer and filament slots."""
    count = len(slots)
    colors = [slot.color for slot in slots]
    if profile.supports_mixing:
        physical = [slot for slot in slots if not slot.mixed]
        mixed = [slot for slot in slots if slot.mixed]
        if slots[:len(physical)] != physical:
            raise ValueError("Physical filament slots must come before mixed slots.")
        return {
            "printer_model": profile.name,
            "printer_settings_id": profile.printer_settings_id,
            "printer_variant": "0.4",
            "printer_technology": "FFF",
            "print_settings_id": f"Filament Painter {profile.key.upper()}",
            "layer_height": f"{layer_height:g}",
            "enable_mixed_color_sublayer": "1" if mixed else "0",
            "filament_map_mode": "Auto For Flush",
            "filament_colour": colors,
            "filament_multi_colour": colors,
            "filament_colour_type": ["2"] * len(physical) + ["1"] * len(mixed),
            "filament_settings_id": (
                [profile.filament_settings_id] * len(physical)
                + ["Bambu PLA Palette Low Prime"] * len(mixed)
            ),
            "filament_type": ["PLA"] * count,
            "filament_vendor": ["Bambu Lab"] * count,
            "filament_is_mixed": ["1" if slot.mixed else "0" for slot in slots],
            "filament_mixed_components": [slot.components for slot in slots],
            "filament_mixed_sublayer_ratios": [slot.ratios for slot in slots],
            "filament_mixed_gradient": ["0"] * count,
            "filament_mixed_gradient_per_part": ["0"] * count,
            "filament_mixed_gradient_curve": [""] * count,
            "filament_mixed_gradient_range": [""] * count,
            "filament_map": ["1"] * count,
            "filament_volume_map": ["0"] * (count + 1),
            "filament_nozzle_map": ["0"] * (count + 1),
            "filament_self_index": [
                str(index) for index in range(1, count + 1) for _ in range(2)
            ],
            "filament_ids": [profile.filament_id] * count,
            "filament_diameter": ["1.75"] * count,
            "filament_prime_volume": ["20"] * count,
            "filament_prime_volume_nc": ["30"] * count,
        }
    if any(slot.mixed for slot in slots):
        raise ValueError(f"The {profile.name} does not support mixed colors.")
    return {
        "printer_model": profile.name,
        "printer_settings_id": profile.printer_settings_id,
        "printer_variant": "0.4",
        "printer_technology": "FFF",
        "print_settings_id": f"Filament Painter {profile.key.upper()}",
        "layer_height": f"{layer_height:g}",
        "filament_colour": colors,
        "filament_settings_id": [profile.filament_settings_id] * count,
        "filament_type": ["PLA"] * count,
        "filament_vendor": ["Bambu Lab"] * count,
        "filament_ids": [profile.filament_id] * count,
        "filament_diameter": ["1.75"] * count,
    }


def _process_settings(profile, layer_height):
    name = f"Filament Painter {profile.key.upper()}"
    return {
        "enable_support": "0",
        "from": "project",
        "inherits": profile.process_inherits,
        "layer_height": f"{layer_height:g}",
        "name": name,
        "print_settings_id": name,
        "version": "2.9.0.75",
    }


def _filament_settings(profile, slots):
    if any(slot.mixed for slot in slots):
        return {
            "filament_settings_id": ["Bambu PLA Palette Low Prime"],
            "filament_prime_volume": ["20"],
            "filament_prime_volume_nc": ["30"],
            "from": "project",
            "inherits": profile.filament_inherits,
            "name": "Bambu PLA Palette Low Prime",
            "version": "2.9.0.75",
        }
    return {
        "filament_settings_id": [profile.filament_settings_id],
        "from": "project",
        "inherits": profile.filament_inherits,
        "name": profile.filament_settings_id,
        "version": "2.9.0.75",
    }


# ---------------------------------------------------------------------------
# Writer
# ---------------------------------------------------------------------------

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    '</Types>'
)

_MODEL_HEADER = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<model unit="millimeter" xml:lang="en-US" '
    'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
    'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
    'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
)


def _rels(targets):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Target="{target}" Id="rel-{index}" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            for index, target in enumerate(targets, start=1))
        + '</Relationships>'
    )


def _component_uuid(object_index, part_index):
    return f"{object_index:04x}{part_index:04x}-b206-40ff-9872-83e8017abed1"


def _number_objects(objects):
    """Give each part a mesh id and each object an id after its parts."""
    numbered, next_id = [], 1
    for obj in objects:
        part_ids = list(range(next_id, next_id + len(obj.parts)))
        object_id = next_id + len(obj.parts)
        next_id = object_id + 1
        numbered.append((obj, object_id, part_ids))
    return numbered


def _write_object_file(archive, path, object_index, obj, part_ids):
    with archive.open(path, "w") as model:
        model.write((
            _MODEL_HEADER
            + 'requiredextensions="p"><metadata name="BambuStudio:3mfVersion">1</metadata>'
            '<resources>').encode("ascii"))
        for part_index, (part, part_id) in enumerate(zip(obj.parts, part_ids)):
            model.write((
                f'<object id="{part_id}" '
                f'p:UUID="{_component_uuid(object_index, part_index)}" type="model">'
                '<mesh><vertices>').encode("ascii"))
            vertices = np.asarray(part.vertices)
            for start in range(0, len(vertices), 4096):
                model.write("".join(
                    f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>'
                    for x, y, z in vertices[start:start + 4096]
                ).encode("ascii"))
            model.write(b'</vertices><triangles>')
            faces = np.asarray(part.faces)
            for start in range(0, len(faces), 4096):
                face_chunk = faces[start:start + 4096]
                if part.paint is None:
                    text = "".join(
                        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>'
                        for a, b, c in face_chunk)
                else:
                    text = "".join(
                        f'<triangle v1="{a}" v2="{b}" v3="{c}" '
                        f'paint_color="{paint_color_code(int(slot))}"/>'
                        for (a, b, c), slot in zip(
                            face_chunk, part.paint[start:start + 4096]))
                model.write(text.encode("ascii"))
            model.write(b'</triangles></mesh></object>')
        model.write(b'</resources><build/></model>')


def _root_model(profile, numbered, title):
    plate_count = max(obj.plate for obj, _, _ in numbered)
    resources, items = [], []
    for object_index, (obj, object_id, part_ids) in enumerate(numbered, start=1):
        components = "".join(
            f'<component p:path="/3D/Objects/object_{object_index}.model" '
            f'objectid="{part_id}" p:UUID="{_component_uuid(object_index, part_index)}" '
            'transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
            for part_index, part_id in enumerate(part_ids))
        resources.append(
            f'<object id="{object_id}" '
            f'p:UUID="{object_index:08x}-61cb-4c03-9d28-80fed5dfa1dc" type="model">'
            f'<components>{components}</components></object>')
        low, high = obj.bounds()
        center_x, center_y = profile.plate_center(obj.plate, plate_count)
        x_offset = center_x - (float(low[0]) + float(high[0])) / 2
        y_offset = center_y - (float(low[1]) + float(high[1])) / 2
        items.append(
            f'<item objectid="{object_id}" '
            f'p:UUID="{object_index + 1:08x}-b1ec-4553-aec9-835e5b724bb4" '
            f'transform="1 0 0 0 1 0 0 0 1 {x_offset:.6f} {y_offset:.6f} 0" '
            'printable="1"/>')
    return (
        _MODEL_HEADER + 'requiredextensions="p">'
        '<metadata name="Application">BambuStudio-02.09.01.70</metadata>'
        '<metadata name="BambuStudio:3mfVersion">1</metadata>'
        f'<metadata name="Title">{html.escape(title, quote=True)}</metadata>'
        f'<resources>{"".join(resources)}</resources>'
        '<build p:UUID="2c7c17d8-22b5-4d84-8835-1976022ea369">'
        f'{"".join(items)}</build></model>'
    )


def _model_settings(numbered, plate_names):
    def meta(key, value):
        return f'<metadata key="{key}" value="{html.escape(str(value), quote=True)}"/>'

    objects = []
    for obj, object_id, part_ids in numbered:
        text = f'<object id="{object_id}">' + meta("name", obj.name)
        if obj.extruder is not None:
            text += meta("extruder", obj.extruder)
        text += f'<metadata face_count="{obj.face_count}"/>'
        for part, part_id in zip(obj.parts, part_ids):
            text += f'<part id="{part_id}" subtype="normal_part">' + meta("name", part.name)
            if part.extruder is not None:
                text += meta("extruder", part.extruder)
            text += meta("matrix", "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1") + '</part>'
        objects.append(text + '</object>')

    plates = []
    plate_count = max(obj.plate for obj, _, _ in numbered)
    for plate in range(1, plate_count + 1):
        instances = "".join(
            '<model_instance>' + meta("object_id", object_id)
            + meta("instance_id", 0) + meta("identify_id", object_index)
            + '</model_instance>'
            for object_index, (obj, object_id, _) in enumerate(numbered, start=1)
            if obj.plate == plate)
        plates.append(
            '<plate>' + meta("plater_id", plate)
            + meta("plater_name", plate_names.get(plate, ""))
            + meta("locked", "false") + instances + '</plate>')
    return ('<?xml version="1.0" encoding="UTF-8"?><config>'
            + "".join(objects) + "".join(plates) + '</config>')


def write_project(path, objects, profile, slots, layer_height, title,
                  plate_names=None):
    """Write a Bambu Studio project with objects spread over plates."""
    if not objects:
        raise ValueError("A project needs at least one object.")
    plates = sorted({obj.plate for obj in objects})
    if plates != list(range(1, len(plates) + 1)):
        raise ValueError("Plates must be numbered 1, 2, ... without gaps.")
    for obj in objects:
        for part in obj.parts:
            if part.extruder is not None and not 1 <= part.extruder <= len(slots):
                raise ValueError(f"Part {part.name} uses a slot that does not exist.")

    numbered = _number_objects(objects)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _rels(["/3D/3dmodel.model"]))
        archive.writestr("3D/3dmodel.model", _root_model(profile, numbered, title))
        archive.writestr(
            "3D/_rels/3dmodel.model.rels",
            _rels([f"/3D/Objects/object_{index}.model"
                   for index in range(1, len(numbered) + 1)]))
        for object_index, (obj, _, part_ids) in enumerate(numbered, start=1):
            _write_object_file(archive, f"3D/Objects/object_{object_index}.model",
                               object_index, obj, part_ids)
        archive.writestr("Metadata/model_settings.config",
                         _model_settings(numbered, plate_names or {}))
        archive.writestr(
            "Metadata/project_settings.config",
            json.dumps(project_settings(profile, slots, layer_height), indent=2))
        archive.writestr(
            "Metadata/process_settings_1.config",
            json.dumps(_process_settings(profile, layer_height), indent=2))
        archive.writestr(
            "Metadata/filament_settings_1.config",
            json.dumps(_filament_settings(profile, slots), indent=2))
