"""Versioned layout packages containing the layout and its referenced uploads."""

import json
import shutil
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
from zlib import error as ZlibError

from layout_assets import (
    FONT_LIBRARY_LIMIT, FONT_OUTPUT_LIMIT, MAX_LIBRARY, MAX_UPLOAD, MEDIA_FOLDERS, asset_name,
    font_id, frame_font_fields, image_id, image_type, media_references, sanitize_font, store_font, store_image,
)

MANIFEST = "layout.json"
MANIFEST_LIMIT = 2 * 1024 * 1024
ARCHIVE_LIMIT = MAX_LIBRARY + FONT_LIBRARY_LIMIT + 2 * MANIFEST_LIMIT


def uploaded_fonts(layout, builtin_fonts):
    return {frame[field] for frame in layout["frames"] for field in frame_font_fields(frame)
            if frame.get(field) and frame[field] not in builtin_fonts}


def write_archive(db, layout, builtin_fonts):
    media = media_references(layout)
    fonts = uploaded_fonts(layout, builtin_fonts)
    stream = tempfile.TemporaryFile()
    try:
        manifest = {"format": "tv-display-layout", "version": 2, "layout": layout, "media": {}, "fonts": {}}
        with ZipFile(stream, "w") as archive:
            for folder, ids in media.items():
                manifest["media"][folder] = {
                    asset_id: db.execute("SELECT name FROM media_folders WHERE folder = ? AND id = ?",
                                         (folder, asset_id)).fetchone()["name"]
                    for asset_id in sorted(ids)
                }
            for asset_id in sorted(set().union(*media.values())):
                row = db.execute("SELECT image FROM media WHERE id = ?", (asset_id,)).fetchone()
                archive.writestr(f"media/{asset_id}", row["image"])
            for asset_id in sorted(fonts):
                row = db.execute("SELECT name, data FROM fonts WHERE id = ?", (asset_id,)).fetchone()
                manifest["fonts"][asset_id] = row["name"]
                archive.writestr(f"fonts/{asset_id}", row["data"])
            archive.writestr(MANIFEST, json.dumps(manifest), compress_type=ZIP_DEFLATED)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


def is_named_assets(assets):
    return isinstance(assets, dict) and all(isinstance(name, str) for name in assets.values())


def unpack_manifest(manifest, builtin_fonts, validate_layout):
    if (not isinstance(manifest, dict) or manifest.get("format") != "tv-display-layout"
            or type(manifest.get("version")) is not int or manifest["version"] not in (1, 2)):
        raise ValueError("Choose a supported TV Display layout ZIP.")
    media, fonts = manifest.get("media"), manifest.get("fonts")
    if not is_named_assets(fonts):
        raise ValueError("The layout ZIP has an invalid font list.")
    allowed_fonts = set(builtin_fonts) | set(fonts)
    if manifest["version"] == 1:
        if not is_named_assets(media):
            raise ValueError("The layout ZIP has an invalid image list.")
        layout = validate_layout(manifest.get("layout"), dict.fromkeys(MEDIA_FOLDERS, media), allowed_fonts)
        used = media_references(layout)
        if set().union(*used.values()) != set(media):
            raise ValueError("The layout ZIP must contain each referenced upload.")
        media = {folder: {key: media[key] for key in ids} for folder, ids in used.items()}
    else:
        if (not isinstance(media, dict) or set(media) != set(MEDIA_FOLDERS)
                or not all(is_named_assets(assets) for assets in media.values())):
            raise ValueError("The layout ZIP has an invalid image folder list.")
        layout = validate_layout(manifest.get("layout"), media, allowed_fonts)
        if media_references(layout) != {folder: set(assets) for folder, assets in media.items()}:
            raise ValueError("The layout ZIP must contain each referenced upload.")
    if uploaded_fonts(layout, builtin_fonts) != set(fonts):
        raise ValueError("The layout ZIP must contain each referenced font upload.")
    return layout, media, fonts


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
            layout, media, fonts = unpack_manifest(manifest, builtin_fonts, validate_layout)
            media_ids = set().union(*media.values())
            paths = {MANIFEST} | {f"media/{key}" for key in media_ids} | {f"fonts/{key}" for key in fonts}
            if set(archive.namelist()) != paths or len(archive.infolist()) != len(paths):
                raise ValueError("The layout ZIP has missing or unexpected files.")
            if (sum(archive.getinfo(f"media/{key}").file_size for key in media_ids) > MAX_LIBRARY
                    or sum(archive.getinfo(f"fonts/{key}").file_size for key in fonts) > FONT_LIBRARY_LIMIT):
                raise ValueError("The assets in the layout ZIP exceed the library limits.")

            for key in sorted(media_ids):
                data = read_member(archive, f"media/{key}", MAX_UPLOAD)
                if image_id(data) != key:
                    raise ValueError("An image in the layout ZIP is damaged.")
                mime = image_type(data)
                for folder, assets in media.items():
                    if key in assets:
                        store_image(db, folder, asset_name(assets[key], 128, "Image"), mime, data)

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
                for field in frame_font_fields(frame):
                    if frame.get(field) in imported_fonts:
                        frame[field] = imported_fonts[frame[field]]
            return layout
    except (BadZipFile, ZlibError, KeyError, UnicodeError, RuntimeError, NotImplementedError,
            EOFError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("The layout ZIP is invalid or damaged.") from error
