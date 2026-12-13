import base64
import io
import json
import re
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PIL import Image

from filament_painter.generation_service import analyze_logo_output, generate_output
from filament_painter.image_modes import _paint_color_code, parse_filament, plan_mixed_recipes


H3C_FILAMENTS = [
    {"name": name, "color": color, "td": 1}
    for name, color in [
        ("White", "#FFFFFF"),
        ("Cyan", "#0090DA"),
        ("Magenta", "#E24585"),
        ("Yellow", "#FCE300"),
        ("Black", "#000000"),
    ]
]


def image_payload(colors, size=(4, 4)):
    image = Image.new("RGB", size)
    image.putdata(colors)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def settings():
    return {
        "width": 8,
        "resolution": 1,
        "layer_height": 0.1,
        "base": 0.2,
        "max_height": 1.0,
    }


class GenerationServiceTests(unittest.TestCase):
    def setUp(self):
        self.colors = [
            (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0),
            (0, 255, 255), (255, 0, 255), (255, 255, 255), (0, 0, 0),
            (255, 128, 0), (128, 0, 255), (0, 128, 255), (128, 255, 0),
            (255, 0, 128), (0, 255, 128), (128, 128, 128), (64, 64, 64),
        ]
        image_colors = [
            self.colors[(row // 2) * 4 + column // 2]
            for row in range(8)
            for column in range(8)
        ]
        self.payload = {
            "filename": "test.png",
            "image": image_payload(image_colors, (8, 8)),
            "settings": settings(),
        }

    def test_h3c_creates_a_mixed_color_bambu_project(self):
        result = generate_output({
            **self.payload,
            "color_mode": "h3c",
            "filaments": H3C_FILAMENTS,
        })

        with zipfile.ZipFile(io.BytesIO(result.archive)) as bundle:
            with zipfile.ZipFile(io.BytesIO(bundle.read("test.3mf"))) as project:
                root_model = project.read("3D/3dmodel.model")
                model = project.read("3D/Objects/object_1.model")
                model_settings = project.read("Metadata/model_settings.config")
                project_settings = json.loads(
                    project.read("Metadata/project_settings.config")
                )

        ET.fromstring(root_model)
        ET.fromstring(model)
        ET.fromstring(model_settings)
        paint_codes = re.findall(rb'paint_color="([^"]+)"', model)
        self.assertTrue(paint_codes)
        self.assertIn(b"2C", paint_codes)
        self.assertIn(b"3C", paint_codes)
        self.assertIn(b"3FC", paint_codes)
        self.assertEqual(len(project_settings["filament_colour"]), 21)
        self.assertEqual(
            project_settings["filament_colour"][:5],
            [filament["color"] for filament in H3C_FILAMENTS],
        )
        self.assertEqual(project_settings["printer_model"], "Bambu Lab H3C")
        self.assertEqual(project_settings["enable_mixed_color_sublayer"], "1")
        self.assertEqual(len(project_settings["filament_mixed_components"]), 21)
        self.assertEqual(len(project_settings["filament_mixed_sublayer_ratios"]), 21)

        mixed_slots = [
            (components, ratios)
            for components, ratios in zip(
                project_settings["filament_mixed_components"],
                project_settings["filament_mixed_sublayer_ratios"],
            )
            if components
        ]
        self.assertEqual(len(mixed_slots), 16)
        for components, ratios in mixed_slots:
            self.assertTrue(all(1 <= int(slot) <= 5 for slot in components.split(",")))
            self.assertTrue(all(float(ratio) > 0 for ratio in ratios.split(",")))
            self.assertAlmostEqual(
                sum(map(float, ratios.split(","))),
                1.0,
            )

    def test_h3c_supports_64_mixed_slots_and_extended_paint_codes(self):
        colors = [
            (index * 53 % 256, index * 97 % 256, index * 193 % 256)
            for index in range(64)
        ]
        result = generate_output({
            **self.payload,
            "image": image_payload(colors, (8, 8)),
            "color_mode": "h3c",
            "filaments": H3C_FILAMENTS,
        })

        with zipfile.ZipFile(io.BytesIO(result.archive)) as bundle:
            with zipfile.ZipFile(io.BytesIO(bundle.read("test.3mf"))) as project:
                model = project.read("3D/Objects/object_1.model")
                project_settings = json.loads(
                    project.read("Metadata/project_settings.config")
                )

        mixed_count = sum(value == "1" for value in project_settings["filament_is_mixed"])
        self.assertEqual(mixed_count, 64)
        self.assertEqual(len(project_settings["filament_colour"]), 69)
        self.assertIn(b'paint_color="6FFFFC"', model)
        self.assertEqual(_paint_color_code(18), "0FC")
        self.assertEqual(_paint_color_code(69), "6FFFFC")

    def test_h3c_respects_selected_maximum_mixed_colors(self):
        colors = [
            (index * 53 % 256, index * 97 % 256, index * 193 % 256)
            for index in range(64)
        ]
        result = generate_output({
            **self.payload,
            "image": image_payload(colors, (8, 8)),
            "color_mode": "h3c",
            "h3c_max_colors": 16,
            "filaments": H3C_FILAMENTS,
        })
        self.assertIn("up to 16 target colors", result.result_hint)

        with zipfile.ZipFile(io.BytesIO(result.archive)) as bundle:
            with zipfile.ZipFile(io.BytesIO(bundle.read("test.3mf"))) as project:
                project_settings = json.loads(
                    project.read("Metadata/project_settings.config")
                )

        mixed_count = sum(value == "1" for value in project_settings["filament_is_mixed"])
        self.assertEqual(mixed_count, 16)

    def test_h3c_rejects_mixed_color_limits_outside_16_to_64(self):
        for limit in (15, 65, 16.5, True):
            with self.subTest(limit=limit), self.assertRaisesRegex(
                ValueError, "between 16 and 64"
            ):
                generate_output({
                    **self.payload,
                    "color_mode": "h3c",
                    "h3c_max_colors": limit,
                    "filaments": H3C_FILAMENTS,
                })

    def test_h3c_recipe_ratios_are_not_limited_to_five_percent_steps(self):
        filaments = [
            parse_filament(f"{item['name']}:{item['color']}:1")
            for item in H3C_FILAMENTS
        ]
        _, ratio_text = plan_mixed_recipes([(123, 67, 211)], filaments)[0]
        ratios = [float(value) for value in ratio_text.split(",")]

        self.assertAlmostEqual(sum(ratios), 1.0)
        self.assertTrue(any(abs(ratio * 20 - round(ratio * 20)) > 1e-3 for ratio in ratios))

    def test_h3c_recipe_solver_handles_identical_black_filaments(self):
        filaments = [
            parse_filament(f"Black {index}:#000000:1")
            for index in range(5)
        ]
        _, ratio_text = plan_mixed_recipes([(0, 0, 0)], filaments)[0]
        ratios = [float(value) for value in ratio_text.split(",")]

        self.assertEqual(len(ratios), 5)
        self.assertTrue(all(ratio > 0 for ratio in ratios))
        self.assertAlmostEqual(sum(ratios), 1.0)

    def test_h3c_requires_five_base_filaments(self):
        with self.assertRaisesRegex(ValueError, "five base filaments"):
            generate_output({
                **self.payload,
                "color_mode": "h3c",
                "filaments": H3C_FILAMENTS[:4],
            })

    def test_h3c_rejects_images_larger_than_the_build_area(self):
        oversized = {
            **self.payload,
            "color_mode": "h3c",
            "filaments": H3C_FILAMENTS,
            "settings": {**settings(), "width": 400},
        }
        with self.assertRaisesRegex(ValueError, "330"):
            generate_output(oversized)

    def test_h3c_only_creates_mixed_slots_for_colors_in_the_image(self):
        limited_palette = {
            **self.payload,
            "image": image_payload([(255, 0, 0)] * 8 + [(0, 0, 255)] * 8),
            "color_mode": "h3c",
            "filaments": H3C_FILAMENTS,
        }
        result = generate_output(limited_palette)

        with zipfile.ZipFile(io.BytesIO(result.archive)) as bundle:
            with zipfile.ZipFile(io.BytesIO(bundle.read("test.3mf"))) as project:
                project_settings = json.loads(
                    project.read("Metadata/project_settings.config")
                )

        mixed_count = sum(value == "1" for value in project_settings["filament_is_mixed"])
        self.assertGreater(mixed_count, 0)
        self.assertLess(mixed_count, 16)
        self.assertEqual(len(project_settings["filament_colour"]), 5 + mixed_count)

    def test_h3c_image_project_matches_golden_files(self):
        """H3C image mode output must stay byte-identical across refactors."""
        result = generate_output({
            **self.payload,
            "color_mode": "h3c",
            "filaments": H3C_FILAMENTS,
        })
        golden_dir = Path(__file__).parent / "data" / "h3c_image_golden"
        golden = {path.name.replace("__", "/"): path.read_bytes()
                  for path in golden_dir.iterdir()}

        with zipfile.ZipFile(io.BytesIO(result.archive)) as bundle:
            with zipfile.ZipFile(io.BytesIO(bundle.read("test.3mf"))) as project:
                written = {name: project.read(name) for name in project.namelist()}

        self.assertEqual(sorted(written), sorted(golden))
        for name, content in golden.items():
            with self.subTest(file=name):
                self.assertEqual(written[name], content)

    def test_four_material_mode_still_writes_standard_3mf(self):
        result = generate_output({
            **self.payload,
            "color_mode": "cmyk",
            "filaments": [
                {"name": str(index), "color": color, "td": 1}
                for index, color in enumerate(
                    ["#00FFFF", "#FF00FF", "#FFFF00", "#000000"]
                )
            ],
        })

        with zipfile.ZipFile(io.BytesIO(result.archive)) as bundle:
            with zipfile.ZipFile(io.BytesIO(bundle.read("test.3mf"))) as project:
                model = project.read("3D/3dmodel.model")

        self.assertIn(b"<basematerials", model)
        self.assertNotIn(b"paint_color=", model)


def logo_png(size=(120, 80), transparent=True):
    """A two-color logo (red ellipse, blue rectangle) with anti-aliased edges."""
    from PIL import ImageDraw
    big = Image.new("RGBA", (size[0] * 4, size[1] * 4),
                    (0, 0, 0, 0) if transparent else (255, 255, 255, 255))
    draw = ImageDraw.Draw(big)
    draw.ellipse((40, 40, 220, 280), fill=(220, 30, 40, 255))
    draw.rectangle((260, 60, 440, 260), fill=(20, 60, 200, 255))
    buffer = io.BytesIO()
    big.resize(size, Image.LANCZOS).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class LightBoxServiceTests(unittest.TestCase):
    def payload(self, **light_box):
        return {
            "output_type": "light_box",
            "filename": "brand logo.png",
            "image": logo_png(),
            "light_box": {"printer": "h3c", "color_method": "direct",
                          "box_width": 140, **light_box},
        }

    def test_analysis_reports_colors_and_proposes_a_mapping(self):
        result = analyze_logo_output(self.payload())
        self.assertEqual(len(result["colors"]), 2)
        self.assertTrue(result["has_transparency"])
        self.assertIsNone(result["proposed_background"])
        self.assertEqual(result["slot_count"], 5)
        self.assertEqual(sorted(result["mapping"]), [2, 3])
        self.assertEqual(len(result["slot_colors"]), 5)
        self.assertEqual(result["merges"], [])

    def test_analysis_plans_merges_for_small_printers(self):
        payload = self.payload(printer="p2s", ams_units=1)
        payload["image"] = logo_png()
        result = analyze_logo_output(payload)
        self.assertEqual(result["slot_count"], 4)
        self.assertEqual(result["merges"], [])
        # An opaque logo adds white; with the border as background it still fits.
        payload["image"] = logo_png(transparent=False)
        result = analyze_logo_output(payload)
        self.assertEqual(result["mapping"][result["background"]], "background")

    def test_generates_a_light_box_bundle(self):
        result = generate_output(self.payload(mount="slide", strip_width=12))
        self.assertEqual(result.download_name, "brand_logo_light_box.zip")
        self.assertIn("Light box for brand logo.png", result.swaps)
        with zipfile.ZipFile(io.BytesIO(result.archive)) as bundle:
            self.assertEqual(sorted(bundle.namelist()), [
                "brand_logo.3mf", "brand_logo_light_box.txt", "brand_logo_preview.png"])

    def test_user_mapping_and_slot_colors_are_used(self):
        analysis = analyze_logo_output(self.payload())
        result = generate_output(self.payload(
            mapping=[2, 2],
            slots=["#FFFFFF", "#AA0000", "#00AA00", "#0000AA", "#000000"]))
        self.assertIn("Slot 2 #AA0000", result.swaps)
        self.assertIn("share slot 2", result.swaps)
        self.assertEqual(len(analysis["colors"]), 2)

    def test_rejections(self):
        cases = [
            ({"printer": "x1"}, "supported printer"),
            ({"printer": "p2s", "ams_units": 0}, "AMS units"),
            ({"printer": "p2s", "ams_units": 1, "color_method": "mixed"}, "needs the H3C"),
            ({"color_method": "rainbow"}, "direct or mixed"),
            ({"box_width": 20}, "Box width must be between"),
            ({"box_width": 400}, "does not fit"),
            ({"strip_width": 9}, "Strip width"),
            ({"mount": "glue"}, "face mount"),
            ({"clearance": 2}, "Clearance must be between"),
            ({"wall_thickness": 1}, "Wall thickness must be between"),
            ({"slots": ["#FFFFFF"]}, "each of the 5 filament slots"),
            ({"slots": ["#FFFFFF", "red", "#000000", "#000000", "#000000"]}, "slot 2"),
            ({"mapping": [2]}, "each of the 2 logo colors"),
            ({"mapping": [2, 9]}, "only slots 1 to 5"),
            ({"mapping": ["background", "background"]}, "No logo area"),
            ({"background": 7}, "background color does not exist"),
        ]
        for settings, message in cases:
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, message):
                generate_output(self.payload(**settings))

    def test_non_png_logo_is_rejected(self):
        payload = self.payload()
        buffer = io.BytesIO()
        Image.new("RGB", (10, 10)).save(buffer, format="JPEG")
        payload["image"] = base64.b64encode(buffer.getvalue()).decode("ascii")
        with self.assertRaisesRegex(ValueError, "must be a PNG"):
            generate_output(payload)
        payload["image"] = base64.b64encode(b"not an image").decode("ascii")
        with self.assertRaisesRegex(ValueError, "readable PNG"):
            analyze_logo_output(payload)

    def test_unknown_output_type_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "output type"):
            generate_output({"output_type": "poster"})


if __name__ == "__main__":
    unittest.main()
