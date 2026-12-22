#!/usr/bin/env python3
# Copyright (C) 2026 Jonas Brehmer

"""Discover and activate signed TV Display application releases."""

import argparse
import fcntl
from http.client import HTTPConnection, HTTPException
from itertools import count
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile

# The installer places the shared policy alongside this script. In a source
# checkout it lives with the web application.
if not Path(__file__).with_name("release_policy.py").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))
from release_policy import can_install, production_floor, release_from_tag, superseded

REPO = "rogii/tv-display"
APP = Path("/usr/local/lib/tv-display")
STATE = Path("/var/lib/tv-display-updater")
REQUEST = Path("/var/lib/tv-display/update-request.json")
CONFIG = Path("/etc/tv-display")
BUNDLE_LIMIT = 16 * 1024 * 1024
SERVICES = ("tv-display-player.service", "tv-display-admin.service", "tv-display-kiosk.service")

RUNTIME_FILE = re.compile(
    r"web/(?:[A-Za-z0-9_]+\.py|templates/[A-Za-z0-9_.-]+\.html|static/[A-Za-z0-9_-][A-Za-z0-9_.-]*)"
)
REQUIRED = {"release.json", "system/kiosk-browser", "web/app.py", "web/configure_admin.py",
            "web/software_updates.py", "web/templates/base.html", "web/templates/player.html",
            "web/templates/dashboard.html", "web/templates/login.html", "web/templates/content.html",
            "web/static/software-updates.js", "web/static/common.js", "web/static/dashboard.js",
            "web/static/editor.js", "web/static/player.js", "web/static/admin.css", "web/static/player.css"}


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_state(state):
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(state, stream)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
            temporary.replace(STATE / "status.json")
            sync_directory(STATE)
        finally:
            temporary.unlink(missing_ok=True)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def read_mailbox(path):
    # The admin service owns its mailbox. Open only a regular file, without
    # following links or blocking on a FIFO, and never write as root there.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return {}
            raw = stream.read(1025)
            if len(raw) > 1024:
                return {}
        data = json.loads(raw)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_request():
    data = read_mailbox(REQUEST)
    if (isinstance(data.get("id"), str) and re.fullmatch(r"[a-f0-9]{32}", data["id"])
            and release_from_tag(data.get("tag"))):
        return data
    return {}


class HTTPSOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise OSError("GitHub redirected a release request away from HTTPS.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = build_opener(HTTPSOnly())


def github(url, limit, destination=None):
    request = Request(url, headers={"User-Agent": "tv-display-updater"})
    with OPENER.open(request, timeout=15) as response:
        if destination is None:
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError("GitHub response exceeds the size limit.")
            return data
        size = 0
        with destination.open("xb") as stream:
            while chunk := response.read(64 * 1024):
                size += len(chunk)
                if size > limit:
                    raise ValueError("GitHub asset exceeds the size limit.")
                stream.write(chunk)


def catalog(channels):
    # Published production versions supersede dev releases even on a Pi
    # enrolled only in dev.
    channels = set(channels) | {"production"}
    releases = []
    for page in count(1):
        url = f"https://api.github.com/repos/{REPO}/releases?per_page=100&page={page}"
        rows = json.loads(github(url, 8 * 1024 * 1024))
        if not isinstance(rows, list):
            raise ValueError("GitHub did not return a release list.")
        for row in rows:
            release = release_from_tag(row.get("tag_name"))
            if (release is None or release["channel"] not in channels or row.get("draft") is not False
                    or row.get("prerelease") != (release["channel"] == "dev")):
                continue
            names = {asset["name"] for asset in row["assets"]}
            bundle = asset_name(release)
            if {bundle, bundle + ".sig"} <= names:
                releases.append(release)
        if len(rows) < 100:
            break
    return sorted(releases, key=lambda release: release["version"], reverse=True)


def asset_name(release):
    return f"tv-{release['version']}.zip"


def verify(bundle, signature, public_key):
    subprocess.run(
        ["openssl", "dgst", "-sha256", "-verify", public_key, "-signature", signature, bundle],
        check=True, timeout=10,
    )


def unpack_application(bundle, destination, selected):
    with ZipFile(bundle) as archive:
        members = archive.infolist()
        names = {member.filename for member in members}
        if (len(members) > 512 or len(names) != len(members) or not REQUIRED <= names
                or sum(member.file_size for member in members) > 32 * 1024 * 1024
                or archive.getinfo("release.json").file_size > 2048):
            raise ValueError("Release archive is incomplete or exceeds the size limits.")
        metadata = json.loads(archive.read("release.json"))
        if (not isinstance(metadata, dict) or metadata.get("kind") != "tv-display"
                or type(metadata.get("version")) is not int
                or any(metadata.get(field) != selected[field] for field in ("version", "semver", "channel"))
                or not re.fullmatch(r"[0-9a-f]{40}", str(metadata.get("revision")))):
            raise ValueError("Signed release metadata does not match the requested release.")
        for member in members:
            name = member.filename
            if name not in ("release.json", "system/kiosk-browser") and not RUNTIME_FILE.fullmatch(name):
                # The signed archive also carries the base installer. Only
                # application files take part in over-the-air activation.
                continue
            if not stat.S_ISREG(member.external_attr >> 16):
                raise ValueError("Release application files must be regular files.")
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
                output.flush()
                os.fchmod(output.fileno(), 0o755 if name == "system/kiosk-browser" else 0o644)
                os.fsync(output.fileno())
        for directory, _, _ in os.walk(destination, topdown=False):
            sync_directory(directory)
    return metadata


def switch_current(target):
    temporary = APP / ".current-next"
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(target, target_is_directory=True)
    temporary.replace(APP / "current")
    sync_directory(APP)


def restart():
    services = list(SERVICES)
    if not (CONFIG / "admin-auth.json").is_file():
        services.remove("tv-display-admin.service")
    subprocess.run(["systemctl", "restart", *services], check=True, timeout=45)


def http_health(port, path):
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", path)
        with connection.getresponse() as response:
            if response.status != 200:
                raise OSError(f"{path} on port {port} returned HTTP {response.status}.")
            return response.read(8192)
    finally:
        connection.close()


def check_health(expected):
    deadline = time.monotonic() + 40
    admin_enabled = (CONFIG / "admin-auth.json").is_file()
    previous = ""
    while time.monotonic() < deadline:
        try:
            player = json.loads(http_health(8080, "/healthz"))
            if player != expected:
                raise ValueError("Player is serving a different revision.")
            if admin_enabled:
                http_health(8081, "/login")
            kiosk = subprocess.check_output(
                ["systemctl", "show", "-p", "ActiveState", "-p", "InvocationID", "tv-display-kiosk.service"],
                text=True, timeout=3,
            )
            fields = dict(line.split("=", 1) for line in kiosk.splitlines() if "=" in line)
            invocation = fields.get("InvocationID", "") if fields.get("ActiveState") == "active" else ""
            if invocation and invocation == previous:
                return
            previous = invocation
        except (OSError, ValueError, HTTPException, subprocess.SubprocessError):
            previous = ""
        time.sleep(6)
    raise RuntimeError("The restarted player, admin or kiosk did not become healthy.")


def activate(state, release, key):
    previous = os.readlink(APP / "current")
    with tempfile.TemporaryDirectory(dir=STATE) as directory:
        bundle = Path(directory) / asset_name(release)
        signature = bundle.with_suffix(".zip.sig")
        url = f"https://github.com/{REPO}/releases/download/{quote(release['tag'], safe='')}/{bundle.name}"
        github(url, BUNDLE_LIMIT, bundle)
        github(url + ".sig", 2048, signature)
        verify(bundle, signature, key)
        staged = Path(tempfile.mkdtemp(prefix="app-", dir=APP / "releases"))
        try:
            metadata = unpack_application(bundle, staged, release)
            staged.chmod(0o755)
            sync_directory(staged)
            sync_directory(staged.parent)
            state["highest"][release["channel"]] = release["version"]
            state.update(previous=previous, phase="installing")
            write_state(state)
        except Exception:
            shutil.rmtree(staged)
            raise
    switch_current(staged.relative_to(APP))
    restart()
    check_health(metadata)
    accepted = state["accepted"] | {release["channel"]: release["tag"]}
    installed = dict(state, accepted=accepted, previous=None, phase="installed")
    write_state(installed)
    state.update(installed)
    prune({staged, APP / previous})


def prune(keep):
    try:
        for path in (APP / "releases").glob("app-*"):
            if path not in keep:
                shutil.rmtree(path)
    except OSError as error:
        print(f"Could not remove old application files: {error}", flush=True)


def rollback(state):
    previous = state["previous"]
    if re.fullmatch(r"releases/app-[A-Za-z0-9_-]+", previous) is None:
        raise ValueError("Invalid previous application path.")
    expected = read_json(APP / previous / "release.json", {})
    if not (APP / previous / "web/app.py").is_file():
        raise ValueError("Previous application files are missing.")
    switch_current(previous)
    restart()
    check_health(expected)
    state.update(previous=None, phase="rolled_back")
    write_state(state)
    prune({APP / previous})


def run():
    config = read_json(CONFIG / "updates.json", {})
    keys = {channel: CONFIG / f"release-{channel}-public.pem" for channel in ("production", "dev")}
    keys = {channel: key for channel, key in keys.items() if key.is_file()}
    if not keys:
        raise ValueError("Configure a trusted release public key first.")
    state = read_json(STATE / "status.json", {})
    if state.get("previous"):
        state["phase"] = "recovering"
        write_state(state)
        rollback(state)
    elif state.get("phase") == "downloading":
        state["phase"] = "failed"
        write_state(state)

    installed = read_json(APP / "current/release.json", {})
    highest = state.setdefault("highest", {})
    accepted = state.setdefault("accepted", {})
    if installed:
        channel = installed["channel"]
        highest[channel] = max(highest.get(channel, 0), installed["version"])
        accepted[channel] = f"device-{channel}-tv-{installed['version']}-v{installed['semver']}"
    channels = list(keys)
    now = int(time.time())
    refresh = ("production_floor" not in state or state.get("channels") != channels
               or now - state.get("checked_at", 0) >= 300)
    if refresh:
        try:
            state.update(releases=catalog(channels), check_failed=False)
        except (OSError, ValueError, HTTPException, KeyError, TypeError, AttributeError) as error:
            print(f"Could not refresh releases: {error}", flush=True)
            state["check_failed"] = True
        state.update(checked_at=now, channels=channels)
    catalog_releases = state.get("releases", [])
    recorded = state.get("production_floor", ())
    cutoff = production_floor(catalog_releases, installed, accepted, recorded)
    releases = [release for release in catalog_releases if not superseded(release, cutoff)]
    if refresh or cutoff != tuple(recorded) or releases != catalog_releases:
        state.update(production_floor=cutoff, releases=releases)
        write_state(state)

    request = read_request()
    if not request or request["id"] == state.get("request"):
        return
    release = release_from_tag(request["tag"])
    channel = release["channel"]
    preference = read_mailbox(REQUEST.with_name("update-preferences.json"))
    dev_enabled = preference.get("dev", config.get("channel") == "dev") is True
    if (channel not in keys or (channel == "dev" and not dev_enabled)
            or release not in releases
            or not can_install(release, installed, highest, accepted, cutoff)):
        state.update(request=request["id"], target=None, phase="unavailable")
        write_state(state)
        return
    state.update(request=request["id"], target=release["semver"], phase="downloading")
    write_state(state)
    try:
        activate(state, release, keys[channel])
    except (OSError, ValueError, HTTPException, KeyError, BadZipFile, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Could not install {release['tag']}: {error}", flush=True)
        if state.get("previous"):
            state["phase"] = "recovering"
            write_state(state)
            rollback(state)
        else:
            state["phase"] = "failed"
            write_state(state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    with (STATE / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        run()


if __name__ == "__main__":
    main()
