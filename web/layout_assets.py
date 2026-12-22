"""Validation and storage for the uploads used by a layout."""

import hashlib
import io
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
from xml.etree import ElementTree

IMAGE_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}
SVG_MIME = "image/svg+xml"
MAX_UPLOAD = 12 * 1024 * 1024
MAX_LIBRARY = 512 * 1024 * 1024
PLAYBACK_ANIMATION_BYTES = 32 * 1024 * 1024
FULL_HD = (1920, 1080)
FONT_INPUT_LIMIT = 4 * 1024 * 1024
FONT_OUTPUT_LIMIT = 8 * 1024 * 1024
FONT_LIBRARY_LIMIT = 48 * 1024 * 1024
MEDIA_FOLDERS = ("logos", "backgrounds", "slideshows")
FONT_TYPES = {b"OTTO": "font/otf", b"\x00\x01\x00\x00": "font/ttf"}
CALENDAR_FONT_FIELDS = ("date_font", "title_font")


def frame_font_fields(frame):
    if frame["kind"] == "text":
        return ("font",)
    if frame["kind"] == "calendar":
        return CALENDAR_FONT_FIELDS
    return ()


class LibraryFull(ValueError):
    pass


class SVGRoot:
    tag = None

    def start(self, tag, _attributes):
        if self.tag is None:
            self.tag = tag

    def close(self):
        return self.tag

    def doctype(self, name, public_id, system_id):
        raise ValueError("SVG images must not contain a document type declaration.")


def image_type(data):
    if data.lstrip().startswith((b"<", b"\x00<", b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        try:
            parser = ElementTree.XMLParser(target=SVGRoot())
            tag = ElementTree.fromstring(data, parser)
        except (ElementTree.ParseError, LookupError) as error:
            raise ValueError("Upload a valid SVG image.") from error
        if tag != "{http://www.w3.org/2000/svg}svg":
            raise ValueError("Upload a valid SVG image.")
        return SVG_MIME

    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            if math.prod(image.size) > 16_000_000:
                raise ValueError("Use images of 16 megapixels or smaller.")
            mime = IMAGE_TYPES[image.format]
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("Upload a valid SVG, JPEG, PNG, GIF or WebP image.") from error
    return mime


def encode_resized_image(source, bounds, image_format):
    from PIL import Image, ImageOps

    if image_format == "JPEG":
        draft_bounds = bounds[::-1] if source.getexif().get(274) in (5, 6, 7, 8) else bounds
        scale = min(1, *(bound / edge for bound, edge in zip(draft_bounds, source.size)))
        source.draft(source.mode, tuple(max(1, round(edge * scale)) for edge in source.size))
    image = ImageOps.exif_transpose(source)
    if image.mode in ("1", "P"):
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    elif "transparency" in image.info and image.mode in ("L", "RGB"):
        image = image.convert("RGBA")
    image.thumbnail(bounds, Image.Resampling.LANCZOS)
    output = io.BytesIO()
    options = {"compress_level": 1} if image_format == "PNG" else {"quality": 88}
    if image.info.get("icc_profile"):
        options["icc_profile"] = image.info["icc_profile"]
    image.save(output, image_format, **options)
    return output.getvalue(), IMAGE_TYPES[image_format]


def uploaded_image(data, mime):
    """Fit new still raster uploads within Full HD in their displayed orientation."""
    if mime == SVG_MIME:
        return data, mime
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data), formats=list(IMAGE_TYPES)) as source:
            if getattr(source, "is_animated", False) or all(
                edge <= limit for edge, limit in zip(sorted(source.size, reverse=True), FULL_HD)
            ):
                return data, mime
            width, height = source.size
            if source.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
            bounds = FULL_HD if width >= height else FULL_HD[::-1]
            return encode_resized_image(source, bounds, "PNG" if source.format == "GIF" else source.format)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError("The uploaded image could not be resized.") from error


def playback_image(data, mime, max_edge):
    """Keep the decoded image footprint manageable on a low-memory player."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data), formats=list(IMAGE_TYPES)) as source:
            image_format = source.format
            if getattr(source, "is_animated", False):
                if 4 * math.prod(source.size) * source.n_frames <= PLAYBACK_ANIMATION_BYTES:
                    return data, mime
                source.seek(0)
                image_format = "PNG"
            elif max(source.size) <= max_edge:
                return data, mime
            elif image_format == "GIF":
                image_format = "PNG"
            return encode_resized_image(source, (max_edge, max_edge), image_format)
    except (OSError, ValueError, Image.DecompressionBombError):
        return data, mime


def sanitize_font(data, sanitizer):
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "upload"
        target = Path(directory) / "sanitized"
        source.write_bytes(data)
        try:
            subprocess.run([sanitizer, str(source), str(target)], check=True, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if target.stat().st_size > FONT_OUTPUT_LIMIT:
                raise LibraryFull("The processed font is larger than 8 MiB.")
            return target.read_bytes()
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("This font could not be validated.") from error


def image_id(data):
    return str(uuid.UUID(hashlib.sha256(data).hexdigest()[:32]))


def font_id(data):
    return "upload-" + hashlib.sha256(data).hexdigest()[:32]


def asset_name(name, limit, fallback):
    return "".join(char for char in name if char.isprintable()).strip()[:limit] or fallback


def media_references(layout):
    files = {folder: set() for folder in MEDIA_FOLDERS}
    if layout["background"]["image"]:
        files["backgrounds"].add(layout["background"]["image"])
    for frame in layout["frames"]:
        if frame["kind"] == "image" and frame.get("image"):
            files["logos"].add(frame["image"])
        elif frame["kind"] == "slideshow":
            files["slideshows"].update(frame["images"])
    return files


def store_image(db, folder, name, mime, data):
    asset_id = image_id(data)
    store_asset(db, "media", "image", MAX_LIBRARY, "image", asset_id, name, mime, data)
    added = db.execute("INSERT OR IGNORE INTO media_folders (folder, id, name) VALUES (?, ?, ?)",
                       (folder, asset_id, name))
    row = db.execute("SELECT name FROM media_folders WHERE folder = ? AND id = ?", (folder, asset_id)).fetchone()
    return {"id": asset_id, "name": row["name"]}, 201 if added.rowcount else 200


def store_font(db, name, data):
    mime = FONT_TYPES.get(data[:4])
    if not mime:
        raise ValueError("Choose a single TrueType or OpenType font.")
    return store_asset(db, "fonts", "data", FONT_LIBRARY_LIMIT, "font", font_id(data), name, mime, data)


def store_asset(db, table, column, limit, label, asset_id, name, mime, data):
    existing = db.execute(f"SELECT name FROM {table} WHERE id = ?", (asset_id,)).fetchone()
    if existing:
        return {"id": asset_id, "name": existing["name"]}, 200
    used = db.execute(f"SELECT COALESCE(SUM(length({column})), 0) FROM {table}").fetchone()[0]
    if used + len(data) > limit:
        raise LibraryFull(f"The {label} library has reached its {limit // (1024 * 1024)} MiB limit.")
    db.execute(f"INSERT INTO {table} VALUES (?, ?, ?, ?)", (asset_id, name, mime, data))
    return {"id": asset_id, "name": name}, 201
