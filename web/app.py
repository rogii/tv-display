import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import uuid
from collections import deque
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from flask import (
    Flask, abort, jsonify, redirect, render_template, request, send_file,
    session, url_for,
)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import check_password_hash

import software_updates

ROTATIONS = (0, 90, 180, 270)
IMAGE_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}
MAX_UPLOAD = 12 * 1024 * 1024
MAX_LIBRARY = 512 * 1024 * 1024
HDMI_MODE = Path("/run/tv-display-kiosk/hdmi-mode")
DEFAULT_BACKGROUND = {"color": "#080e12", "image": None}
FONT_DIR = Path("/usr/share/fonts/truetype")
BUILTIN_FONTS = {
    "sans": ("Liberation Sans", "liberation/LiberationSans-Regular.ttf"),
    "sans-bold": ("Liberation Sans Bold", "liberation/LiberationSans-Bold.ttf"),
    "serif": ("Liberation Serif", "liberation/LiberationSerif-Regular.ttf"),
    "serif-italic": ("Liberation Serif Italic", "liberation/LiberationSerif-Italic.ttf"),
    "mono": ("Liberation Mono", "liberation/LiberationMono-Regular.ttf"),
    "dejavu": ("DejaVu Sans", "dejavu/DejaVuSans.ttf"),
    "dejavu-serif": ("DejaVu Serif", "dejavu/DejaVuSerif.ttf"),
    "lato": ("Lato", "lato/Lato-Regular.ttf"),
    "lato-heavy": ("Lato Heavy", "lato/Lato-Heavy.ttf"),
}
FONT_INPUT_LIMIT = 4 * 1024 * 1024
FONT_OUTPUT_LIMIT = 8 * 1024 * 1024
FONT_LIBRARY_LIMIT = 48 * 1024 * 1024


def sanitize_font(data, sanitizer):
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "upload"
        target = Path(directory) / "sanitized"
        source.write_bytes(data)
        subprocess.run([sanitizer, str(source), str(target)], check=True, timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if target.stat().st_size > FONT_OUTPUT_LIMIT:
            raise ValueError("The processed font is larger than 8 MiB.")
        return target.read_bytes()


class AdminSessionInterface(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        # Safari drops Secure cookies on HTTP loopback, including SSH forwards.
        localhost = urlsplit(request.host_url).hostname in ("localhost", "127.0.0.1", "::1")
        loopback = request.remote_addr in ("127.0.0.1", "::1")
        if localhost and loopback and not request.is_secure:
            return False
        return super().get_cookie_secure(app)


@contextmanager
def database(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def display_settings(db):
    row = db.execute("SELECT rotation, revision, frames, background FROM display WHERE id = 1").fetchone()
    return {"rotation": row["rotation"], "revision": row["revision"], "frames": json.loads(row["frames"]),
            "background": json.loads(row["background"]) if row["background"] else DEFAULT_BACKGROUND}


def screen_size(rotation):
    try:
        width, height = (int(value) for value in HDMI_MODE.read_text().split())
        if width <= 0 or height <= 0:
            raise ValueError("Invalid HDMI mode")
        detected = True
    except (OSError, ValueError):
        width, height, detected = 1920, 1080, False
    if rotation in (90, 270):
        width, height = height, width
    return dict(width=width, height=height, detected=detected)


def validate_background(value, library):
    if not isinstance(value, dict):
        raise ValueError("Choose a background color or image.")
    color, image = value.get("color"), value.get("image")
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("Choose a valid background color.")
    if image is not None and (not isinstance(image, str) or image not in library):
        raise ValueError("Choose an uploaded background image.")
    return dict(color=color.lower(), image=image)


def validate_frames(value, library, fonts):
    if not isinstance(value, list) or len(value) > 24:
        raise ValueError("A layout can have up to 24 frames.")
    frames = []
    seen = set()
    for frame in value:
        if not isinstance(frame, dict):
            raise ValueError("Frame data is invalid.")
        frame_id = str(uuid.UUID(frame.get("id", "")))
        if frame_id in seen:
            raise ValueError("Frame IDs must be unique.")
        seen.add(frame_id)
        name = frame.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError("Each frame needs a name of up to 80 characters.")
        x, y, width, height = (frame.get(key) for key in ("x", "y", "w", "h"))
        if (any(type(n) is not int for n in (x, y, width, height))
                or not (0 <= x and 0 <= y and 50 <= width and 50 <= height
                        and x + width <= 1000 and y + height <= 1000)):
            raise ValueError("Frames must fit inside the display.")
        kind = frame.get("kind")
        angle = frame.get("angle", 0)
        if type(angle) is not int or not -180 <= angle <= 180:
            raise ValueError("Choose a frame rotation between −180° and 180°.")
        clean = dict(id=frame_id, name=name.strip(), x=x, y=y, w=width, h=height, kind=kind, angle=angle)
        if kind == "slideshow":
            images = frame.get("images")
            seconds = frame.get("seconds")
            fit = frame.get("fit")
            if (not isinstance(images, list) or len(images) > 100
                    or any(not isinstance(image, str) or image not in library for image in images)
                    or type(seconds) is not int or not 1 <= seconds <= 300
                    or fit not in ("cover", "contain")):
                raise ValueError("Choose uploaded images and a slide duration from 1 to 300 seconds.")
            clean.update(images=images, seconds=seconds, fit=fit)
        elif kind == "web":
            url = frame.get("url")
            if not isinstance(url, str) or len(url) > 2048 or any(char.isspace() for char in url):
                raise ValueError("Enter a valid website URL.")
            parsed = urlsplit(url)
            if url and (parsed.scheme not in ("https", "http") or not parsed.hostname
                        or parsed.username is not None or parsed.password is not None):
                raise ValueError("Enter an HTTP or HTTPS website URL without credentials.")
            clean["url"] = url
        elif kind == "text":
            text = frame.get("text")
            font = frame.get("font")
            size = frame.get("size")
            color = frame.get("color")
            if not isinstance(text, str) or len(text) > 2000:
                raise ValueError("Enter up to 2,000 characters for each text frame.")
            if not isinstance(font, str) or font not in fonts:
                raise ValueError("Choose a font from the font list.")
            if type(size) is not int or not 10 <= size <= 500:
                raise ValueError("Choose a text size from 1% to 50% of the display height.")
            if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValueError("Choose a valid text color.")
            clean.update(text=text, font=font, size=size, color=color.lower())
        else:
            raise ValueError("Choose a slideshow, website or text frame.")
        frames.append(clean)
    return frames


def host_status():
    uptime = int(float(Path("/proc/uptime").read_text().split()[0]))
    memory = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        name, size, *_ = line.split()
        if name in ("MemTotal:", "MemAvailable:"):
            memory[name] = int(size) * 1024
    disk = shutil.disk_usage("/")
    return dict(hostname=socket.gethostname(), uptime=uptime,
                memory=dict(total=memory["MemTotal:"], used=memory["MemTotal:"] - memory["MemAvailable:"]),
                disk=dict(total=disk.total, used=disk.used, free=disk.free))


def create_app():
    role = os.environ.get("TV_DISPLAY_ROLE", "admin")
    db_path = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/tv-display")) / "display.sqlite3"
    installed = software_updates.read_json(Path(__file__).resolve().parents[1] / "release.json")
    with database(db_path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS display (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                rotation INTEGER NOT NULL, revision INTEGER NOT NULL, frames TEXT NOT NULL
            );
            INSERT OR IGNORE INTO display (id, rotation, revision, frames) VALUES (1, 0, 0, '[]');
            CREATE TABLE IF NOT EXISTS media (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL, image BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fonts (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL
            );
        """)
        db.execute("BEGIN IMMEDIATE")
        if not any(row["name"] == "background" for row in db.execute("PRAGMA table_info(display)")):
            db.execute("ALTER TABLE display ADD COLUMN background TEXT")

    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=MAX_UPLOAD + 65536, MAX_FORM_PARTS=8)

    @app.after_request
    def secure_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        frame_sources = "http: https:" if role == "player" else "'none'"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
            f"base-uri 'none'; form-action 'self'; frame-ancestors 'none'; frame-src {frame_sources}"
        )
        if role == "admin":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(413)
    def upload_too_large(_error):
        if request.endpoint == "upload_font":
            return {"error": "Upload one font at a time, up to 4 MiB."}, 413
        return {"error": "Upload one image at a time, up to 12 MiB."}, 413

    def media_response(media_id):
        with database(db_path) as db:
            asset = db.execute("SELECT name, mime, image FROM media WHERE id = ?", (media_id,)).fetchone()
        if not asset:
            abort(404)
        return send_file(io.BytesIO(asset["image"]), mimetype=asset["mime"],
                         download_name=asset["name"], etag=media_id, max_age=86400)

    def font_response(font_id):
        if font_id in BUILTIN_FONTS:
            path = FONT_DIR / BUILTIN_FONTS[font_id][1]
            if not path.is_file():
                abort(404)
            return send_file(path, mimetype="font/ttf", max_age=86400)
        with database(db_path) as db:
            font = db.execute("SELECT mime, data FROM fonts WHERE id = ?", (font_id,)).fetchone()
        if not font:
            abort(404)
        return send_file(io.BytesIO(font["data"]), mimetype=font["mime"], etag=font_id, max_age=86400)

    if role == "player":
        @app.get("/healthz")
        def health():
            with database(db_path) as db:
                display_settings(db)
            return installed

        @app.get("/")
        def display():
            return render_template("player.html")

        @app.get("/api/display")
        def published_layout():
            with database(db_path) as db:
                response = jsonify(display_settings(db))
            response.headers["Cache-Control"] = "no-store"
            return response

        @app.get("/media/<uuid:media_id>")
        def player_media(media_id):
            with database(db_path) as db:
                settings = display_settings(db)
            if (str(media_id) != settings["background"]["image"]
                    and not any(str(media_id) in frame.get("images", []) for frame in settings["frames"])):
                abort(404)
            return media_response(str(media_id))

        @app.get("/fonts/<font_id>")
        def player_font(font_id):
            if font_id not in BUILTIN_FONTS:
                with database(db_path) as db:
                    frames = display_settings(db)["frames"]
                if not any(frame.get("font") == font_id for frame in frames):
                    abort(404)
            return font_response(font_id)

        return app

    secret_path = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "admin-auth.json"
    auth = json.loads(secret_path.read_text())
    app.config.update(SECRET_KEY=auth["session_key"], SESSION_COOKIE_NAME="tv_display_admin",
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=True,
                      SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=28800)
    app.session_interface = AdminSessionInterface()
    failures = deque()
    login_lock = Lock()

    @app.context_processor
    def form_token():
        return {"csrf": session.setdefault("csrf", secrets.token_urlsafe(32)),
                "dev_build": installed.get("channel") == "dev"}

    @app.before_request
    def check_form_token():
        if request.method in ("POST", "PUT"):
            supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
            expected = session.get("csrf")
            if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
                message = "Your session expired. Reload the page and try again."
                if request.endpoint == "login":
                    return render_template("login.html", error=message), 403
                return {"error": message}, 403

    def signed_in(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if session.get("user") == auth["username"]:
                return view(*args, **kwargs)
            if request.path.startswith("/api/"):
                return {"error": "Sign in again to continue."}, 401
            return redirect(url_for("login"))
        return wrapped

    @app.route("/login", methods=("GET", "POST"))
    def login():
        if request.method == "GET":
            return render_template("login.html")
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        with login_lock:
            now = time.monotonic()
            while failures and now - failures[0] >= 60:
                failures.popleft()
            if len(failures) >= 8:
                return render_template("login.html", error="Too many attempts. Try again in a minute."), 429
            if len(password) > 256 or not check_password_hash(auth["password_hash"], password) or username != auth["username"]:
                failures.append(now)
                return render_template("login.html", error="That username or password was incorrect."), 401
            failures.clear()
        session.clear()
        session["user"] = username
        session.permanent = True
        return redirect(url_for("dashboard"))

    @app.post("/logout")
    @signed_in
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    @signed_in
    def dashboard():
        return render_template("dashboard.html", section="dashboard")

    @app.get("/content")
    @signed_in
    def content():
        return render_template("content.html", section="content")

    @app.get("/api/status")
    @signed_in
    def status():
        return host_status()

    @app.get("/api/software-updates")
    @signed_in
    def update_status():
        return software_updates.get_status(db_path.with_name("update-request.json"), installed)

    @app.put("/api/software-updates")
    @signed_in
    def queue_update():
        payload = request.get_json()
        tag = payload.get("tag") if isinstance(payload, dict) else None
        if not isinstance(tag, str) or not 1 <= len(tag) <= 165:
            return {"error": "Choose a release to install."}, 400
        try:
            return software_updates.change(db_path.with_name("update-request.json"), installed, tag=tag), 202
        except ValueError as error:
            return {"error": str(error)}, 409

    @app.put("/api/software-updates/preferences")
    @signed_in
    def update_preferences():
        payload = request.get_json()
        dev = payload.get("dev") if isinstance(payload, dict) else None
        if type(dev) is not bool:
            return {"error": "Choose whether to show dev releases."}, 400
        try:
            return software_updates.change(db_path.with_name("update-request.json"), installed, dev=dev)
        except ValueError as error:
            return {"error": str(error)}, 409

    @app.get("/api/screen")
    @signed_in
    def screen():
        with database(db_path) as db:
            rotation = db.execute("SELECT rotation FROM display WHERE id = 1").fetchone()["rotation"]
        return screen_size(rotation)

    @app.get("/api/layout")
    @signed_in
    def layout():
        with database(db_path) as db:
            settings = display_settings(db)
            library = db.execute("SELECT id, name FROM media ORDER BY rowid DESC").fetchall()
            uploaded_fonts = db.execute("SELECT id, name FROM fonts ORDER BY rowid DESC").fetchall()
        fonts = [dict(id=font_id, name=face[0]) for font_id, face in BUILTIN_FONTS.items()]
        fonts.extend(dict(asset) for asset in uploaded_fonts)
        return dict(settings, screen=screen_size(settings["rotation"]),
                    library=[dict(asset) for asset in library], fonts=fonts)

    @app.put("/api/layout")
    @signed_in
    def save_layout():
        payload = request.get_json()
        if not isinstance(payload, dict) or type(payload.get("revision")) is not int:
            return {"error": "Layout data is invalid."}, 400
        with database(db_path) as db:
            library = {row["id"] for row in db.execute("SELECT id FROM media")}
            fonts = set(BUILTIN_FONTS) | {row["id"] for row in db.execute("SELECT id FROM fonts")}
            try:
                frames = validate_frames(payload.get("frames"), library, fonts)
                background = validate_background(payload["background"], library) if "background" in payload else None
            except (ValueError, AttributeError, TypeError) as error:
                return {"error": str(error) or "Invalid frame."}, 400
            updated = db.execute(
                "UPDATE display SET frames = ?, background = COALESCE(?, background), revision = revision + 1 "
                "WHERE id = 1 AND revision = ?",
                (json.dumps(frames), json.dumps(background) if background is not None else None, payload["revision"]),
            )
            if not updated.rowcount:
                return {"error": "The display changed in another session. Reload before saving."}, 409
            return display_settings(db)

    @app.put("/api/rotation")
    @signed_in
    def rotate():
        payload = request.get_json()
        rotation = payload.get("rotation") if isinstance(payload, dict) else None
        if type(rotation) is not int or rotation not in ROTATIONS:
            return {"error": "Choose 0°, 90°, 180° or 270°."}, 400
        with database(db_path) as db:
            db.execute("UPDATE display SET rotation = ?, revision = revision + 1 WHERE id = 1 AND rotation <> ?",
                       (rotation, rotation))
            return display_settings(db)

    @app.post("/api/media")
    @signed_in
    def upload():
        from PIL import Image, UnidentifiedImageError

        asset = request.files.get("image")
        if not asset or not asset.filename:
            return {"error": "Choose an image to upload."}, 400
        data = asset.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            return {"error": "Upload images up to 12 MiB each."}, 413
        try:
            with Image.open(io.BytesIO(data), formats=list(IMAGE_TYPES)) as image:
                if math.prod(image.size) > 16_000_000:
                    return {"error": "Use images of 16 megapixels or smaller."}, 400
                mime = IMAGE_TYPES[image.format]
                image.verify()
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            return {"error": "Upload a valid JPEG, PNG, GIF or WebP image."}, 400
        media_id = hashlib.sha256(data).hexdigest()[:32]
        media_id = str(uuid.UUID(media_id))
        name = "".join(char for char in asset.filename if char.isprintable()).strip()[:128] or "Image"
        with database(db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT name FROM media WHERE id = ?", (media_id,)).fetchone()
            if existing:
                return {"id": media_id, "name": existing["name"]}
            used = db.execute("SELECT COALESCE(SUM(length(image)), 0) FROM media").fetchone()[0]
            if used + len(data) > MAX_LIBRARY:
                return {"error": "The image library has reached its 512 MiB limit."}, 413
            db.execute("INSERT INTO media VALUES (?, ?, ?, ?)", (media_id, name, mime, data))
        return {"id": media_id, "name": name}, 201

    @app.get("/media/<uuid:media_id>")
    @signed_in
    def admin_media(media_id):
        return media_response(str(media_id))

    @app.get("/fonts/<font_id>")
    @signed_in
    def admin_font(font_id):
        return font_response(font_id)

    @app.post("/api/fonts")
    @signed_in
    def upload_font():
        request.max_content_length = FONT_INPUT_LIMIT + 65536
        asset = request.files.get("font")
        if not asset or not asset.filename:
            return {"error": "Choose a font file to upload."}, 400
        sanitizer = shutil.which("ots-sanitize")
        if not sanitizer:
            return {"error": "Font uploads are unavailable on this installation."}, 503
        raw = asset.read(FONT_INPUT_LIMIT + 1)
        if len(raw) > FONT_INPUT_LIMIT:
            return {"error": "Upload fonts up to 4 MiB each."}, 413
        if raw[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"wOFF", b"wOF2"):
            return {"error": "Choose a valid TTF, OTF, WOFF or WOFF2 font."}, 400
        try:
            data = sanitize_font(raw, sanitizer)
        except ValueError as error:
            return {"error": str(error)}, 413
        except (OSError, subprocess.SubprocessError):
            return {"error": "This font could not be validated."}, 400
        mime = {b"OTTO": "font/otf", b"\x00\x01\x00\x00": "font/ttf"}.get(data[:4])
        if not mime:
            return {"error": "Choose a single TrueType or OpenType font."}, 400
        font_id = "upload-" + hashlib.sha256(data).hexdigest()[:32]
        name = "".join(char for char in Path(asset.filename).stem if char.isprintable()).strip()[:80] or "Uploaded font"
        with database(db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT name FROM fonts WHERE id = ?", (font_id,)).fetchone()
            if existing:
                return {"id": font_id, "name": existing["name"]}
            used = db.execute("SELECT COALESCE(SUM(length(data)), 0) FROM fonts").fetchone()[0]
            if used + len(data) > FONT_LIBRARY_LIMIT:
                return {"error": "The font library has reached its 48 MiB limit."}, 413
            db.execute("INSERT INTO fonts VALUES (?, ?, ?, ?)", (font_id, name, mime, data))
        return {"id": font_id, "name": name}, 201

    return app
