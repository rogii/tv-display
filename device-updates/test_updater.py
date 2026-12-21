import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import updater

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_release", ROOT / "device-updates/build-release.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


class UpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.work = Path(directory.name)
        repo = cls.work / "checkout"
        repo.mkdir()
        for path in builder.PATHS:
            source, destination = ROOT / path, repo / path
            destination.parent.mkdir(exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(source, destination)
        subprocess.run(["git", "init", "-q", repo], check=True)
        subprocess.run(["git", "-C", repo, "add", "."], check=True)
        subprocess.run(
            ["git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
             "commit", "-qm", "Package fixture"], check=True,
        )
        cls.private = cls.work / "private.pem"
        cls.public = cls.work / "public.pem"
        cls.bundle = cls.work / "tv-2.zip"
        cls.signature = cls.bundle.with_suffix(".zip.sig")
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", cls.private], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", cls.private, "-pubout", "-out", cls.public], check=True)
        with patch.object(builder, "ROOT", repo), patch.object(
            sys, "argv",
            ["build-release", "2", "HEAD", str(cls.private), str(cls.bundle),
             "--channel", "dev", "--semver", "1.1.0-rc.1"],
        ):
            builder.main()
        cls.release = updater.release_from_tag("device-dev-tv-2-v1.1.0-rc.1")

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        work = Path(directory.name).resolve()
        self.app, self.state, self.config = (work / name for name in ("app", "state", "config"))
        self.request = work / "request.json"
        self.previous = self.app / "releases/app-source"
        (self.previous / "web").mkdir(parents=True)
        (self.previous / "web/app.py").touch()
        (self.app / "current").symlink_to(self.previous.relative_to(self.app))
        self.state.mkdir()
        self.config.mkdir()
        shutil.copyfile(self.public, self.config / "release-dev-public.pem")
        (self.config / "updates.json").write_text(json.dumps({"channel": "dev"}))
        patches = patch.multiple(updater, APP=self.app, STATE=self.state, CONFIG=self.config, REQUEST=self.request)
        patches.start()
        self.addCleanup(patches.stop)
        self.write_request("a" * 32)

    def write_request(self, identifier):
        self.request.write_text(json.dumps(dict(id=identifier, tag=self.release["tag"])))

    def download(self, url, limit, destination):
        shutil.copyfile(self.signature if url.endswith(".sig") else self.bundle, destination)

    def status(self):
        return json.loads((self.state / "status.json").read_text())

    def test_signed_package_and_activation(self):
        with patch.object(updater, "catalog", return_value=[self.release]), patch.object(
            updater, "github", side_effect=self.download
        ), patch.object(updater, "restart") as restart, patch.object(updater, "check_health") as health:
            updater.run()
            updater.run()
        with ZipFile(self.bundle) as archive:
            self.assertTrue(builder.SETUP_FILES <= set(archive.namelist()))
        installed = self.app / "current"
        self.assertNotEqual(installed.resolve(), self.previous)
        self.assertTrue((installed / "web/templates/dashboard.html").is_file())
        self.assertFalse((installed / "install.sh").exists())
        self.assertEqual(self.status()["highest"], {"dev": 2})
        self.assertEqual(self.status()["phase"], "installed")
        restart.assert_called_once()
        health.assert_called_once_with(json.loads((installed / "release.json").read_text()))

    def test_rejects_bad_signature_without_switching(self):
        def damaged_download(url, limit, destination):
            self.download(url, limit, destination)
            if not url.endswith(".sig"):
                with destination.open("ab") as stream:
                    stream.write(b"changed after signing")

        with patch.object(updater, "catalog", return_value=[self.release]), patch.object(
            updater, "github", side_effect=damaged_download
        ), patch.object(updater, "restart") as restart:
            updater.run()
        self.assertEqual((self.app / "current").resolve(), self.previous)
        self.assertEqual(self.status()["phase"], "failed")
        self.assertEqual(self.status()["highest"], {})
        restart.assert_not_called()

    def test_rejects_mismatched_metadata(self):
        wrong_release = updater.release_from_tag("device-production-tv-2-v1.1.0")
        with self.assertRaisesRegex(ValueError, "metadata does not match"):
            updater.unpack_application(self.bundle, self.state, wrong_release)
        self.assertFalse((self.state / "web").exists())

    def test_unhealthy_release_rolls_back_and_cannot_be_requeued(self):
        with patch.object(updater, "catalog", return_value=[self.release]), patch.object(
            updater, "github", side_effect=self.download
        ) as download, patch.object(updater, "restart") as restart, patch.object(
            updater, "check_health", side_effect=[RuntimeError("unhealthy"), None]
        ):
            updater.run()
            self.assertEqual(self.status()["phase"], "rolled_back")
            self.write_request("b" * 32)
            updater.run()
        self.assertEqual((self.app / "current").resolve(), self.previous)
        self.assertEqual(self.status()["phase"], "unavailable")
        self.assertEqual(self.status()["highest"], {"dev": 2})
        self.assertEqual(restart.call_count, 2)
        self.assertEqual(download.call_count, 2)

    def test_recovery_after_interruption(self):
        with patch.object(updater, "catalog", return_value=[self.release]), patch.object(
            updater, "github", side_effect=self.download
        ), patch.object(updater, "restart"), patch.object(updater, "check_health", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                updater.run()
        self.assertNotEqual((self.app / "current").resolve(), self.previous)
        self.assertEqual(self.status()["phase"], "installing")
        with patch.object(updater, "restart"), patch.object(updater, "check_health") as health:
            updater.run()
        self.assertEqual((self.app / "current").resolve(), self.previous)
        self.assertEqual(self.status()["phase"], "rolled_back")
        health.assert_called_once_with({})

    def test_github_catalog_matches_channel_and_assets(self):
        valid = dict(tag_name=self.release["tag"], draft=False, prerelease=True,
                     assets=[{"name": name} for name in ("tv-2.zip", "tv-2.zip.sig")])
        rows = [valid, dict(valid, draft=True), dict(valid, prerelease=False), dict(valid, assets=[]),
                dict(valid, tag_name="device-production-tv-2-v1.1.0")]
        with patch.object(updater, "github", return_value=json.dumps(rows)):
            self.assertEqual(updater.catalog(["dev"]), [self.release])

    def test_device_rejects_dev_queue_when_preference_is_off(self):
        self.request.with_name("update-preferences.json").write_text(json.dumps({"dev": False}))
        with patch.object(updater, "catalog", return_value=[self.release]), patch.object(updater, "github") as download:
            updater.run()
        self.assertEqual(self.status()["phase"], "unavailable")
        download.assert_not_called()

    def test_switching_channels_respects_independent_sequences(self):
        stable = updater.release_from_tag("device-production-tv-1-v1.0.0")
        newer = updater.release_from_tag("device-production-tv-3-v1.1.0")
        accepted = {"production": stable["tag"]}
        self.assertTrue(updater.can_install(stable, self.release, {"production": 1, "dev": 2}, accepted))
        self.assertTrue(updater.can_install(newer, self.release, {"production": 1, "dev": 2}, accepted))
        self.assertFalse(updater.can_install(stable, self.release, {"production": 2, "dev": 2}, accepted))
        self.assertFalse(updater.can_install(stable, stable, {"production": 1}, accepted))
