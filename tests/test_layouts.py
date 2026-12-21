"""Integration tests. Run with PYTHONPATH=web python3 -m unittest discover -s tests."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from PIL import Image

from app import create_app


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="32" height="32"/></svg>'
CSRF = {"X-CSRF-Token": "test-token"}


def frame(kind, **fields):
    return dict(id=str(uuid4()), name=kind, kind=kind, x=50, y=50, w=400, h=400, angle=0, **fields)


class LayoutTests(unittest.TestCase):
    def make_display(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        Path(directory.name, "admin-auth.json").write_text(json.dumps({
            "username": "admin", "session_key": "test-only-key", "password_hash": "unused",
        }))
        with patch.dict("os.environ", STATE_DIRECTORY=directory.name, CREDENTIALS_DIRECTORY=directory.name):
            with patch.dict("os.environ", TV_DISPLAY_ROLE="admin"):
                admin = create_app().test_client()
            with patch.dict("os.environ", TV_DISPLAY_ROLE="player"):
                player = create_app().test_client()
        with admin.session_transaction() as session:
            session.update(user="admin", csrf=CSRF["X-CSRF-Token"])
        return admin, player

    def upload(self, client, data, name, field="image"):
        path = "/api/fonts" if field == "font" else "/api/media"
        response = client.post(path, headers=CSRF, data={field: (io.BytesIO(data), name)})
        self.assertIn(response.status_code, (200, 201), response.json)
        return response.json["id"]

    def export_fixture(self, source, uploaded_font=None):
        image = self.upload(source, SVG, "badge.svg")
        background = io.BytesIO()
        Image.new("RGB", (4, 3)).save(background, "PNG")
        backdrop = self.upload(source, background.getvalue(), "backdrop.png")
        slide = io.BytesIO()
        Image.new("RGB", (4, 3)).save(slide, "JPEG")
        jpeg = self.upload(source, slide.getvalue(), "picture.jpg")
        text = frame("text", text="{{hostname}} / {{version}}", font=uploaded_font or "sans",
                     size=55, color="#ffffff")
        icon = frame("image", image=image, fit="contain")
        icon.update(w=25, h=30, angle=45)
        layout = dict(rotation=90, background=dict(color="#080e12", image=backdrop),
                      frames=[frame("slideshow", images=[jpeg, image], fit="contain", seconds=8),
                              icon, text, frame("web", url="https://example.com/", refresh=5)])
        response = source.post("/api/layout/export", headers=CSRF, json=layout)
        self.assertEqual(response.status_code, 200, response.json)
        self.addCleanup(response.close)
        return layout, response.data

    def import_archive(self, admin, archive):
        return admin.post("/api/layout/import", headers=CSRF,
                          data={"layout": (io.BytesIO(archive), "layout.zip")})

    def test_round_trip_between_displays_with_uploaded_font(self):
        source, source_player = self.make_display()
        destination, player = self.make_display()
        # The sanitizer executable is platform-specific. Check that the import passes
        # through it and remaps references if it produces different bytes.
        font = b"OTTO\x00fixture"
        with patch("app.shutil.which", return_value="/test/ots-sanitize"):
            with patch("app.sanitize_font", return_value=font):
                font_id = self.upload(source, font, "fixture.otf", "font")
            layout, archive = self.export_fixture(source, font_id)
            sanitized = font + b"-sanitized"
            with patch("layout_archive.sanitize_font", return_value=sanitized) as sanitizer:
                restored = self.import_archive(destination, archive)
                self.assertEqual(restored.status_code, 200, restored.json)
                sanitizer.assert_called_once_with(font, "/test/ots-sanitize")

        self.assertNotEqual(restored.json["frames"][2]["font"], font_id)
        layout["frames"][2]["font"] = restored.json["frames"][2]["font"]
        self.assertEqual(restored.json["frames"], layout["frames"])
        self.assertEqual(restored.json["background"], layout["background"])
        self.assertEqual(restored.json["rotation"], 90)
        self.assertEqual(player.get("/api/display").json["frames"], [])
        self.assertEqual(source_player.get("/api/display").json["frames"], [])
        icon_id = layout["frames"][1]["image"]
        self.assertEqual(player.get(f"/media/{icon_id}").status_code, 404)

        saved = destination.put("/api/layout/saved", headers=CSRF, json=dict(layout, name="Lobby"))
        self.assertEqual(saved.json["saved_layouts"], ["Lobby"])
        snapshot = destination.get("/api/layout/saved?name=Lobby")
        self.assertEqual(snapshot.json, layout)
        published = destination.put("/api/layout", headers=CSRF, json=dict(snapshot.json, revision=0))
        self.assertEqual(published.status_code, 200)
        self.assertEqual(player.get("/api/display").json["frames"], layout["frames"])
        self.assertIn("hostname", player.get("/api/display").json["system"])
        image = player.get(f"/media/{icon_id}")
        self.assertEqual(image.data, SVG)
        self.assertIn("sandbox", image.headers["Content-Security-Policy"])
        self.assertEqual(player.get(f'/fonts/{layout["frames"][2]["font"]}').data, sanitized)
        self.assertEqual(destination.put("/api/layout", headers=CSRF, json=dict(layout, revision=0)).status_code, 409)

    def test_failed_import_rolls_back_other_assets(self):
        source, _ = self.make_display()
        destination, _ = self.make_display()
        _, archive = self.export_fixture(source)
        altered = io.BytesIO()
        with ZipFile(io.BytesIO(archive)) as original, ZipFile(altered, "w") as rewritten:
            manifest = json.loads(original.read("layout.json"))
            last_asset = list(manifest["media"])[-1]
            for name in original.namelist():
                rewritten.writestr(name, b"damaged" if name == f"media/{last_asset}" else original.read(name))
        rejected = self.import_archive(destination, altered.getvalue())
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("image in the layout ZIP is damaged", rejected.json["error"])
        self.assertEqual(destination.get("/api/layout").json["library"], [])

    def test_older_web_frame_defaults_to_refresh_off(self):
        admin, _ = self.make_display()
        old_frame = frame("web", url="https://example.com/")
        response = admin.put("/api/layout", headers=CSRF, json=dict(revision=0, frames=[old_frame]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["frames"][0]["refresh"], 0)
