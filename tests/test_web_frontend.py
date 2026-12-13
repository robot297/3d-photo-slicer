import base64
import io
import json
import unittest
import zipfile

from test_generation_service import logo_png
from filament_painter.web_frontend import MAX_REQUEST_BYTES, app


class AnalyzeLogoEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def post(self, path, payload):
        return self.client.post(path, data=json.dumps(payload),
                                content_type="application/json")

    def test_valid_logo_returns_colors_and_mapping(self):
        response = self.post("/api/analyze-logo", {
            "filename": "logo.png",
            "image": logo_png(),
            "light_box": {"printer": "p2s", "ams_units": 1, "color_method": "direct"},
        })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(len(body["colors"]), 2)
        self.assertEqual(body["slot_count"], 4)
        self.assertEqual(sorted(body["mapping"]), [2, 3])
        self.assertIsNone(body["proposed_background"])
        self.assertEqual(body["merges"], [])

    def test_invalid_file_is_rejected(self):
        response = self.post("/api/analyze-logo", {
            "filename": "logo.png",
            "image": base64.b64encode(b"definitely not a png").decode("ascii"),
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("readable PNG", response.get_json()["error"])

    def test_bad_base64_is_rejected(self):
        response = self.post("/api/analyze-logo", {"image": "***"})
        self.assertEqual(response.status_code, 400)

    def test_oversized_request_is_rejected(self):
        response = self.client.post(
            "/api/analyze-logo", data=b"x" * (MAX_REQUEST_BYTES + 1),
            content_type="application/json")
        self.assertEqual(response.status_code, 413)

    def test_light_box_generation_through_the_api(self):
        response = self.post("/api/generate", {
            "output_type": "light_box",
            "filename": "logo.png",
            "image": logo_png(),
            "light_box": {"printer": "h3c", "color_method": "direct", "box_width": 140,
                          "mapping": [2, 3]},
        })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["details_heading"], "Light box notes")
        download = self.client.get(body["download_url"])
        with zipfile.ZipFile(io.BytesIO(download.data)) as bundle:
            self.assertIn("logo.3mf", bundle.namelist())

    def test_page_offers_both_output_types(self):
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn('value="light_box"', page)
        self.assertIn('id="lb-logo"', page)
        self.assertIn('id="color-mode"', page)


if __name__ == "__main__":
    unittest.main()
