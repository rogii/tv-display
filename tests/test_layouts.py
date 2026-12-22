"""Integration tests. Run with PYTHONPATH=web python3 -m unittest discover -s tests."""

import io
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from PIL import Image

from app import create_app
from layout_assets import image_id


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="32" height="32"/></svg>'
CSRF = {"X-CSRF-Token": "test-token"}


def frame(kind, **fields):
    return dict(id=str(uuid4()), name=kind, kind=kind, x=50, y=50, w=400, h=400, angle=0, **fields)


class LayoutTests(unittest.TestCase):
    def make_display(self, directory=None):
        if directory is None:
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

    def upload(self, client, data, name, field="image", folder="slideshows"):
        path = "/api/fonts" if field == "font" else "/api/media"
        response = client.post(path, headers=CSRF, data={field: (io.BytesIO(data), name), "folder": folder})
        self.assertIn(response.status_code, (200, 201), response.json)
        return response.json["id"]

    def export_fixture(self, source, uploaded_font=None):
        image = self.upload(source, SVG, "badge.svg", folder="logos")
        self.upload(source, SVG, "slide-badge.svg", folder="slideshows")
        background = io.BytesIO()
        Image.new("RGB", (4, 3)).save(background, "PNG")
        backdrop = self.upload(source, background.getvalue(), "backdrop.png", folder="backgrounds")
        slide = io.BytesIO()
        Image.new("RGB", (4, 3)).save(slide, "JPEG")
        jpeg = self.upload(source, slide.getvalue(), "picture.jpg")
        text = frame("text", text="{{hostname}} / {{version}}", font=uploaded_font or "sans",
                     size=55, color="#ffffff", opacity=85, background_color="#123456", background_opacity=45)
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

    def test_upload_fits_full_hd_using_display_orientation(self):
        admin, _ = self.make_display()
        original = Image.new("RGB", (2400, 1600), "#5683a2")
        for orientation, size in ((1, (1620, 1080)), (6, (1080, 1620))):
            with self.subTest(orientation=orientation):
                source = io.BytesIO()
                exif = Image.Exif()
                exif[274] = orientation
                original.save(source, "JPEG", exif=exif)
                asset_id = self.upload(admin, source.getvalue(), "large.jpg")
                with admin.get(f"/media/slideshows/{asset_id}") as response:
                    self.assertEqual(response.status_code, 200)
                    with Image.open(io.BytesIO(response.data)) as stored:
                        self.assertEqual(stored.size, size)
                        self.assertEqual(stored.getexif().get(274, 1), 1)

    def test_low_memory_player_bounds_still_images(self):
        with patch("app.os.sysconf", side_effect=lambda key: {"SC_PHYS_PAGES": 100_000, "SC_PAGE_SIZE": 4096}[key]):
            admin, player = self.make_display()
        original = io.BytesIO()
        Image.new("RGBA", (1800, 900), (40, 100, 120, 90)).save(original, "PNG")
        asset_id = self.upload(admin, original.getvalue(), "large.png", folder="logos")
        url = f"/media/{asset_id}"
        self.assertEqual(player.get(url).status_code, 404)
        published = admin.put("/api/layout", headers=CSRF, json=dict(
            revision=0, frames=[frame("image", image=asset_id, fit="contain")]))
        self.assertEqual(published.status_code, 200)

        with player.get(url) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/png")
            with Image.open(io.BytesIO(response.data)) as rendered:
                self.assertEqual(rendered.size, (1440, 720))
                self.assertEqual(rendered.getpixel((0, 0))[3], 90)
            self.assertEqual(player.get(url, headers={"If-None-Match": response.headers["ETag"]}).status_code, 304)
        with admin.get(f"/media/logos/{asset_id}") as response:
            self.assertEqual(response.data, original.getvalue())

    def test_low_memory_player_uses_still_frame_for_large_animation(self):
        with patch("app.os.sysconf", side_effect=lambda key: {"SC_PHYS_PAGES": 100_000, "SC_PAGE_SIZE": 4096}[key]):
            admin, player = self.make_display()
        frames = [Image.new("RGB", (1024, 1024), (n * 25, 30, 50)) for n in range(9)]
        original = io.BytesIO()
        frames[0].save(original, "GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
        asset_id = self.upload(admin, original.getvalue(), "large.gif", folder="backgrounds")
        published = admin.put("/api/layout", headers=CSRF, json=dict(
            revision=0, frames=[], background=dict(color="#080e12", image=asset_id)))
        self.assertEqual(published.status_code, 200)

        with player.get(f"/media/{asset_id}") as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/png")
            with Image.open(io.BytesIO(response.data)) as rendered:
                self.assertEqual(rendered.convert("RGB").getpixel((0, 0)), (0, 30, 50))
        with admin.get(f"/media/backgrounds/{asset_id}") as response:
            self.assertEqual(response.data, original.getvalue())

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
        self.assertEqual(restored.json["library"]["logos"][0]["name"], "badge.svg")
        self.assertIn("slide-badge.svg", {file["name"] for file in restored.json["library"]["slideshows"]})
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
            last_asset = max(key for folder in manifest["media"].values() for key in folder)
            for name in original.namelist():
                rewritten.writestr(name, b"damaged" if name == f"media/{last_asset}" else original.read(name))
        rejected = self.import_archive(destination, altered.getvalue())
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("image in the layout ZIP is damaged", rejected.json["error"])
        self.assertEqual(destination.get("/api/layout").json["library"], dict(logos=[], backgrounds=[], slideshows=[]))

    def test_folder_locks_are_enforced_for_saved_and_published_layouts(self):
        admin, player = self.make_display()
        key = self.upload(admin, SVG, "logo.svg", folder="logos")
        self.assertEqual(self.upload(admin, SVG, "backdrop.svg", folder="backgrounds"), key)
        self.assertEqual(self.upload(admin, SVG, "slide.svg"), key)
        empty = dict(rotation=0, frames=[], background=dict(color="#080e12", image=None))
        saved = dict(empty, name="Lobby", frames=[frame("image", image=key, fit="contain")])
        self.assertEqual(admin.put("/api/layout/saved", headers=CSRF, json=saved).status_code, 200)
        slideshow = dict(empty, revision=0, frames=[frame("slideshow", images=[key], fit="contain", seconds=8)])
        self.assertEqual(admin.put("/api/layout", headers=CSRF, json=slideshow).status_code, 200)

        folders = admin.get("/api/media").json
        self.assertEqual(folders["logos"][0]["layouts"], ["Lobby"])
        self.assertTrue(folders["slideshows"][0]["published"])
        self.assertEqual(folders["backgrounds"][0]["layouts"], [])
        self.assertFalse(folders["backgrounds"][0]["published"])
        self.assertEqual(admin.delete(f"/api/media/backgrounds/{key}").status_code, 403)
        self.assertEqual(admin.delete(f"/api/media/logos/{key}", headers=CSRF).status_code, 409)
        self.assertEqual(admin.delete(f"/api/media/slideshows/{key}", headers=CSRF).status_code, 409)
        self.assertEqual(admin.delete(f"/api/media/backgrounds/{key}", headers=CSRF).status_code, 200)
        self.assertEqual(admin.get(f"/media/backgrounds/{key}").status_code, 404)
        self.assertEqual(admin.get(f"/media/logos/{key}").data, SVG)
        self.assertEqual(player.get(f"/media/{key}").data, SVG)
        wrong_folder = dict(empty, name="Wrong folder", background=dict(color="#080e12", image=key))
        self.assertEqual(admin.put("/api/layout/saved", headers=CSRF, json=wrong_folder).status_code, 400)

        self.assertEqual(admin.put("/api/layout/saved", headers=CSRF, json=dict(empty, name="Lobby")).status_code, 200)
        self.assertEqual(admin.delete(f"/api/media/logos/{key}", headers=CSRF).status_code, 200)
        self.assertEqual(admin.put("/api/layout", headers=CSRF, json=dict(empty, revision=1)).status_code, 200)
        self.assertEqual(admin.delete(f"/api/media/slideshows/{key}", headers=CSRF).status_code, 200)
        self.assertEqual(admin.get(f"/media/{key}").status_code, 404)

    def test_legacy_media_recovers_folders_from_layouts(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.make_display(directory)
        key = image_id(SVG)
        unused_data = SVG.replace(b"32", b"33")
        unused = image_id(unused_data)
        database_path = Path(directory.name, "display.sqlite3")
        with sqlite3.connect(database_path) as db:
            db.executemany("INSERT INTO media VALUES (?, ?, ?, ?)",
                           [(key, "shared.svg", "image/svg+xml", SVG), (unused, "unused.svg", "image/svg+xml", unused_data)])
            current_background = dict(color="#080e12", image=key)
            db.execute("UPDATE display SET background = ?", (json.dumps(current_background),))
            layout = dict(rotation=0, background=dict(color="#080e12", image=None),
                          frames=[frame("image", image=key, fit="contain")])
            db.execute("INSERT INTO saved_layouts VALUES (?, ?)", ("Legacy logo", json.dumps(layout)))

        admin, player = self.make_display(directory)
        folders = admin.get("/api/media").json
        self.assertEqual([f["id"] for f in folders["logos"]], [key])
        self.assertEqual([f["id"] for f in folders["backgrounds"]], [key])
        self.assertEqual([f["id"] for f in folders["slideshows"]], [unused])
        self.assertEqual(player.get(f"/media/{key}").data, SVG)

    def test_v1_archive_assigns_files_to_referenced_folders(self):
        source, _ = self.make_display()
        destination, _ = self.make_display()
        layout, archive = self.export_fixture(source)
        legacy = io.BytesIO()
        with ZipFile(io.BytesIO(archive)) as original, ZipFile(legacy, "w") as rewritten:
            manifest = json.loads(original.read("layout.json"))
            manifest["version"] = 1
            manifest["media"] = {key: name for files in manifest["media"].values() for key, name in files.items()}
            for name in original.namelist():
                rewritten.writestr(name, json.dumps(manifest) if name == "layout.json" else original.read(name))
        imported = self.import_archive(destination, legacy.getvalue())
        self.assertEqual(imported.status_code, 200, imported.json)
        self.assertEqual(imported.json["library"]["logos"][0]["id"], layout["frames"][1]["image"])
        self.assertEqual(imported.json["library"]["backgrounds"][0]["id"], layout["background"]["image"])
        self.assertEqual(len(imported.json["library"]["slideshows"]), 2)

    def test_off_screen_geometry_survives_publish_and_archive(self):
        admin, player = self.make_display()
        destination, _ = self.make_display()
        key = self.upload(admin, SVG, "crop.svg", folder="logos")
        image = frame("image", image=key, fit="contain")
        image.update(x=-500, y=750, w=1000, h=1250, angle=-90)
        layout = dict(rotation=90, background=dict(color="#080e12", image=None), frames=[image])

        published = admin.put("/api/layout", headers=CSRF, json=dict(layout, revision=0))
        self.assertEqual(published.status_code, 200, published.json)
        self.assertEqual(player.get("/api/display").json["frames"], [image])
        archive = admin.post("/api/layout/export", headers=CSRF, json=layout)
        self.addCleanup(archive.close)
        imported = self.import_archive(destination, archive.data)
        self.assertEqual(imported.status_code, 200, imported.json)
        self.assertEqual(imported.json["frames"], [image])

        too_large = dict(image, w=2001)
        rejected = admin.put("/api/layout", headers=CSRF, json=dict(layout, revision=1, frames=[too_large]))
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(player.get("/api/display").json["frames"], [image])

    def test_older_web_frame_defaults_to_refresh_off(self):
        admin, _ = self.make_display()
        old_frame = frame("web", url="https://example.com/")
        response = admin.put("/api/layout", headers=CSRF, json=dict(revision=0, frames=[old_frame]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["frames"][0]["refresh"], 0)

    def test_rotation_preserves_frame_proportions_and_angle(self):
        admin, player = self.make_display()
        text = frame("text", text="Hello", font="sans", size=55, color="#ffffff")
        text.update(x=-100, y=250, w=450, h=400, angle=30)
        with patch("app.HDMI_MODE") as mode:
            mode.read_text.return_value = "1920 1080"
            response = admin.put("/api/layout", headers=CSRF, json=dict(revision=0, rotation=0, frames=[text]))
            self.assertEqual(response.status_code, 200)
            rotated = admin.put("/api/rotation", headers=CSRF, json={"rotation": 90})
            self.assertEqual(rotated.status_code, 200)
            result = rotated.json["frames"][0]
            self.assertEqual((result["w"], result["h"]), (800, 225))
            self.assertEqual((result["x"], result["y"], result["angle"]), (-100, 250, 30))
            self.assertEqual(player.get("/api/display").json["frames"], [result])
            same = admin.put("/api/rotation", headers=CSRF, json={"rotation": 90})
            self.assertEqual(same.json["revision"], rotated.json["revision"])
            restored = admin.put("/api/rotation", headers=CSRF, json={"rotation": 0})
            self.assertEqual(restored.json["frames"], [text])
