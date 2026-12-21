"""Versioned layout packages containing the layout and its referenced uploads."""

import json
import shutil
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
from zlib import error as ZlibError

from layout_assets import (
    FONT_LIBRARY_LIMIT, FONT_OUTPUT_LIMIT, MAX_LIBRARY, MAX_UPLOAD, asset_name,
    font_id, image_id, image_type, sanitize_font, store_font, store_image,
)

MANIFEST = "layout.json"
MANIFEST_LIMIT = 2 * 1024 * 1024
ARCHIVE_LIMIT = MAX_LIBRARY + FONT_LIBRARY_LIMIT + 2 * MANIFEST_LIMIT


def references(layout, builtin_fonts):
    media = {layout["background"]["image"]} - {None}
    fonts = set()
    for frame in layout["frames"]:
        if frame["kind"] == "image" and frame["image"]:
            media.add(frame["image"])
        elif frame["kind"] == "slideshow":
            media.update(frame["images"])
        elif frame["kind"] == "text" and frame["font"] not in builtin_fonts:
            fonts.add(frame["font"])
    return media, fonts


def write_archive(db, layout, builtin_fonts):
    media, fonts = references(layout, builtin_fonts)
    stream = tempfile.TemporaryFile()
    try:
        manifest = {"format": "tv-display-layout", "version": 1, "layout": layout, "media": {}, "fonts": {}}
        with ZipFile(stream, "w") as archive:
            for table, column, ids in (("media", "image", media), ("fonts", "data", fonts)):
                for asset_id in sorted(ids):
                    row = db.execute(f"SELECT name, {column} FROM {table} WHERE id = ?", (asset_id,)).fetchone()
                    manifest[table][asset_id] = row["name"]
                    archive.writestr(f"{table}/{asset_id}", row[column])
            archive.writestr(MANIFEST, json.dumps(manifest), compress_type=ZIP_DEFLATED)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


def read_member(archive, path, limit):
    if archive.getinfo(path).file_size > limit:
        raise ValueError("A file in the layout ZIP is too large.")
    with archive.open(path) as member:
        data = member.read(limit + 1)
    if len(data) > limit:
        raise ValueError("A file in the layout ZIP is too large.")
    return data


def read_archive(db, stream, builtin_fonts, validate_layout):
    try:
        with ZipFile(stream) as archive:
            manifest = json.loads(read_member(archive, MANIFEST, MANIFEST_LIMIT))
            if (not isinstance(manifest, dict) or manifest.get("format") != "tv-display-layout"
                    or type(manifest.get("version")) is not int or manifest["version"] != 1):
                raise ValueError("Choose a supported TV Display layout ZIP.")
            media, fonts = manifest.get("media"), manifest.get("fonts")
            if any(not isinstance(assets, dict) or any(not isinstance(name, str) for name in assets.values())
                   for assets in (media, fonts)):
                raise ValueError("The layout ZIP has an invalid asset list.")
            layout = validate_layout(manifest.get("layout"), media, set(builtin_fonts) | set(fonts))
            if references(layout, builtin_fonts) != (set(media), set(fonts)):
                raise ValueError("The layout ZIP must contain each referenced upload.")
            paths = {MANIFEST} | {f"media/{key}" for key in media} | {f"fonts/{key}" for key in fonts}
            if set(archive.namelist()) != paths or len(archive.infolist()) != len(paths):
                raise ValueError("The layout ZIP has missing or unexpected files.")
            if (sum(archive.getinfo(f"media/{key}").file_size for key in media) > MAX_LIBRARY
                    or sum(archive.getinfo(f"fonts/{key}").file_size for key in fonts) > FONT_LIBRARY_LIMIT):
                raise ValueError("The assets in the layout ZIP exceed the library limits.")

            for key, name in media.items():
                data = read_member(archive, f"media/{key}", MAX_UPLOAD)
                if image_id(data) != key:
                    raise ValueError("An image in the layout ZIP is damaged.")
                name = asset_name(name, 128, "Image")
                store_image(db, name, image_type(data), data)

            imported_fonts = {}
            sanitizer = shutil.which("ots-sanitize") if fonts else None
            for key, name in fonts.items():
                data = read_member(archive, f"fonts/{key}", FONT_OUTPUT_LIMIT)
                if font_id(data) != key:
                    raise ValueError("A font in the layout ZIP is damaged.")
                if db.execute("SELECT 1 FROM fonts WHERE id = ? AND data = ?", (key, data)).fetchone():
                    imported_fonts[key] = key
                else:
                    if not sanitizer:
                        raise ValueError("Font imports are unavailable on this installation.")
                    font, _ = store_font(db, asset_name(name, 80, "Uploaded font"), sanitize_font(data, sanitizer))
                    imported_fonts[key] = font["id"]
            for frame in layout["frames"]:
                if frame["kind"] == "text" and frame["font"] in imported_fonts:
                    frame["font"] = imported_fonts[frame["font"]]
            return layout
    except (BadZipFile, ZlibError, KeyError, UnicodeError, RuntimeError, NotImplementedError,
            EOFError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("The layout ZIP is invalid or damaged.") from error
