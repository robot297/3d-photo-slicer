import io
import json
import re
import unittest
import xml.etree.ElementTree as ET
import zipfile

import numpy as np

from filament_painter.bambu_project import (
    H3C,
    P2S,
    PLATE_GAP_RATIO,
    FilamentSlot,
    Part,
    ProjectObject,
    printer_profile,
    write_project,
)


def cube(size, offset=(0, 0, 0)):
    corners = np.array([[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)],
                       dtype=float) * size + offset
    faces = np.array([
        [0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
        [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5],
    ])
    return corners, faces


class PrinterProfileTests(unittest.TestCase):
    def test_h3c_has_five_slots_and_its_plate(self):
        self.assertEqual(H3C.physical_slots(), 5)
        self.assertEqual((H3C.plate_width, H3C.plate_depth), (330, 320))
        self.assertTrue(H3C.supports_mixing)

    def test_p2s_has_four_slots_per_ams(self):
        self.assertEqual(P2S.physical_slots(1), 4)
        self.assertEqual(P2S.physical_slots(2), 8)
        self.assertEqual((P2S.plate_width, P2S.plate_depth), (256, 256))
        self.assertFalse(P2S.supports_mixing)

    def test_p2s_rejects_zero_or_missing_ams_units(self):
        for units in (0, None, 1.5, True, 5):
            with self.subTest(units=units), self.assertRaisesRegex(ValueError, "AMS"):
                P2S.physical_slots(units)

    def test_unknown_printer_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "supported printer"):
            printer_profile("x1c")

    def test_plate_fit_check_names_the_limit(self):
        P2S.check_fits(256, 200, "enclosure")
        with self.assertRaisesRegex(ValueError, "256 × 256"):
            P2S.check_fits(260, 200, "enclosure")
        H3C.check_fits(260, 200, "enclosure")

    def test_second_plate_sits_to_the_right_of_the_first(self):
        self.assertEqual(H3C.plate_origin(1, 2), (0.0, 0.0))
        x, y = H3C.plate_origin(2, 2)
        self.assertAlmostEqual(x, 330 * (1 + PLATE_GAP_RATIO))
        self.assertEqual(y, 0)


class ProjectWriterTests(unittest.TestCase):
    def write(self, objects, profile=H3C, slots=None):
        slots = slots or [FilamentSlot(color) for color in
                          ["#FFFFFF", "#FF0000", "#0000FF", "#00FF00", "#000000"]]
        buffer = io.BytesIO()
        write_project(buffer, objects, profile, slots, 0.2, "Test",
                      plate_names={1: "Face", 2: "Enclosure"})
        return zipfile.ZipFile(io.BytesIO(buffer.getvalue()))

    def two_plate_objects(self, black_slot=5):
        a_vertices, a_faces = cube(10)
        b_vertices, b_faces = cube(10, (10, 0, 0))
        c_vertices, c_faces = cube(40)
        face = ProjectObject("Face", [
            Part("Red", a_vertices, a_faces, extruder=2),
            Part("Black", b_vertices, b_faces, extruder=black_slot),
        ], plate=1)
        box = ProjectObject("Enclosure", [Part("Box", c_vertices, c_faces, extruder=1)],
                            plate=2)
        return [face, box]

    def test_two_plate_project_structure(self):
        with self.write(self.two_plate_objects()) as project:
            settings = ET.fromstring(project.read("Metadata/model_settings.config"))
            root = ET.fromstring(project.read("3D/3dmodel.model"))
            names = project.namelist()

        self.assertIn("3D/Objects/object_1.model", names)
        self.assertIn("3D/Objects/object_2.model", names)
        plates = settings.findall("plate")
        self.assertEqual(len(plates), 2)
        plate_objects = [
            [instance.find("metadata[@key='object_id']").get("value")
             for instance in plate.findall("model_instance")]
            for plate in plates
        ]
        self.assertEqual(plate_objects, [["3"], ["5"]])

        parts = {
            part.find("metadata[@key='name']").get("value"):
                part.find("metadata[@key='extruder']").get("value")
            for part in settings.iter("part")
        }
        self.assertEqual(parts, {"Red": "2", "Black": "5", "Box": "1"})

        ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
        components = root.findall(".//m:object[@id='3']/m:components/m:component", ns)
        self.assertEqual(len(components), 2)

    def test_objects_are_centered_on_their_plates(self):
        with self.write(self.two_plate_objects()) as project:
            root = project.read("3D/3dmodel.model").decode()
        transforms = re.findall(r'<item objectid="\d+"[^>]*transform="([^"]+)"', root)
        offsets = [tuple(map(float, value.split()[9:11])) for value in transforms]
        # Face spans x 0..20, y 0..10; enclosure spans 0..40 in x and y.
        self.assertAlmostEqual(offsets[0][0], 165 - 10)
        self.assertAlmostEqual(offsets[0][1], 160 - 5)
        plate_two_x, _ = H3C.plate_center(2, 2)
        self.assertAlmostEqual(offsets[1][0], plate_two_x - 20)
        self.assertAlmostEqual(offsets[1][1], 160 - 20)

    def test_p2s_project_has_no_mixed_settings(self):
        slots = [FilamentSlot(c) for c in ["#FFFFFF", "#FF0000", "#0000FF", "#000000"]]
        with self.write(self.two_plate_objects(black_slot=2)[:1], P2S, slots) as project:
            settings = json.loads(project.read("Metadata/project_settings.config"))
        self.assertEqual(settings["printer_model"], "Bambu Lab P2S")
        self.assertEqual(len(settings["filament_colour"]), 4)
        self.assertNotIn("filament_is_mixed", settings)

    def test_mixed_slots_are_rejected_on_p2s(self):
        slots = [FilamentSlot("#FFFFFF"), FilamentSlot("#808080", "1,4", "0.5,0.5")]
        with self.assertRaisesRegex(ValueError, "mixed"):
            self.write(self.two_plate_objects(black_slot=2)[:1], P2S, slots)

    def test_part_slots_must_exist(self):
        objects = self.two_plate_objects()
        objects[0].parts[0].extruder = 9
        with self.assertRaisesRegex(ValueError, "slot"):
            self.write(objects)


if __name__ == "__main__":
    unittest.main()
