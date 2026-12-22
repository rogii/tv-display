"""Calendar parsing, private subscriptions and persistent playback."""

from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from app import create_app, database
from calendar_feed import parse_feed, subscription_url
from layout_assets import store_font

HEADERS = {"X-CSRF-Token": "test-token"}
PRIVATE_LINK = "https://calendar.example/subscriptions/private-test-token.ics"


def feed(*lines):
    content = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//TV display test//EN", *lines, "END:VCALENDAR"]
    return ("\r\n".join(content) + "\r\n").encode()


def event(identifier, name, *lines):
    return ["BEGIN:VEVENT", f"UID:{identifier}", "DTSTAMP:20260101T000000Z", f"SUMMARY:{name}",
            *lines, "END:VEVENT"]


class CalendarTests(unittest.TestCase):
    def make_display(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        (self.directory / "admin-auth.json").write_text(json.dumps({
            "username": "admin", "session_key": "test-only-key", "password_hash": "unused",
        }))
        with patch.dict("os.environ", STATE_DIRECTORY=directory.name, CREDENTIALS_DIRECTORY=directory.name):
            with patch.dict("os.environ", TV_DISPLAY_ROLE="admin"):
                admin = create_app().test_client()
            with patch.dict("os.environ", TV_DISPLAY_ROLE="player"):
                player = create_app().test_client()
        with admin.session_transaction() as session:
            session.update(user="admin", csrf=HEADERS["X-CSRF-Token"])
        return admin, player

    def test_calendar_expands_and_filters_recurrence(self):
        now = datetime(2026, 9, 1, 7, tzinfo=timezone.utc)
        zone = ZoneInfo("Europe/Stockholm")
        body = feed(
            *event("one", "Stockholm meeting", "DTSTART;TZID=Europe/Stockholm:20260901T103000",
                   "DTEND;TZID=Europe/Stockholm:20260901T110000", "RRULE:FREQ=DAILY;COUNT=3",
                   "EXDATE;TZID=Europe/Stockholm:20260902T103000"),
            *event("two", "All-day event", "DTSTART;VALUE=DATE:20260901", "DTEND;VALUE=DATE:20260902"),
            *event("three", "Cancelled event", "DTSTART:20260901T110000Z", "STATUS:CANCELLED"),
        )
        events = parse_feed(body, zone, now)
        self.assertEqual([entry["title"] for entry in events], ["All-day event", "Stockholm meeting", "Stockholm meeting"])
        self.assertTrue(events[0]["all_day"])
        self.assertEqual(events[0]["start"], "2026-09-01")
        self.assertEqual(datetime.fromtimestamp(events[1]["start"], timezone.utc).hour, 8)
        self.assertEqual(datetime.fromtimestamp(events[2]["start"], timezone.utc).day, 3)

    def test_refresh_failure_retains_cache_and_portable_layout_hides_subscription(self):
        admin, player = self.make_display()
        frame = dict(id=str(uuid4()), name="Agenda", kind="calendar", x=0, y=0, w=400, h=400, angle=0,
                     days=2, limit=1, minutes=1, timezone="UTC")
        layout = dict(rotation=0, background=dict(color="#080e12", image=None), frames=[frame])
        source = f'/api/calendar/{frame["id"]}'
        lan = admin.put(source, base_url="http://hiq-tv1.local:8081", headers=HEADERS, json={"url": PRIVATE_LINK})
        self.assertEqual(lan.status_code, 403)
        self.assertEqual(admin.put(source, headers=HEADERS, json={"url": PRIVATE_LINK}).status_code, 200)
        self.assertEqual(admin.put("/api/layout", headers=HEADERS, json=dict(layout, revision=0)).status_code, 200)
        self.assertNotIn(PRIVATE_LINK, admin.get("/api/layout").get_data(as_text=True))

        today = datetime.now(timezone.utc).date()
        tomorrow = (today + timedelta(days=1)).strftime("%Y%m%d")
        later = (today + timedelta(days=7)).strftime("%Y%m%d")
        body = feed(*event("one", "First event", f"DTSTART;VALUE=DATE:{tomorrow}"),
                    *event("two", "Second event", f"DTSTART;VALUE=DATE:{tomorrow}"),
                    *event("three", "Farther away", f"DTSTART;VALUE=DATE:{later}"))

        def check_status(status):
            for _ in range(40):
                current = player.get("/api/display").json["agenda"][frame["id"]]
                if current["status"] == status:
                    return current["events"]
                time.sleep(.025)
            self.fail(f"Calendar did not reach {status}")

        with patch("calendar_feed.fetch_feed", return_value=body) as fetch:
            events = check_status("ready")
            fetch.assert_called_once_with(PRIVATE_LINK)
        self.assertEqual([item["title"] for item in events], ["First event"])

        with database(self.directory / "display.sqlite3") as db:
            db.execute("UPDATE calendar_sources SET attempted = 0")
        with patch("calendar_feed.fetch_feed", side_effect=OSError("offline")) as fetch:
            self.assertEqual(check_status("cached"), events)
            fetch.assert_called_once_with(PRIVATE_LINK)
        with patch.dict("os.environ", STATE_DIRECTORY=str(self.directory), TV_DISPLAY_ROLE="player"):
            restarted = create_app().test_client()
        self.assertEqual(restarted.get("/api/display").json["agenda"][frame["id"]]["events"], events)

        frame["hide_keyword"] = "   ST eve  "
        self.assertEqual(admin.put("/api/layout", headers=HEADERS, json=dict(layout, revision=1)).status_code, 200)
        filtered = restarted.get("/api/display").json
        self.assertEqual(filtered["frames"][0]["hide_keyword"], "ST eve")
        self.assertEqual([item["title"] for item in filtered["agenda"][frame["id"]]["events"]], ["Second event"])

        frame["hide_keyword"] = ""
        frame["limit"] = 10
        self.assertEqual(admin.put("/api/layout", headers=HEADERS, json=dict(layout, revision=2)).status_code, 200)
        agenda = restarted.get("/api/display").json["agenda"][frame["id"]]
        self.assertEqual([item["title"] for item in agenda["events"]], ["First event", "Second event"])

        archive = admin.post("/api/layout/export", headers=HEADERS, json=layout)
        self.addCleanup(archive.close)
        self.assertEqual(archive.status_code, 200)
        with ZipFile(io.BytesIO(archive.data)) as package:
            self.assertNotIn(b"private-test-token", package.read("layout.json"))
            self.assertNotIn(b"First event", package.read("layout.json"))
        imported = admin.post("/api/layout/import", headers=HEADERS,
                              data={"layout": (io.BytesIO(archive.data), "layout.zip")})
        self.assertEqual(imported.status_code, 200)
        self.assertNotEqual(imported.json["frames"][0]["id"], frame["id"])

    def test_calendar_appearance_and_uploaded_font_round_trip(self):
        admin, player = self.make_display()
        font_data = b"OTTOcalendar-test-font"
        with database(self.directory / "display.sqlite3") as db:
            font, _ = store_font(db, "Calendar face", font_data)
        options = dict(date_font=font["id"], date_size=90, date_color="#FAEA20", title_font="serif",
                       title_size=140, title_color="#60fea0", date_width=30, column_gap=60,
                       row_gap=25, show_heading=False, wrap_titles=True, hide_keyword="Private")
        frame = dict(id=str(uuid4()), name="Agenda", kind="calendar", x=0, y=0, w=400, h=400,
                     days=14, limit=8, minutes=15, timezone="UTC", **options)
        layout = dict(rotation=0, background=dict(color="#080e12", image=None), frames=[frame])
        self.assertEqual(player.get(f'/fonts/{font["id"]}').status_code, 404)
        self.assertEqual(admin.put("/api/layout", headers=HEADERS, json=dict(layout, revision=0)).status_code, 200)
        self.assertEqual(player.get(f'/fonts/{font["id"]}').data, font_data)
        archive = admin.post("/api/layout/export", headers=HEADERS, json=layout)
        self.addCleanup(archive.close)
        self.assertEqual(archive.status_code, 200)
        with ZipFile(io.BytesIO(archive.data)) as package:
            self.assertEqual(package.read(f'fonts/{font["id"]}'), font_data)
        imported = admin.post("/api/layout/import", headers=HEADERS,
                              data={"layout": (io.BytesIO(archive.data), "layout.zip")})
        self.assertEqual(imported.status_code, 200)
        options["date_color"] = "#faea20"
        for result in (player.get("/api/display"), imported):
            saved = result.json["frames"][0]
            self.assertEqual({key: saved[key] for key in options}, options)

        for field, invalid in {"date_font": [], "title_color": "red", "column_gap": -1,
                               "show_heading": 0, "hide_keyword": "x" * 161}.items():
            invalid_layout = dict(layout, revision=1, frames=[dict(frame, **{field: invalid})])
            with self.subTest(field=field):
                self.assertEqual(admin.put("/api/layout", headers=HEADERS, json=invalid_layout).status_code, 400)

    def test_webcal_scheme_is_normalized_to_https(self):
        self.assertEqual(subscription_url("webcal://calendar.example/private.ics"),
                         "https://calendar.example/private.ics")
        with self.assertRaises(ValueError):
            subscription_url("http://calendar.example/private.ics")
