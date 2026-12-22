"""Private iCalendar subscriptions and the persistent agenda shown by the kiosk."""

from datetime import datetime, time, timedelta, timezone
from http.client import HTTPSConnection, HTTPException
from ipaddress import ip_address
import json
import socket
import sqlite3
from threading import Lock, Thread
from time import monotonic
from urllib.parse import urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_FEED = 2 * 1024 * 1024
MAX_DAYS = 90
MAX_EVENTS = 50
CACHE_EVENTS = 1024
DEFAULT_TITLE = "Untitled event"


def subscription_url(value):
    if (not isinstance(value, str) or not value or len(value) > 4096
            or any(ord(char) < 33 or ord(char) > 126 or char == "\\" for char in value)):
        raise ValueError("Enter an HTTPS iCalendar subscription link.")
    parsed = urlsplit(value)
    if (parsed.scheme not in ("https", "webcal") or not parsed.hostname or parsed.fragment
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (443, None)):
        raise ValueError("Enter an HTTPS iCalendar subscription link.")
    return urlunsplit(("https", parsed.netloc, parsed.path or "/", parsed.query, ""))


def public_addresses(host):
    addresses = []
    for _, _, _, _, sockaddr in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        address = ip_address(sockaddr[0])
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise ValueError("Calendar subscriptions must use a public HTTPS host.")
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise ValueError("The calendar host could not be resolved.")
    return addresses


class FeedConnection(HTTPSConnection):
    def connect(self):
        # Connect only to an address from the validated DNS lookup. TLS still
        # validates the certificate against the original subscription hostname.
        deadline = monotonic() + self.timeout
        for address in public_addresses(self.host):
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            try:
                raw = socket.create_connection((str(address), self.port), remaining)
            except OSError:
                continue
            try:
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            except OSError:
                raw.close()
                raise
            return
        raise OSError("Calendar host is unreachable.")


def fetch_feed(url):
    deadline = monotonic() + 20
    for _ in range(4):
        parsed = urlsplit(subscription_url(url))
        target = urlunsplit(("", "", parsed.path, parsed.query, ""))
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("The calendar feed took too long to download.")
        connection = FeedConnection(parsed.hostname, timeout=min(remaining, 8))
        try:
            connection.request("GET", target, headers={"Accept": "text/calendar, text/plain;q=0.8"})
            with connection.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308) and response.getheader("Location"):
                    url = urljoin(parsed.geturl(), response.getheader("Location"))
                    continue
                if response.status != 200:
                    raise ValueError("The calendar server did not return a feed.")
                data = bytearray()
                while len(data) <= MAX_FEED:
                    if monotonic() >= deadline:
                        raise TimeoutError("The calendar feed took too long to download.")
                    block = response.read1(min(65536, MAX_FEED + 1 - len(data)))
                    if not block:
                        return bytes(data)
                    data.extend(block)
                raise ValueError("The calendar feed is too large.")
        finally:
            connection.close()
    raise ValueError("The calendar feed redirected too many times.")


def calendar_options(frame):
    days, limit, minutes = (frame.get(key) for key in ("days", "limit", "minutes"))
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ValueError(f"Choose between 1 and {MAX_DAYS} days ahead.")
    if type(limit) is not int or not 1 <= limit <= MAX_EVENTS:
        raise ValueError(f"Choose between 1 and {MAX_EVENTS} events.")
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ValueError("Choose a calendar refresh interval from 1 to 1,440 minutes.")
    zone = frame.get("timezone")
    if not isinstance(zone, str) or not zone or len(zone) > 80:
        raise ValueError("Enter a calendar time zone such as Europe/Stockholm.")
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("Enter a calendar time zone such as Europe/Stockholm.") from error
    options = dict(days=days, limit=limit, minutes=minutes, timezone=zone)
    if "hide_keyword" in frame:
        keyword = frame["hide_keyword"]
        if not isinstance(keyword, str) or len(keyword) > 160:
            raise ValueError("Enter a hidden title keyword of up to 160 characters.")
        options["hide_keyword"] = keyword.strip()
    return options


def local_datetime(value, zone):
    if isinstance(value, datetime):
        return value.replace(tzinfo=zone) if value.tzinfo is None else value.astimezone(zone)
    return datetime.combine(value, time.min, zone)


def parse_feed(data, zone, now):
    from icalendar import Calendar
    import recurring_ical_events

    calendar = Calendar.from_ical(data)
    if calendar.name != "VCALENDAR":
        raise ValueError("The response is not an iCalendar feed.")

    # Limit unusually dense rules before expanding them on the Pi.
    for event in calendar.walk("VEVENT"):
        rule = event.get("RRULE", {})
        if not hasattr(rule, "get"):
            raise ValueError("The calendar contains an invalid recurrence rule.")
        if any(freq in ("SECONDLY", "MINUTELY", "HOURLY") for freq in rule.get("FREQ", [])):
            raise ValueError("The calendar contains an unsupported high-frequency recurrence.")
        if any(len(rule.get(part, [])) > 1 for part in ("BYHOUR", "BYMINUTE", "BYSECOND")):
            raise ValueError("The calendar contains an unsupported high-frequency recurrence.")

    today = now.astimezone(zone).date()
    # Read a rolling horizon so an offline kiosk can keep showing upcoming
    # events even after midnight or after the configured look-ahead changes.
    begin = today - timedelta(days=1)
    end = today + timedelta(days=MAX_DAYS + 2)
    query = recurring_ical_events.of(calendar)
    events = []
    for item in query.between(begin, end):
        if str(item.get("STATUS", "")).upper() == "CANCELLED" or "DTSTART" not in item:
            continue
        start = item.decoded("DTSTART")
        all_day = not isinstance(start, datetime)
        if "DTEND" in item:
            finish = item.decoded("DTEND")
        elif "DURATION" in item:
            finish = start + item.decoded("DURATION")
        else:
            finish = start + timedelta(days=int(all_day))
        if all_day:
            if finish <= today:
                continue
            entry_start, entry_end = start.isoformat(), finish.isoformat()
        else:
            entry_start = int(local_datetime(start, zone).timestamp())
            entry_end = int(local_datetime(finish, zone).timestamp())
            if max(entry_start, entry_end) < now.timestamp():
                continue
        summary = item.get("SUMMARY")
        event = dict(title=str(summary or DEFAULT_TITLE)[:240], start=entry_start, end=entry_end, all_day=all_day)
        if not summary:
            event["untitled"] = True
        events.append(event)
    events.sort(key=lambda event: event_order(event, zone))
    return events[:CACHE_EVENTS]


def event_order(event, zone):
    if event["all_day"]:
        return (datetime.fromisoformat(event["start"]).replace(tzinfo=zone).timestamp(), 0)
    return (event["start"], 1)


def calendar_view(frame, source, now):
    if source is None:
        return {"events": [], "status": "unconfigured"}
    if source["refreshed"] is None:
        return {"events": [], "status": source["error"] or "waiting"}

    zone = ZoneInfo(frame["timezone"])
    today = now.astimezone(zone).date()
    end = today + timedelta(days=frame["days"])
    end_timestamp = local_datetime(end, zone).timestamp()
    now_timestamp = now.timestamp()
    keyword = frame.get("hide_keyword", "").casefold()
    events = []
    for event in json.loads(source["events"]):
        if keyword and not event.get("untitled") and keyword in event["title"].casefold():
            continue
        if event["all_day"]:
            upcoming = event["end"] > today.isoformat() and event["start"] < end.isoformat()
        else:
            upcoming = (event["end"] > now_timestamp or event["start"] >= now_timestamp) and event["start"] < end_timestamp
        if upcoming:
            events.append(event)
    events.sort(key=lambda event: event_order(event, zone))
    return {"events": events[:frame["limit"]], "status": "cached" if source["error"] else "ready"}


class CalendarRefresh:
    def __init__(self, path):
        self.path = path
        self.lock = Lock()

    def schedule(self, calendars, now):
        due = []
        timestamp = int(now.timestamp())
        for frame, source in calendars:
            if source is None:
                continue
            interval = frame["minutes"] * 60
            if source["error"] or source["refreshed"] is None:
                interval = min(interval, 300)
            if source["attempted_zone"] != frame["timezone"] or source["attempted"] + interval <= timestamp:
                due.append((frame, source["url"]))
        if due and self.lock.acquire(blocking=False):
            Thread(target=self.refresh, args=(due,), daemon=True).start()

    def refresh(self, calendars):
        try:
            for frame, url in calendars:
                attempted = int(datetime.now(timezone.utc).timestamp())
                with sqlite3.connect(self.path) as db:
                    claimed = db.execute("UPDATE calendar_sources SET attempted = ?, attempted_zone = ? WHERE id = ? AND url = ?",
                                         (attempted, frame["timezone"], frame["id"], url)).rowcount
                if not claimed:
                    continue
                try:
                    events = parse_feed(fetch_feed(url), ZoneInfo(frame["timezone"]), datetime.now(timezone.utc))
                except ImportError:
                    self.store_error(frame["id"], url, attempted, "dependencies")
                except (OSError, ValueError, TypeError, HTTPException, KeyError, OverflowError, RuntimeError, AttributeError):
                    self.store_error(frame["id"], url, attempted, "unavailable")
                else:
                    with sqlite3.connect(self.path) as db:
                        db.execute("UPDATE calendar_sources SET events = ?, refreshed = ?, error = NULL "
                                   "WHERE id = ? AND url = ? AND attempted = ?",
                                   (json.dumps(events), int(datetime.now(timezone.utc).timestamp()), frame["id"], url, attempted))
        finally:
            self.lock.release()

    def store_error(self, frame_id, url, attempted, error):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE calendar_sources SET error = ? WHERE id = ? AND url = ? AND attempted = ?",
                       (error, frame_id, url, attempted))
