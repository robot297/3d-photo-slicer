import unittest

import numpy as np
from PIL import Image, ImageDraw

from filament_painter.bambu_project import H3C, P2S
from filament_painter.light_box import (
    BACKGROUND,
    check_color_method,
    MIXED,
    DIRECT,
    analyze_logo,
    default_mapping,
    label_logo,
    merge_closest,
    validate_mapping,
)


def drawn_logo(size=(240, 160), background=(255, 255, 255, 255), shapes=None):
    """Draw shapes at 4x size and scale down so edges are anti-aliased."""
    big = Image.new("RGBA", (size[0] * 4, size[1] * 4), background)
    draw = ImageDraw.Draw(big)
    for kind, box, color in shapes or []:
        box = [value * 4 for value in box]
        getattr(draw, kind)(box, fill=color)
    return big.resize(size, Image.LANCZOS)


THREE_COLOR = [
    ("ellipse", (20, 20, 120, 140), (220, 30, 40, 255)),
    ("rectangle", (140, 30, 220, 130), (20, 60, 200, 255)),
]


class LogoAnalysisTests(unittest.TestCase):
    def test_three_color_anti_aliased_logo_reports_three_colors(self):
        analysis = analyze_logo(drawn_logo(shapes=THREE_COLOR))
        self.assertEqual(len(analysis.colors), 3)
        hexes = {color.hex for color in analysis.colors}
        self.assertIn("#FFFFFF", hexes)
        self.assertAlmostEqual(sum(color.share for color in analysis.colors), 1.0)
        reds = [c for c in analysis.colors if c.rgb[0] > 150 and c.rgb[1] < 100]
        self.assertEqual(len(reds), 1)

    def test_opaque_logo_proposes_the_border_color_as_background(self):
        analysis = analyze_logo(drawn_logo(shapes=THREE_COLOR))
        self.assertFalse(analysis.has_transparency)
        background = analysis.colors[analysis.proposed_background]
        self.assertEqual(background.hex, "#FFFFFF")

    def test_transparent_logo_reports_background_not_as_a_color(self):
        logo = drawn_logo(background=(0, 0, 0, 0), shapes=THREE_COLOR[:1])
        analysis = analyze_logo(logo)
        self.assertTrue(analysis.has_transparency)
        self.assertIsNone(analysis.proposed_background)
        self.assertEqual(len(analysis.colors), 1)

    def test_label_grid_marks_transparent_cells_as_background(self):
        logo = drawn_logo(background=(0, 0, 0, 0), shapes=THREE_COLOR[:1])
        analysis = analyze_logo(logo)
        labels = label_logo(logo, analysis, 60, 40)
        self.assertEqual(labels.shape, (40, 60))
        self.assertEqual(labels[0, 0], BACKGROUND)
        self.assertEqual(labels[20, 17], 0)

    def test_fully_transparent_logo_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no visible pixels"):
            analyze_logo(Image.new("RGBA", (10, 10), (0, 0, 0, 0)))

    def test_analysis_is_deterministic(self):
        logo = drawn_logo(shapes=THREE_COLOR)
        self.assertEqual(analyze_logo(logo), analyze_logo(logo))


FOUR_COLOR = [
    ("rectangle", (10, 10, 60, 150), (230, 30, 30, 255)),     # red
    ("rectangle", (70, 10, 120, 150), (200, 60, 40, 255)),    # red-orange
    ("rectangle", (130, 10, 180, 150), (30, 60, 220, 255)),   # blue
    ("rectangle", (190, 10, 230, 150), (40, 170, 60, 255)),   # green
]


class ColorAssignmentTests(unittest.TestCase):
    def setUp(self):
        self.logo = drawn_logo(background=(0, 0, 0, 0), shapes=FOUR_COLOR)
        self.analysis = analyze_logo(self.logo)

    def test_four_colors_detected(self):
        self.assertEqual(len(self.analysis.colors), 4)

    def test_direct_on_h3c_gives_each_color_its_own_slot_when_they_fit(self):
        three = drawn_logo(background=(0, 0, 0, 0), shapes=FOUR_COLOR[1:])
        analysis = analyze_logo(three)
        mapping, merges = default_mapping(analysis, DIRECT, 5)
        self.assertEqual(sorted(mapping), [2, 3, 4])
        self.assertEqual(merges, [])

    def test_four_color_logo_on_one_ams_merges_down_to_two(self):
        mapping, merges = default_mapping(self.analysis, DIRECT, 4)
        self.assertEqual(sorted(set(mapping)), [2, 3])
        self.assertEqual(len(merges), 2)
        hex_of = {c.index: c.hex for c in self.analysis.colors}
        merged_pairs = {frozenset((hex_of[a], hex_of[b])) for a, b in merges}
        # The two reds are the closest pair, so they are merged first.
        red, orange = "#E61E1E", "#C83C28"
        self.assertIn(frozenset((red, orange)), merged_pairs)

    def test_larger_color_survives_a_merge(self):
        colors = self.analysis.colors
        kept, merges = merge_closest(colors, len(colors) - 1)
        source, into = merges[0]
        share = {c.index: c.share for c in colors}
        self.assertGreaterEqual(share[into], share[source])
        self.assertEqual(kept[source], into)

    def test_mixed_method_maps_every_logo_color_to_mixed(self):
        mapping, merges = default_mapping(self.analysis, MIXED, 5)
        self.assertEqual(mapping, ["mixed"] * 4)
        self.assertEqual(merges, [])

    def test_background_choice_overrides_the_proposal(self):
        opaque = analyze_logo(drawn_logo(shapes=THREE_COLOR))
        not_white = next(c.index for c in opaque.colors if c.hex != "#FFFFFF")
        mapping, _ = default_mapping(opaque, DIRECT, 5, background=not_white)
        self.assertEqual(mapping[not_white], "background")
        white = next(c.index for c in opaque.colors if c.hex == "#FFFFFF")
        self.assertIsInstance(mapping[white], int)

    def test_mixed_method_is_rejected_on_the_p2s(self):
        check_color_method(H3C, MIXED)
        check_color_method(H3C, DIRECT)
        check_color_method(P2S, DIRECT)
        with self.assertRaisesRegex(ValueError, "needs the H3C"):
            check_color_method(P2S, MIXED)
        with self.assertRaisesRegex(ValueError, "direct or mixed"):
            check_color_method(H3C, "cmyk")

    def test_direct_mapping_never_uses_the_reserved_slots(self):
        for slots in (4, 5, 8):
            mapping, _ = default_mapping(self.analysis, DIRECT, slots)
            self.assertTrue(all(1 < target < slots for target in mapping))

    def test_mapping_validation(self):
        validate_mapping([2, 3, 2, "background"], self.analysis, DIRECT, 4)
        with self.assertRaisesRegex(ValueError, "each of the 4"):
            validate_mapping([2, 3], self.analysis, DIRECT, 4)
        with self.assertRaisesRegex(ValueError, "only slots 1 to 4"):
            validate_mapping([2, 3, 5, 2], self.analysis, DIRECT, 4)
        with self.assertRaisesRegex(ValueError, "direct"):
            validate_mapping(["mixed", 2, 2, 2], self.analysis, DIRECT, 4)
        with self.assertRaisesRegex(ValueError, "slot, mixed, or background"):
            validate_mapping([True, 2, 2, 2], self.analysis, DIRECT, 4)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Geometry and generation
# ---------------------------------------------------------------------------

import io as _io
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path

import manifold3d

from filament_painter.light_box import (
    BACK_T,
    COLOR_T,
    DIFFUSER_T,
    FACE_T,
    GROOVE_D,
    LEDGE_W,
    LIP_T,
    SNAP_BUMP,
    SNAP_BUMP_L,
    SNAP_PLAY,
    SNAP_SLOT,
    SNAP_BEAM,
    PRY_D,
    STRIP_LIP,
    BoxSettings,
    build_enclosure,
    build_face,
    face_preview,
    generate_light_box,
    mesh_arrays,
    plan_layout,
    rounded_rect,
)


def is_closed(solid):
    """Every edge of the exported mesh is shared by exactly two triangles."""
    vertices, faces = mesh_arrays(solid)
    edges = Counter()
    for a, b, c in faces:
        for edge in ((a, b), (b, c), (c, a)):
            edges[tuple(sorted(edge))] += 1
    return solid.status().name == "NoError" and set(edges.values()) == {2}


def point_filled(section, x, y, size=0.2):
    probe = manifold3d.CrossSection.square((size, size), center=True).translate((x, y))
    return (section ^ probe).area() > 1e-9


def face_for(logo, settings, targets=None):
    analysis = analyze_logo(logo)
    layout = plan_layout(settings, logo.width, logo.height)
    labels = label_logo(logo, analysis, layout.cols, layout.rows)
    targets = targets or [(2 + i, f"Logo {i}") for i in range(len(analysis.colors))]
    return layout, labels, build_face(layout, labels, targets, 5)


TRANSPARENT_THREE = dict(background=(0, 0, 0, 0), shapes=THREE_COLOR)


class FaceGeometryTests(unittest.TestCase):
    def setUp(self):
        self.logo = drawn_logo(**TRANSPARENT_THREE)
        self.layout, self.labels, self.parts = face_for(self.logo, BoxSettings(150, mount="ledge"))
        self.by_name = {part.name: part for part in self.parts}

    def test_every_part_is_watertight(self):
        self.assertEqual(len(self.parts), 4)   # two logo slots, diffuser, background
        for part in self.parts:
            with self.subTest(part=part.name):
                self.assertTrue(is_closed(part.solid))

    def test_background_hole_edges_match_logo_part_vertices(self):
        def front_points(solid):
            vertices, _ = mesh_arrays(solid)
            front = vertices[np.abs(vertices[:, 2]) < 1e-6][:, :2]
            return {tuple(np.round(point, 5)) for point in front}

        logo_points = set()
        for part in self.parts[:2]:
            logo_points |= front_points(part.solid)
        background = front_points(self.by_name["Background"].solid)
        half_w = self.layout.cols * self.layout.resolution / 2 + 1e-4
        half_h = self.layout.rows * self.layout.resolution / 2 + 1e-4
        inner = {p for p in background if abs(p[0]) <= half_w and abs(p[1]) <= half_h}
        self.assertTrue(inner)
        self.assertLessEqual(inner, logo_points)

    def test_parts_have_the_planned_layers(self):
        for part in self.parts:
            low, high = np.array(part.solid.bounding_box()).reshape(2, 3)[:, 2]
            expected = {
                "Diffuser": (COLOR_T, COLOR_T + DIFFUSER_T),
                "Background": (0, FACE_T),
            }.get(part.name, (0, COLOR_T))
            with self.subTest(part=part.name):
                self.assertAlmostEqual(low, expected[0], places=5)
                self.assertAlmostEqual(high, expected[1], places=5)

    def test_parts_cover_the_full_face_footprint(self):
        front = sum(part.solid.volume() / COLOR_T for part in self.parts[:2])
        front += self.by_name["Background"].solid.volume() / FACE_T
        footprint = rounded_rect(self.layout.face_w, self.layout.face_h, 8 - 0.25).area()
        self.assertAlmostEqual(front, footprint, delta=footprint * 1e-6)
        diffuser = self.by_name["Diffuser"].solid.volume() / DIFFUSER_T
        logo = sum(part.solid.volume() / COLOR_T for part in self.parts[:2])
        self.assertAlmostEqual(diffuser, logo, delta=1e-6 * logo)

    def test_logo_is_mirrored_for_front_down_printing(self):
        # The red ellipse is on the left of the logo; printed face down it
        # must sit on the right (+x) of the print.
        red = self.parts[[p.slot for p in self.parts].index(2)]
        analysis = analyze_logo(self.logo)
        self.assertGreater(analysis.colors[0].rgb[0], 150)
        x_low, _, _, x_high, _, _ = red.solid.bounding_box()
        self.assertGreater((x_low + x_high) / 2, 0)

    def test_preview_matches_grid_and_background_is_black(self):
        image = face_preview(self.labels, {0: (220, 30, 40), 1: (20, 60, 200)}, False)
        self.assertEqual(image.shape[:2], self.labels.shape)
        self.assertTrue((image[self.labels == BACKGROUND] == 0).all())
        self.assertTrue((image[self.labels == 0].sum(axis=-1) > 0).all())


ALL_MOUNTS = [BoxSettings(150, mount=mount) for mount in ("snap", "ledge", "slide")]


def downward_steep(vertices, faces, limit=45):
    tri = vertices[faces]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    return tri.mean(axis=1), normals[:, 2] < -np.cos(np.radians(limit)) - 0.02


class EnclosureTests(unittest.TestCase):
    def setUp(self):
        self.logo = drawn_logo(**TRANSPARENT_THREE)

    def layout(self, settings):
        return plan_layout(settings, self.logo.width, self.logo.height)

    def test_enclosure_is_closed_with_one_cable_hole(self):
        for settings in ALL_MOUNTS:
            with self.subTest(mount=settings.mount):
                enclosure = build_enclosure(self.layout(settings))
                self.assertTrue(is_closed(enclosure))
                self.assertEqual(enclosure.genus(), 1)

    def test_opening_and_strip_ledge_match_the_inputs(self):
        for strip in (8, 10, 12):
            with self.subTest(strip=strip):
                layout = self.layout(BoxSettings(150, strip_width=strip))
                enclosure = build_enclosure(layout)
                self.assertAlmostEqual(layout.z_lip - BACK_T, strip + 0.5)
                channel = enclosure.slice(BACK_T + strip / 2)
                lip = enclosure.slice(layout.z_lip + STRIP_LIP + LIP_T / 2)
                self.assertFalse(point_filled(channel, layout.inner_w / 2 - 0.3, 0))
                self.assertTrue(point_filled(lip, layout.inner_w / 2 - STRIP_LIP + 0.3, 0))
                self.assertFalse(point_filled(lip, layout.inner_w / 2 - STRIP_LIP - 0.3, 0))
                low, high = np.array(enclosure.bounding_box()).reshape(2, 3)[:, :2]
                self.assertAlmostEqual(high[0] - low[0], 150, places=3)

    def test_drop_in_face_fits_the_opening_and_rests_on_the_ledge(self):
        layout = self.layout(BoxSettings(150, mount="ledge", clearance=0.3))
        self.assertAlmostEqual(layout.face_w + 0.6, layout.inner_w)
        self.assertAlmostEqual(layout.face_h + 0.6, layout.inner_h)
        enclosure = build_enclosure(layout)
        top = enclosure.slice(layout.z_seat + FACE_T / 2)
        ledge = enclosure.slice(layout.z_seat - 0.5)
        edge = layout.face_w / 2 - 1
        self.assertFalse(point_filled(top, edge, 0))     # face fits here
        self.assertTrue(point_filled(ledge, edge, 0))    # and rests on the ledge
        self.assertLess(layout.inner_w / 2 - LEDGE_W, edge)

    def test_no_downward_face_is_steeper_than_45_degrees(self):
        for settings in ALL_MOUNTS:
            with self.subTest(mount=settings.mount):
                layout = self.layout(settings)
                vertices, faces = mesh_arrays(build_enclosure(layout))
                centers, steep = downward_steep(vertices, faces)
                on_bed = centers[:, 2] < 1e-6
                cable = (np.abs(centers[:, 1] + layout.outer_h / 2) < layout.settings.wall + 0.1) \
                    & (centers[:, 2] < BACK_T + settings.strip_width / 2 + 3.5)
                self.assertFalse((steep & ~on_bed & ~cable).any())

    def test_slide_in_grooves_on_three_walls_and_open_front(self):
        layout = self.layout(BoxSettings(150, mount="slide"))
        enclosure = build_enclosure(layout)
        groove = enclosure.slice(layout.z_seat + FACE_T / 2)
        depth = layout.inner_w / 2 + GROOVE_D - 0.3
        self.assertFalse(point_filled(groove, depth, 0))                       # side groove
        self.assertFalse(point_filled(groove, 0, layout.inner_h / 2 + GROOVE_D - 0.3))  # back
        self.assertFalse(point_filled(groove, 0, -layout.outer_h / 2 + 0.3))   # open front
        self.assertTrue(point_filled(groove, layout.inner_w / 2 + GROOVE_D + 0.3, 0))
        self.assertAlmostEqual(layout.face_w, layout.inner_w + 2 * GROOVE_D - 0.5)

    def test_default_mount_is_snap_in(self):
        self.assertEqual(BoxSettings(150).mount, "snap")

    def test_snap_tabs_on_every_side_with_bumps_past_the_edge(self):
        layout, _, parts = face_for(self.logo, BoxSettings(150))
        tabs = layout.snap_tabs()
        self.assertEqual(sorted(side for side, _, _ in tabs), ["bottom", "left", "right", "top"])
        background = next(p for p in parts if p.name == "Background").solid
        reach = background.slice(1.0)     # print z inside the bump's flat part
        hw, hh = layout.face_w / 2, layout.face_h / 2
        for side, center, half in tabs:
            bump_mid = center - half + SNAP_SLOT + 1.0 + SNAP_BUMP_L / 2
            far = center + half - 1.0
            outside = SNAP_BUMP - 0.15
            point, miss = {
                "right": ((hw + outside, bump_mid), (hw + outside, far)),
                "left": ((-hw - outside, bump_mid), (-hw - outside, far)),
                "top": ((bump_mid, hh + outside), (far, hh + outside)),
                "bottom": ((bump_mid, -hh - outside), (far, -hh - outside)),
            }[side]
            with self.subTest(side=side):
                # The face prints mirrored, so flip x to look in the print frame.
                self.assertTrue(point_filled(reach, -point[0], point[1], 0.1))
                self.assertFalse(point_filled(reach, -miss[0], miss[1], 0.1))

    def test_snap_groove_takes_the_bumps_and_holds_the_face(self):
        settings = BoxSettings(150)
        layout = self.layout(settings)
        enclosure = build_enclosure(layout)
        wall = layout.inner_w / 2
        c = settings.clearance
        # Along the bump's 45-degree top, the bump tip reaches q into the wall.
        for rise in (0.1, SNAP_BUMP / 2, SNAP_BUMP - 0.1):
            z = layout.z_seat + FACE_T - rise
            q = rise - c
            if q <= 0:
                continue
            with self.subTest(rise=rise):
                self.assertFalse(point_filled(enclosure.slice(z), wall + q - 0.02, 0, 0.02))
                lifted = enclosure.slice(z + SNAP_PLAY + 0.15)
                self.assertTrue(point_filled(lifted, wall + q - 0.02, 0, 0.02))
        flat = enclosure.slice(layout.z_seat + 1.6)
        self.assertFalse(point_filled(flat, wall + SNAP_BUMP - c - 0.05, 0, 0.05))

    def test_snap_tab_slots_lie_over_the_ledge(self):
        from filament_painter.light_box import _side_frame
        layout = self.layout(BoxSettings(150))
        ledge = build_enclosure(layout).slice(layout.z_seat - 0.3)
        for side, center, half in layout.snap_tabs():
            to_xy, _, _ = _side_frame(layout, side)
            for t in (center - half, center, center + half):
                for n in (0.0, SNAP_BEAM, SNAP_BEAM + SNAP_SLOT):
                    with self.subTest(side=side, t=t, n=n):
                        self.assertTrue(point_filled(ledge, *to_xy(t, n), 0.05))

    def test_pry_notch_in_the_bottom_wall(self):
        layout = self.layout(BoxSettings(150))
        enclosure = build_enclosure(layout)
        x0, x1 = layout.pry_notch
        z = layout.z_seat + 0.2           # below the snap groove
        section = enclosure.slice(z)
        y = -layout.inner_h / 2 - 1.0
        self.assertFalse(point_filled(section, (x0 + x1) / 2, y, 0.1))
        self.assertTrue(point_filled(section, x0 - 3, y, 0.1))
        self.assertTrue(point_filled(section, (x0 + x1) / 2, -layout.inner_h / 2 - PRY_D - 0.4, 0.1))
        for side, center, half in layout.snap_tabs():
            if side == "bottom":
                self.assertLess(center + half, x0)

    def test_snap_face_prints_without_supports(self):
        layout, _, parts = face_for(self.logo, BoxSettings(150))
        for part in parts:
            vertices, faces = mesh_arrays(part.solid)
            centers, steep = downward_steep(vertices, faces)
            on_bed = centers[:, 2] < 1e-6
            interior = np.isin(np.round(centers[:, 2], 6),
                               np.round([COLOR_T, COLOR_T + DIFFUSER_T], 6))
            with self.subTest(part=part.name):
                self.assertTrue(is_closed(part.solid))
                # Only the bed and the diffuser resting on the logo layer face down.
                self.assertFalse((steep & ~on_bed & ~interior).any())


WIDE_LOGO = dict(size=(300, 100), background=(0, 0, 0, 0), shapes=[
    ("rectangle", (20, 20, 140, 80), (220, 30, 40, 255)),
    ("rectangle", (160, 20, 280, 80), (20, 60, 200, 255)),
])


class LightBoxGenerationTests(unittest.TestCase):
    def generate(self, logo, profile=None, settings=None, **kwargs):
        from filament_painter.bambu_project import H3C
        workdir = tempfile.TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        path = Path(workdir.name) / "logo.png"
        logo.save(path)
        return generate_light_box(path, Path(workdir.name) / "logo", profile or H3C,
                                  settings or BoxSettings(150), **kwargs)

    def test_project_has_face_on_plate_one_and_enclosure_on_plate_two(self):
        result = self.generate(drawn_logo(**TRANSPARENT_THREE))
        with zipfile.ZipFile(result.model_path) as project:
            config = ET.fromstring(project.read("Metadata/model_settings.config"))
        objects = {o.get("id"): o.find("metadata[@key='name']").get("value")
                   for o in config.findall("object")}
        plates = [[objects[i.find("metadata[@key='object_id']").get("value")]
                   for i in plate.findall("model_instance")]
                  for plate in config.findall("plate")]
        self.assertEqual(plates, [["Face panel"], ["Enclosure"]])
        extruders = {p.find("metadata[@key='name']").get("value"):
                     p.find("metadata[@key='extruder']").get("value")
                     for p in config.iter("part")}
        self.assertEqual(extruders["Background"], "5")
        self.assertEqual(extruders["Diffuser"], "1")
        self.assertEqual(extruders["Enclosure"], "1")
        self.assertEqual(sorted(v for k, v in extruders.items() if k.startswith("Logo")),
                         ["2", "3"])
        self.assertTrue(result.preview_path.exists())

    def test_mixed_method_creates_one_mixed_slot_per_logo_color(self):
        import json
        result = self.generate(drawn_logo(**TRANSPARENT_THREE), method="mixed")
        with zipfile.ZipFile(result.model_path) as project:
            settings = json.loads(project.read("Metadata/project_settings.config"))
        self.assertEqual(settings["filament_is_mixed"], ["0"] * 5 + ["1"] * 2)
        self.assertEqual(settings["enable_mixed_color_sublayer"], "1")
        self.assertTrue(any("Mixed slot 6" in line for line in result.lines))

    def test_mixed_method_on_p2s_is_rejected(self):
        from filament_painter.bambu_project import P2S
        with self.assertRaisesRegex(ValueError, "needs the H3C"):
            self.generate(drawn_logo(**TRANSPARENT_THREE), P2S, method="mixed", ams_units=1)

    def test_box_too_wide_for_the_p2s_but_fine_for_the_h3c(self):
        from filament_painter.bambu_project import H3C, P2S
        logo = drawn_logo(**WIDE_LOGO)
        with self.assertRaisesRegex(ValueError, "256 × 256"):
            self.generate(logo, P2S, BoxSettings(260), ams_units=1)
        result = self.generate(logo, H3C, BoxSettings(260))
        self.assertTrue(result.model_path.exists())

    def test_merges_are_reported_in_the_notes(self):
        from filament_painter.bambu_project import P2S
        logo = drawn_logo(background=(0, 0, 0, 0), shapes=FOUR_COLOR)
        result = self.generate(logo, P2S, ams_units=1)
        self.assertEqual(len(result.merges), 1)
        notes = result.notes_path.read_text()
        self.assertIn("share slot", notes)

    def test_notes_give_the_strip_length(self):
        result = self.generate(drawn_logo(**TRANSPARENT_THREE), settings=BoxSettings(150))
        layout = result.layout
        r = 8.0
        expected = 2 * (layout.inner_w + layout.inner_h) - 8 * r + 2 * np.pi * r
        self.assertAlmostEqual(layout.strip_length, expected)
        self.assertIn(f"cut it to about {expected:.0f} mm", result.notes_path.read_text())

    def test_center_brightness_warning_only_for_wide_shallow_boxes(self):
        logo = drawn_logo(**WIDE_LOGO)
        wide = self.generate(logo, settings=BoxSettings(250, strip_width=8))
        self.assertIn("dimmer", wide.notes_path.read_text())
        small = self.generate(logo, settings=BoxSettings(120, strip_width=12))
        self.assertNotIn("dimmer", small.notes_path.read_text())
