"""Read updater status and queue an administrator's selected release."""

import fcntl
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

STATUS = Path("/var/lib/tv-display-updater/status.json")
CONFIG = Path("/etc/tv-display/updates.json")
ACTIVE_PHASES = {"queued", "downloading", "installing", "recovering"}


def read_json(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def get_status(mailbox, installed):
    config = read_json(CONFIG)
    state = read_json(STATUS)
    queued = read_json(mailbox)
    preference = read_json(mailbox.with_name("update-preferences.json"))
    phase = state.get("phase")
    target = state.get("target")
    if queued.get("id") and queued["id"] != state.get("request"):
        phase, target = "queued", queued.get("semver")
    production_configured = CONFIG.with_name("release-production-public.pem").is_file()
    dev_configured = CONFIG.with_name("release-dev-public.pem").is_file()
    dev_enabled = dev_configured and preference.get("dev", config.get("channel") == "dev") is True
    releases = []
    highest = state.get("highest", {})
    accepted = state.get("accepted", {})
    for release in state.get("releases", []):
        channel = release["channel"]
        enabled = dev_enabled if channel == "dev" else production_configured
        sequence = max(highest.get(channel, 0), installed.get("version", 0) if installed.get("channel") == channel else 0)
        returning = (installed.get("channel") != channel and release["version"] == sequence
                     and release["tag"] == accepted.get(channel))
        if enabled and (release["version"] > sequence or returning):
            releases.append(release)
    return {
        "production_configured": production_configured,
        "dev_configured": dev_configured,
        "dev_enabled": dev_enabled,
        "installed": installed.get("semver"),
        "installed_channel": installed.get("channel"),
        "phase": phase,
        "target": target,
        "request_id": queued.get("id") or state.get("request"),
        "checked_at": state.get("checked_at"),
        "check_failed": state.get("check_failed", False),
        "releases": releases,
    }


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def change(mailbox, installed, *, tag=None, dev=None):
    with mailbox.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        status = get_status(mailbox, installed)
        if status["phase"] in ACTIVE_PHASES:
            raise ValueError("A software update is already in progress.")
        if dev is not None:
            if not status["dev_configured"]:
                raise ValueError("Install a trusted dev release key on the Pi first.")
            save(mailbox.with_name("update-preferences.json"), {"dev": dev})
        else:
            release = next((row for row in status["releases"] if row["tag"] == tag), None)
            if release is None:
                raise ValueError("That release is no longer available for this display.")
            save(mailbox, {"id": uuid4().hex, "tag": tag, "semver": release["semver"]})
        return get_status(mailbox, installed)
