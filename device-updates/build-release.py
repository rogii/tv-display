#!/usr/bin/env python3
# Copyright (C) 2026 Jonas Brehmer

"""Build and sign a TV Display release from a committed revision."""

import argparse
import io
import json
from pathlib import Path
import subprocess
import tarfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from updater import REQUIRED, RUNTIME_FILE
from release_policy import release_label

ROOT = Path(__file__).resolve().parents[1]
SETUP_FILES = {"system/49-tv-display-power.rules", "install.sh", "device-updates/updater.py", "system/install-cursor-theme",
               "system/tv-display.pam", "system/tv-display-updater.service", "system/tv-display-updater.timer",
               "system/tv-display-player.service", "system/tv-display-admin.service", "system/tv-display-kiosk.service"}
ADMIN_FILES = {"web/host_metrics.py", "web/release_policy.py", "web/templates/host.html", "web/static/host.js",
               "web/static/header.js"}
PATHS = ("install.sh", "system", "web", "device-updates/updater.py")


def add_file(bundle, name, data, executable=False):
    entry = ZipInfo(name)
    entry.external_attr = (0o100755 if executable else 0o100644) << 16
    bundle.writestr(entry, data, compress_type=ZIP_DEFLATED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sequence", type=int)
    parser.add_argument("revision")
    parser.add_argument("private_key", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--channel", choices=("production", "dev"), default="production")
    parser.add_argument("--semver", required=True)
    args = parser.parse_args()
    if not 1 <= args.sequence < 2**31:
        parser.error("Use a positive release sequence below 2147483648.")
    if not release_label(args.semver, args.channel):
        parser.error("Use a SemVer prerelease for dev or a stable SemVer for production.")
    revision = subprocess.check_output(
        ["git", "-C", ROOT, "rev-parse", "--verify", "--end-of-options", args.revision + "^{commit}"],
        text=True,
    ).strip()
    metadata = dict(kind="tv-display", version=args.sequence, semver=args.semver,
                    channel=args.channel, revision=revision)
    tree = subprocess.check_output(["git", "-C", ROOT, "archive", revision, "--", *PATHS])
    with tarfile.open(fileobj=io.BytesIO(tree)) as archive:
        names = {member.name for member in archive if member.isfile()}
        if not ((REQUIRED - {"release.json"}) | SETUP_FILES | ADMIN_FILES) <= names:
            parser.error("The revision is missing required application or installer files.")
        with ZipFile(args.output, "x") as bundle:
            add_file(bundle, "release.json", json.dumps(metadata))
            for member in archive.getmembers():
                if member.isfile() and (
                    member.name in SETUP_FILES or member.name in REQUIRED or RUNTIME_FILE.fullmatch(member.name)
                ):
                    add_file(bundle, member.name, archive.extractfile(member).read(), bool(member.mode & 0o111))
    with args.output.with_suffix(args.output.suffix + ".sig").open("xb") as signature:
        subprocess.run(["openssl", "dgst", "-sha256", "-sign", args.private_key, args.output],
                       check=True, stdout=signature)
    print(f"TV Display {args.semver} (sequence {args.sequence}) from {revision}")


if __name__ == "__main__":
    main()
