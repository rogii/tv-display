"""Tests for authenticated host administration and persistent metrics."""
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image

import app
import host_metrics

CSRF = {"X-CSRF-Token": "token"}


class HostAdminTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "admin-auth.json").write_text(json.dumps({
            "username": "admin", "session_key": "test-key", "password_hash": "unused",
        }))
        with patch.dict("os.environ", STATE_DIRECTORY=directory.name, CREDENTIALS_DIRECTORY=directory.name,
                        TV_DISPLAY_ROLE="admin", TV_DISPLAY_MONITOR="0"):
            self.app = app.create_app()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session.update(user="admin", csrf="token")

    def test_tabs_and_authentication(self):
        guest = self.app.test_client()
        self.assertEqual(guest.get("/host").status_code, 302)
        for endpoint in ("/api/preview", "/api/preview/image", "/api/host/history"):
            self.assertEqual(guest.get(endpoint).status_code, 401)
        overview = self.client.get("/").get_data(as_text=True)
        host = self.client.get("/host").get_data(as_text=True)
        content = self.client.get("/content").get_data(as_text=True)
        self.assertIn('id="display-screenshot"', overview)
        self.assertNotIn('id="rotations"', overview)
        self.assertIn('id="power-dialog"', host)
        self.assertIn('id="update-dialog"', host)
        for page in (overview, host, content):
            self.assertIn('id="connection-status"', page)
            self.assertIn('id="build-version"', page)
            self.assertIn('href="/host"', page)

    def test_preview_and_layout_timestamp(self):
        screenshot = self.root / "capture.png"
        with patch.object(app, "SCREENSHOT", screenshot):
            self.assertIsNone(self.client.get("/api/preview").json["captured_at"])
            self.assertEqual(self.client.get("/api/preview/image").status_code, 404)
            Image.new("RGB", (20, 10), "#123456").save(screenshot)
            preview = self.client.get("/api/preview").json
            self.assertIsNotNone(preview["captured_at"])
            self.assertIsNone(preview["layout_pushed"])
            response = self.client.get("/api/preview/image")
            self.addCleanup(response.close)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(Image.open(io.BytesIO(response.data)).size, (20, 10))
            before = int(time.time())
            result = self.client.put("/api/layout", headers=CSRF, json={"revision": 0, "frames": []})
            self.assertEqual(result.status_code, 200)
            self.assertGreaterEqual(self.client.get("/api/preview").json["layout_pushed"], before)
            for rotation in (0, 90, 180, 270):
                result = self.client.put("/api/rotation", headers=CSRF, json={"rotation": rotation})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(self.client.get("/api/preview").json["rotation"], rotation)

    def test_language_updates_admin_and_player_without_republishing_layout(self):
        endpoint = "/host/language"
        with patch.dict("os.environ", STATE_DIRECTORY=str(self.root), TV_DISPLAY_ROLE="player"):
            player = app.create_app().test_client()

        before = player.get("/api/display").json
        self.assertEqual(before["language"], "en")
        self.assertEqual(self.client.post(endpoint, data={"language": "sv"}).status_code, 403)
        self.assertEqual(self.client.post(endpoint, headers=CSRF, data={"language": "de"}).status_code, 400)
        self.assertEqual(self.client.post(endpoint, headers=CSRF, data={"language": "sv"}).status_code, 303)
        self.assertIn('lang="sv"', self.app.test_client().get("/login").get_data(as_text=True))
        self.assertIn("Spara språk", self.client.get("/host").get_data(as_text=True))
        after = player.get("/api/display").json
        self.assertEqual(after["language"], "sv")
        for field in ("revision", "frames", "rotation", "background"):
            self.assertEqual(after[field], before[field])

        self.assertEqual(self.client.post(endpoint, headers=CSRF, data={"language": "en"}).status_code, 303)
        self.assertEqual(player.get("/api/display").json["language"], "en")

    def test_power_validates_auth_csrf_action_and_active_update(self):
        endpoint = "/api/host/power"
        with patch.dict("os.environ", TV_DISPLAY_POWER="0"), patch("app.subprocess.run") as command, \
                patch("app.software_updates.get_status", return_value={"phase": "installing"}) as status:
            self.assertEqual(self.client.post(endpoint, json={"action": "reboot"}).status_code, 403)
            self.assertEqual(self.client.post(endpoint, headers=CSRF, json={"action": "invalid"}).status_code, 400)
            self.assertEqual(self.client.post(endpoint, headers=CSRF, json={"action": "reboot"}).status_code, 503)
            os.environ["TV_DISPLAY_POWER"] = "1"
            self.assertEqual(self.client.post(endpoint, headers=CSRF, json={"action": "reboot"}).status_code, 409)
            command.assert_not_called()
            status.return_value = {"phase": "installed"}
            self.assertEqual(self.client.post(endpoint, headers=CSRF, json={"action": "poweroff"}).status_code, 202)
            self.assertEqual(command.call_args.args[0][-3:], ["PowerOff", "b", "false"])

    def test_metrics_sampling_and_retention(self):
        path = self.root / "host-metrics.sqlite3"
        self.assertEqual(host_metrics.history(path), [])
        status = {"memory": {"used": 25, "total": 100}, "disk": {"used": 50, "total": 100}}
        now = int(time.time()) // 60 * 60
        self.assertEqual(host_metrics.cpu_usage((100, 50), (200, 80)), 70)
        self.assertIsNone(host_metrics.cpu_usage(None, (200, 80)))
        with patch("host_metrics.temperature", return_value=43.5):
            host_metrics.record(path, status, None, now - 12000)
            host_metrics.record(path, status, 70, now)
            host_metrics.record(path, status, 75, now + 5)
        self.assertEqual(host_metrics.history(path, now), [
            {"timestamp": now, "cpu": 75, "memory": 25, "disk": 50, "temperature": 43.5},
        ])
        self.assertEqual(self.client.get("/api/host/history").json["samples"][0]["cpu"], 75)
