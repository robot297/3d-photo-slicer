import base64
import io
import json
import re
import unittest
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from filament_painter import _paint_color_code, parse_filament, plan_mixed_recipes
from generation_service import generate_output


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


if __name__ == "__main__":
    unittest.main()
