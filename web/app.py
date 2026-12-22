import hmac
import io
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import time
import uuid
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial, wraps
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from flask import (
    Flask, Response, abort, g, jsonify, redirect, render_template, request, send_file,
    session, url_for,
)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import check_password_hash

import host_metrics
import software_updates
from calendar_feed import CalendarRefresh, calendar_options, calendar_view, subscription_url
from layout_archive import ARCHIVE_LIMIT, read_archive, write_archive
from localization import CATALOG, LANGUAGES, translate
from layout_assets import (
    CALENDAR_FONT_FIELDS, FONT_INPUT_LIMIT, MAX_UPLOAD, MEDIA_FOLDERS, SVG_MIME, LibraryFull, asset_name,
    frame_font_fields, image_type, media_references, playback_image, sanitize_font, store_font, store_image, uploaded_image,
)

ROTATIONS = (0, 90, 180, 270)
FRAME_LIMIT = 2000
SCREENSHOT = Path("/run/tv-display-kiosk/screenshot.png")
HDMI_MODE = Path("/run/tv-display-kiosk/hdmi-mode")
PLAYBACK_IMAGE_EDGE = 1440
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
SYSTEM_FIELDS = {
    "version": "Software version",
    "hostname": "Hostname",
    "ip_address": "IP address",
    "uptime": "Uptime",
    "resolution": "Display resolution",
}


def primary_ip():
    for family, address in ((socket.AF_INET, "1.1.1.1"), (socket.AF_INET6, "2606:4700:4700::1111")):
        try:
            # Select the outbound route without sending any traffic.
            with socket.socket(family, socket.SOCK_DGRAM) as probe:
                probe.connect((address, 53))
                return probe.getsockname()[0]
        except OSError:
            continue
    return "Unavailable"


def system_values(installed, rotation):
    screen = screen_size(rotation)
    try:
        seconds = int(float(Path("/proc/uptime").read_text().split()[0]))
        days, remainder = divmod(seconds, 86400)
        uptime = f"{days}d {remainder // 3600}h {remainder % 3600 // 60}m"
    except (OSError, ValueError, IndexError):
        uptime = "Unavailable"
    return dict(version=installed.get("semver") or "Source install",
                hostname=socket.gethostname(), ip_address=primary_ip(), uptime=uptime,
                resolution=f'{screen["width"]} × {screen["height"]}' if screen["detected"] else "Unavailable")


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


def display_language(db):
    language = db.execute("SELECT language FROM display WHERE id = 1").fetchone()["language"]
    return language if language in LANGUAGES else "en"


def stored_layouts(db):
    yield None, display_settings(db)
    for row in db.execute("SELECT name, layout FROM saved_layouts ORDER BY name COLLATE NOCASE"):
        yield row["name"], json.loads(row["layout"])


def media_usage(db):
    usage = {}
    for name, layout in stored_layouts(db):
        for folder, ids in media_references(layout).items():
            for asset_id in ids:
                usage.setdefault((folder, asset_id), []).append(name)
    return usage


def migrate_media_folders(db):
    # Legacy assets have no category. Copy the file entry into every folder
    # already using it, and keep unassigned uploads in the slideshow library.
    db.executemany(
        "INSERT OR IGNORE INTO media_folders (folder, id, name) SELECT ?, id, name FROM media WHERE id = ?",
        media_usage(db),
    )
    db.execute(
        "INSERT INTO media_folders (folder, id, name) "
        "SELECT 'slideshows', id, name FROM media "
        "WHERE NOT EXISTS (SELECT 1 FROM media_folders WHERE media_folders.id = media.id)"
    )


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
    return dict(width=width, height=height, detected=detected, rotation=rotation)


def validate_background(value, library):
    if not isinstance(value, dict):
        raise ValueError("Choose a background color or image.")
    color, image = value.get("color"), value.get("image")
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("Choose a valid background color.")
    if image is not None and (not isinstance(image, str) or image not in library):
        raise ValueError("Choose an uploaded background image.")
    return dict(color=color.lower(), image=image)


def calendar_appearance(frame, fonts):
    appearance = {}
    for field in CALENDAR_FONT_FIELDS:
        if field in frame:
            font = frame[field]
            if font is not None and (not isinstance(font, str) or font not in fonts):
                raise ValueError("Choose a font from the font list.")
            appearance[field] = font
    for field in ("date_color", "title_color"):
        if field in frame:
            color = frame[field]
            if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValueError("Choose a valid text color.")
            appearance[field] = color.lower()
    for field, minimum, maximum in (
        ("date_size", 25, 300), ("title_size", 25, 300), ("date_width", 10, 90),
        ("column_gap", 0, 300), ("row_gap", 0, 300),
    ):
        if field in frame:
            value = frame[field]
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError("Choose calendar sizes and spacing within the editor limits.")
            appearance[field] = value
    for field in ("show_heading", "wrap_titles"):
        if field in frame:
            if type(frame[field]) is not bool:
                raise ValueError("Choose valid calendar display options.")
            appearance[field] = frame[field]
    return appearance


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
        kind = frame.get("kind")
        minimum = 10 if kind == "image" else 50
        x, y, width, height = (frame.get(key) for key in ("x", "y", "w", "h"))
        if (any(type(n) is not int for n in (x, y, width, height))
                or not (-FRAME_LIMIT <= x <= FRAME_LIMIT and -FRAME_LIMIT <= y <= FRAME_LIMIT
                        and minimum <= width <= FRAME_LIMIT and minimum <= height <= FRAME_LIMIT)):
            raise ValueError(f"Choose positions from −200% to 200% and frame dimensions from {minimum / 10:g}% to 200%.")
        angle = frame.get("angle", 0)
        if type(angle) is not int or not -180 <= angle <= 180:
            raise ValueError("Choose a frame rotation between −180° and 180°.")
        clean = dict(id=frame_id, name=name.strip(), x=x, y=y, w=width, h=height, kind=kind, angle=angle)
        for field in ("opacity", "background_opacity"):
            if field in frame:
                amount = frame[field]
                if type(amount) is not int or not 0 <= amount <= 100:
                    raise ValueError("Choose an opacity between 0% and 100%.")
                clean[field] = amount
        if "background_color" in frame:
            color = frame["background_color"]
            if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValueError("Choose a valid frame background color.")
            clean["background_color"] = color.lower()
        if kind == "slideshow":
            images = frame.get("images")
            seconds = frame.get("seconds")
            fit = frame.get("fit")
            if (not isinstance(images, list) or len(images) > 100
                    or any(not isinstance(image, str) or image not in library["slideshows"] for image in images)
                    or type(seconds) is not int or not 1 <= seconds <= 300
                    or fit not in ("cover", "contain")):
                raise ValueError("Choose uploaded images and a slide duration from 1 to 300 seconds.")
            clean.update(images=images, seconds=seconds, fit=fit)
        elif kind == "image":
            image, fit = frame.get("image"), frame.get("fit")
            if image is not None and (not isinstance(image, str) or image not in library["logos"]):
                raise ValueError("Choose an uploaded image.")
            if fit not in ("contain", "cover"):
                raise ValueError("Choose an image fit.")
            clean.update(image=image, fit=fit)
        elif kind == "web":
            url = frame.get("url")
            if not isinstance(url, str) or len(url) > 2048 or any(char.isspace() for char in url):
                raise ValueError("Enter a valid website URL.")
            parsed = urlsplit(url)
            if url and (parsed.scheme not in ("https", "http") or not parsed.hostname
                        or parsed.username is not None or parsed.password is not None):
                raise ValueError("Enter an HTTP or HTTPS website URL without credentials.")
            refresh = frame.get("refresh", 0)
            if type(refresh) is not int or (refresh != 0 and not 5 <= refresh <= 86400):
                raise ValueError("Set the website refresh to 0 (off) or 5–86,400 seconds.")
            clean.update(url=url, refresh=refresh)
        elif kind == "calendar":
            clean.update(calendar_options(frame))
            clean.update(calendar_appearance(frame, fonts))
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
            raise ValueError("Choose an image, slideshow, website, calendar or text frame.")
        frames.append(clean)
    return frames


def validate_layout(payload, library, fonts, fallback=None):
    if not isinstance(payload, dict):
        raise ValueError("Layout data is invalid.")
    rotation = payload.get("rotation", fallback["rotation"] if fallback else None)
    if type(rotation) is not int or rotation not in ROTATIONS:
        raise ValueError("Choose 0°, 90°, 180° or 270°.")
    return dict(rotation=rotation, frames=validate_frames(payload.get("frames"), library, fonts),
                background=validate_background(payload.get("background", fallback["background"] if fallback else None),
                                               library["backgrounds"]))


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
    # Keep conversions out of the admin process and serialize them on low-memory players.
    low_memory_player = role == "player" and os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") <= 512 * 1024**2
    playback_image_lock = Lock()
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
            CREATE TABLE IF NOT EXISTS media_folders (
                folder TEXT NOT NULL CHECK (folder IN ('logos', 'backgrounds', 'slideshows')),
                id TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY (folder, id)
            );
            CREATE INDEX IF NOT EXISTS media_folders_id ON media_folders (id);
            CREATE TABLE IF NOT EXISTS saved_layouts (
                name TEXT PRIMARY KEY, layout TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS calendar_sources (
                id TEXT PRIMARY KEY, url TEXT NOT NULL, attempted INTEGER NOT NULL DEFAULT 0,
                attempted_zone TEXT, refreshed INTEGER, error TEXT, events TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS fonts (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL
            );
        """)
        db.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(display)")}
        if "background" not in columns:
            db.execute("ALTER TABLE display ADD COLUMN background TEXT")
        if "pushed_at" not in columns:
            db.execute("ALTER TABLE display ADD COLUMN pushed_at INTEGER")
        if "language" not in columns:
            db.execute("ALTER TABLE display ADD COLUMN language TEXT NOT NULL DEFAULT 'en'")
        migrate_media_folders(db)

    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=MAX_UPLOAD + 65536, MAX_FORM_PARTS=8)

    def language():
        if "display_language" not in g:
            with database(db_path) as db:
                g.display_language = display_language(db)
        return g.display_language

    @app.context_processor
    def localization():
        selected = language()
        return {"language": selected, "languages": LANGUAGES, "t": partial(translate, selected),
                "translations": CATALOG if role == "player" or selected == "sv" else {}}

    @app.after_request
    def secure_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        frame_sources = "http: https:" if role == "player" else "'none'"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
            f"base-uri 'none'; form-action 'self'; frame-ancestors 'none'; frame-src {frame_sources}"
        )
        if response.mimetype == SVG_MIME:
            response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        if role == "admin":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(413)
    def upload_too_large(_error):
        if request.endpoint == "import_layout":
            return {"error": "The layout ZIP exceeds the combined image and font library limits."}, 413
        if request.endpoint == "upload_font":
            return {"error": "Upload one font at a time, up to 4 MiB."}, 413
        return {"error": "Upload one image at a time, up to 12 MiB."}, 413

    def media_response(media_id, folder=None):
        with database(db_path) as db:
            if folder is None:
                asset = db.execute("SELECT name, mime, image FROM media WHERE id = ?", (media_id,)).fetchone()
            else:
                asset = db.execute(
                    "SELECT media_folders.name, media.mime, media.image FROM media_folders JOIN media USING (id) "
                    "WHERE folder = ? AND id = ?", (folder, media_id),
                ).fetchone()
        if not asset:
            abort(404)
        data, mime, etag = asset["image"], asset["mime"], media_id
        if low_memory_player and mime in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            etag = f"{media_id}-low-memory-v1"
            if request.if_none_match.contains_weak(etag):
                return Response(status=304, headers={"ETag": f'"{etag}"', "Cache-Control": "public, max-age=86400"})
            with playback_image_lock:
                data, mime = playback_image(data, mime, PLAYBACK_IMAGE_EDGE)
        return send_file(io.BytesIO(data), mimetype=mime,
                         download_name=asset["name"], etag=etag, max_age=86400)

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
        calendar_refresh = CalendarRefresh(db_path)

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
            now = datetime.now(timezone.utc)
            with database(db_path) as db:
                settings = display_settings(db)
                selected = display_language(db)
                calendars = [(frame, db.execute("SELECT * FROM calendar_sources WHERE id = ?",
                                                 (frame["id"],)).fetchone())
                             for frame in settings["frames"] if frame["kind"] == "calendar"]
            agenda = {frame["id"]: calendar_view(frame, source, now) for frame, source in calendars}
            calendar_refresh.schedule(calendars, now)
            response = jsonify(dict(settings, language=selected, agenda=agenda,
                                    system=system_values(installed, settings["rotation"])))
            response.headers["Cache-Control"] = "no-store"
            return response

        @app.get("/media/<uuid:media_id>")
        def player_media(media_id):
            with database(db_path) as db:
                settings = display_settings(db)
            if not any(str(media_id) in ids for ids in media_references(settings).values()):
                abort(404)
            return media_response(str(media_id))

        @app.get("/fonts/<font_id>")
        def player_font(font_id):
            if font_id not in BUILTIN_FONTS:
                with database(db_path) as db:
                    frames = display_settings(db)["frames"]
                if not any(frame.get(field) == font_id for frame in frames for field in frame_font_fields(frame)):
                    abort(404)
            return font_response(font_id)

        return app

    secret_path = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "admin-auth.json"
    auth = json.loads(secret_path.read_text())
    app.config.update(SECRET_KEY=auth["session_key"], SESSION_COOKIE_NAME="tv_display_admin",
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=True,
                      SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=28800)
    app.session_interface = AdminSessionInterface()
    metrics_path = db_path.with_name("host-metrics.sqlite3")
    if os.environ.get("TV_DISPLAY_MONITOR") == "1":
        host_metrics.start(metrics_path, host_status)
    failures = deque()
    login_lock = Lock()

    @app.context_processor
    def form_token():
        return {"csrf": session.setdefault("csrf", secrets.token_urlsafe(32)),
                "dev_build": installed.get("channel") == "dev",
                "build_version": installed.get("semver", "Source")}

    @app.before_request
    def check_form_token():
        if request.method in ("POST", "PUT", "DELETE"):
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

    @app.get("/host")
    @signed_in
    def host():
        return render_template("host.html", section="host", power_available=os.environ.get("TV_DISPLAY_POWER") == "1")

    @app.post("/host/language")
    @signed_in
    def set_language():
        selected = request.form.get("language")
        if selected not in LANGUAGES:
            abort(400)
        with database(db_path) as db:
            db.execute("UPDATE display SET language = ? WHERE id = 1", (selected,))
        return redirect(url_for("host"), code=303)

    @app.get("/api/preview")
    @signed_in
    def preview():
        with database(db_path) as db:
            layout = db.execute("SELECT pushed_at, rotation FROM display WHERE id = 1").fetchone()
        try:
            captured = SCREENSHOT.stat().st_mtime
            if not os.access(SCREENSHOT, os.R_OK):
                captured = None
        except OSError:
            captured = None
        return dict(hostname=socket.gethostname(), layout_pushed=layout["pushed_at"],
                    rotation=layout["rotation"], captured_at=captured,
                    stale=captured is not None and time.time() - captured > 90)

    @app.get("/api/preview/image")
    @signed_in
    def preview_image():
        try:
            # Open before serving so a concurrent atomic capture cannot change this response.
            stream = SCREENSHOT.open("rb")
        except OSError:
            abort(404)
        return send_file(stream, mimetype="image/png", download_name="screen.png")

    @app.get("/api/host/history")
    @signed_in
    def metric_history():
        now = int(time.time())
        try:
            samples = host_metrics.history(metrics_path, now)
        except sqlite3.Error:
            return {"error": "Host metric history is temporarily unavailable."}, 503
        return dict(samples=samples, now=now, interval=host_metrics.INTERVAL,
                    duration=host_metrics.HISTORY_SECONDS)

    @app.post("/api/host/power")
    @signed_in
    def host_power():
        payload = request.get_json()
        action = payload.get("action") if isinstance(payload, dict) else None
        if action not in ("reboot", "poweroff"):
            return {"error": "Choose restart or shutdown."}, 400
        if os.environ.get("TV_DISPLAY_POWER") != "1":
            return {"error": "Power controls require the updated host installation."}, 503
        state = software_updates.get_status(db_path.with_name("update-request.json"), installed)
        if state["phase"] in software_updates.ACTIVE_PHASES:
            return {"error": "Wait for software installation to finish before changing power state."}, 409
        method = {"reboot": "Reboot", "poweroff": "PowerOff"}[action]
        try:
            subprocess.run(["busctl", "--system", "call", "org.freedesktop.login1",
                            "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                            method, "b", "false"], check=True, timeout=10, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            return {"error": "The host did not authorize or complete the power request. Check the installed power policy."}, 503
        return {"action": action}, 202

    def private_calendar_setup():
        host = urlsplit(request.host_url).hostname
        local = host in ("localhost", "127.0.0.1", "::1") and request.remote_addr in ("127.0.0.1", "::1")
        return request.is_secure or local

    @app.get("/content")
    @signed_in
    def content():
        return render_template("content.html", section="content", frame_limit=FRAME_LIMIT,
                               calendar_setup=private_calendar_setup())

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

    def image_library(db):
        folders = {folder: [] for folder in MEDIA_FOLDERS}
        for row in db.execute("SELECT folder, id, name FROM media_folders ORDER BY rowid DESC"):
            folders[row["folder"]].append(dict(id=row["id"], name=row["name"]))
        return folders

    def libraries(db):
        fonts = db.execute("SELECT id, name FROM fonts ORDER BY rowid DESC").fetchall()
        return dict(library=image_library(db),
                    fonts=[dict(id=font_id, name=face[0]) for font_id, face in BUILTIN_FONTS.items()]
                    + [dict(asset) for asset in fonts])

    def validate_editor_layout(db, payload, fallback=None):
        assets = libraries(db)
        media = {folder: {asset["id"] for asset in files} for folder, files in assets["library"].items()}
        return validate_layout(payload, media, {asset["id"] for asset in assets["fonts"]}, fallback)

    def saved_layout_names(db):
        return [row["name"] for row in db.execute("SELECT name FROM saved_layouts ORDER BY name COLLATE NOCASE")]

    @app.get("/api/layout")
    @signed_in
    def layout():
        with database(db_path) as db:
            settings = display_settings(db)
            return dict(settings, **libraries(db), screen=screen_size(settings["rotation"]),
                        system=system_values(installed, settings["rotation"]), system_fields=SYSTEM_FIELDS,
                        saved_layouts=saved_layout_names(db),
                        calendar_sources=[row["id"] for row in db.execute("SELECT id FROM calendar_sources")])

    @app.put("/api/layout")
    @signed_in
    def save_layout():
        payload = request.get_json()
        if not isinstance(payload, dict) or type(payload.get("revision")) is not int:
            return {"error": "Layout data is invalid."}, 400
        with database(db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                layout = validate_editor_layout(db, payload, display_settings(db))
            except (ValueError, AttributeError, TypeError) as error:
                return {"error": str(error) or "Invalid frame."}, 400
            updated = db.execute(
                "UPDATE display SET frames = ?, background = ?, rotation = ?, revision = revision + 1, pushed_at = ? "
                "WHERE id = 1 AND revision = ?",
                (json.dumps(layout["frames"]), json.dumps(layout["background"]), layout["rotation"], int(time.time()), payload["revision"]),
            )
            if not updated.rowcount:
                return {"error": "The display changed in another session. Reload before saving."}, 409
            return display_settings(db)

    @app.put("/api/calendar/<uuid:frame_id>")
    @signed_in
    def configure_calendar(frame_id):
        # The LAN HTTP proxy also connects from loopback. Keep feed secrets
        # on HTTPS or a localhost SSH forward.
        if not private_calendar_setup():
            return {"error": "Use the HTTPS admin address or an SSH tunnel to change a private subscription."}, 403
        payload = request.get_json()
        if not isinstance(payload, dict) or "url" not in payload:
            return {"error": "Enter a calendar subscription link."}, 400
        url = payload["url"]
        if url is not None:
            try:
                url = subscription_url(url)
            except ValueError:
                return {"error": "Enter a valid HTTPS or webcal subscription link."}, 400
        with database(db_path) as db:
            if url is None:
                db.execute("DELETE FROM calendar_sources WHERE id = ?", (str(frame_id),))
            else:
                db.execute(
                    "INSERT INTO calendar_sources (id, url) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET "
                    "url = excluded.url, events = '[]', attempted = 0, refreshed = NULL, error = NULL "
                    "WHERE calendar_sources.url <> excluded.url", (str(frame_id), url),
                )
        return {"configured": url is not None}

    @app.get("/api/layout/saved")
    @signed_in
    def restore_layout():
        with database(db_path) as db:
            row = db.execute("SELECT layout FROM saved_layouts WHERE name = ?", (request.args.get("name"),)).fetchone()
            if row is None:
                return {"error": "That saved layout is no longer available."}, 404
            return json.loads(row["layout"])

    @app.put("/api/layout/saved")
    @signed_in
    def save_snapshot():
        payload = request.get_json()
        name = payload.get("name") if isinstance(payload, dict) else None
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            return {"error": "Enter a layout name of up to 80 characters."}, 400
        with database(db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                layout = validate_editor_layout(db, payload)
            except (ValueError, AttributeError, TypeError) as error:
                return {"error": str(error) or "Invalid layout."}, 400
            db.execute("INSERT INTO saved_layouts VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET layout = excluded.layout",
                       (name.strip(), json.dumps(layout)))
            return {"saved_layouts": saved_layout_names(db)}

    @app.post("/api/layout/export")
    @signed_in
    def export_layout():
        with database(db_path) as db:
            db.execute("BEGIN")
            try:
                layout = validate_editor_layout(db, request.get_json())
            except (ValueError, AttributeError, TypeError) as error:
                return {"error": str(error) or "Invalid layout."}, 400
            archive = write_archive(db, layout, BUILTIN_FONTS)
        return send_file(archive, mimetype="application/zip", as_attachment=True, download_name="tv-display-layout.zip")

    @app.post("/api/layout/import")
    @signed_in
    def import_layout():
        request.max_content_length = ARCHIVE_LIMIT + 65536
        asset = request.files.get("layout")
        if not asset or not asset.filename:
            return {"error": "Choose a layout ZIP to import."}, 400
        try:
            with database(db_path) as db:
                db.execute("BEGIN IMMEDIATE")
                # Use the spooled upload's file directly for seekable ZIP reads.
                with open(asset.stream.fileno(), "rb", closefd=False) as package:
                    layout = read_archive(db, package, BUILTIN_FONTS, validate_layout)
                for frame in layout["frames"]:
                    if frame["kind"] == "calendar":
                        frame["id"] = str(uuid.uuid4())
                return dict(layout, **libraries(db))
        except LibraryFull as error:
            return {"error": str(error)}, 413
        except (ValueError, TypeError, AttributeError) as error:
            return {"error": str(error) or "Invalid layout."}, 400

    @app.put("/api/rotation")
    @signed_in
    def rotate():
        payload = request.get_json()
        rotation = payload.get("rotation") if isinstance(payload, dict) else None
        if type(rotation) is not int or rotation not in ROTATIONS:
            return {"error": "Choose 0°, 90°, 180° or 270°."}, 400
        with database(db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            settings = display_settings(db)
            previous = settings["rotation"]
            if previous == rotation:
                return settings
            frames = settings["frames"]
            if (previous - rotation) % 180:
                old_screen = screen_size(previous)
                new_width, new_height = old_screen["height"], old_screen["width"]
                for frame in frames:
                    width = frame["w"] * old_screen["width"] / new_width
                    height = frame["h"] * old_screen["height"] / new_height
                    minimum = 10 if frame["kind"] == "image" else 50
                    lower = max(minimum / width, minimum / height)
                    upper = min(FRAME_LIMIT / width, FRAME_LIMIT / height)
                    if lower > upper:
                        return {"error": "A frame's proportions exceed the supported size in this orientation."}, 400
                    scale = min(max(1, lower), upper)
                    frame["w"] = round(width * scale)
                    frame["h"] = round(height * scale)
            db.execute("UPDATE display SET rotation = ?, frames = ?, revision = revision + 1, pushed_at = ? WHERE id = 1",
                       (rotation, json.dumps(frames), int(time.time())))
            return display_settings(db)

    @app.get("/api/media")
    @signed_in
    def browse_media():
        with database(db_path) as db:
            db.execute("BEGIN")
            folders = image_library(db)
            usage = media_usage(db)
        for folder, files in folders.items():
            for asset in files:
                references = usage.get((folder, asset["id"]), [])
                asset.update(published=None in references, layouts=[name for name in references if name is not None])
        return folders

    @app.delete("/api/media/<folder>/<uuid:media_id>")
    @signed_in
    def delete_media(folder, media_id):
        if folder not in MEDIA_FOLDERS:
            abort(404)
        asset_id = str(media_id)
        with database(db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            if media_usage(db).get((folder, asset_id)):
                return {"error": "This file is locked by a saved or published layout."}, 409
            removed = db.execute("DELETE FROM media_folders WHERE folder = ? AND id = ?", (folder, asset_id))
            if not removed.rowcount:
                return {"error": "This file is no longer in the folder."}, 404
            db.execute("DELETE FROM media WHERE id = ? AND NOT EXISTS (SELECT 1 FROM media_folders WHERE id = ?)",
                       (asset_id, asset_id))
        return {"deleted": asset_id}

    @app.post("/api/media")
    @signed_in
    def upload():
        folder = request.form.get("folder", "slideshows")
        if folder not in MEDIA_FOLDERS:
            return {"error": "Choose a file folder."}, 400
        asset = request.files.get("image")
        if not asset or not asset.filename:
            return {"error": "Choose an image to upload."}, 400
        data = asset.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            return {"error": "Upload images up to 12 MiB each."}, 413
        try:
            mime = image_type(data)
            data, mime = uploaded_image(data, mime)
            name = asset_name(asset.filename, 128, "Image")
            with database(db_path) as db:
                db.execute("BEGIN IMMEDIATE")
                return store_image(db, folder, name, mime, data)
        except LibraryFull as error:
            return {"error": str(error)}, 413
        except ValueError as error:
            return {"error": str(error)}, 400

    @app.get("/media/<uuid:media_id>")
    @signed_in
    def admin_media(media_id):
        return media_response(str(media_id))

    @app.get("/media/<folder>/<uuid:media_id>")
    @signed_in
    def admin_folder_media(folder, media_id):
        if folder not in MEDIA_FOLDERS:
            abort(404)
        return media_response(str(media_id), folder)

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
            name = asset_name(Path(asset.filename).stem, 80, "Uploaded font")
            with database(db_path) as db:
                db.execute("BEGIN IMMEDIATE")
                return store_font(db, name, data)
        except LibraryFull as error:
            return {"error": str(error)}, 413
        except ValueError as error:
            return {"error": str(error)}, 400

    return app
