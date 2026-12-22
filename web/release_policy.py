"""Release eligibility shared by the admin interface and device updater."""

import re

NUMBER = r"(?:0|[1-9][0-9]*)"
PRERELEASE_ID = rf"(?:{NUMBER}|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(
    rf"(?P<version>{NUMBER}\.{NUMBER}\.{NUMBER})"
    rf"(?:-(?P<prerelease>{PRERELEASE_ID}(?:\.{PRERELEASE_ID})*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
TAG = re.compile(r"device-(dev|production)-tv-([1-9][0-9]{0,9})-v([0-9A-Za-z.+-]{1,128})")


def version_match(label):
    return SEMVER.fullmatch(label) if isinstance(label, str) and len(label) <= 128 else None


def release_label(label, channel):
    match = version_match(label)
    return match is not None and bool(match["prerelease"]) == (channel == "dev")


def release_from_tag(tag):
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if match is None:
        return None
    channel, sequence, label = match.groups()
    if int(sequence) >= 2**31 or not release_label(label, channel):
        return None
    return {"channel": channel, "version": int(sequence), "semver": label, "tag": tag}


def version_core(label):
    match = version_match(label)
    return tuple(int(part) for part in match["version"].split(".")) if match else ()


def production_floor(releases, installed, accepted, recorded=()):
    # Remember published versions across failed checks and catalog changes.
    previous = release_from_tag(accepted.get("production")) or {}
    versions = [version_core(release.get("semver")) for release in (*releases, installed, previous)
                if release.get("channel") == "production"]
    return max([tuple(recorded), *versions])


def superseded(release, cutoff):
    return release["channel"] == "dev" and version_core(release["semver"]) <= cutoff


def can_install(release, installed, highest, accepted, cutoff=()):
    channel = release["channel"]
    if superseded(release, cutoff):
        return False
    sequence = max(highest.get(channel, 0), installed.get("version", 0) if installed.get("channel") == channel else 0)
    return release["version"] > sequence or (
        installed.get("channel") != channel and release["version"] == sequence
        and release["tag"] == accepted.get(channel)
    )
