"""Collect bounded host history independently of browser sessions."""

import logging
from pathlib import Path
import sqlite3
from threading import Thread
import time

INTERVAL = 60
HISTORY_SECONDS = 3 * 60 * 60


def cpu_times():
    fields = [int(value) for value in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    return sum(fields), sum(fields[3:5])


def cpu_usage(previous, current):
    if previous is None:
        return None
    total, idle = (current[i] - previous[i] for i in range(2))
    if total <= 0 or idle < 0:
        return None
    return round(max(0, min(100, 100 * (total - idle) / total)), 1)


def temperature():
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


def record(path, status, cpu, now):
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS samples (
            timestamp INTEGER PRIMARY KEY, cpu REAL, memory REAL, disk REAL, temperature REAL
        )""")
        db.execute("INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?, ?)", (
            now // INTERVAL * INTERVAL, cpu,
            round(100 * status["memory"]["used"] / status["memory"]["total"], 1),
            round(100 * status["disk"]["used"] / status["disk"]["total"], 1), temperature(),
        ))
        db.execute("DELETE FROM samples WHERE timestamp < ?", (now - HISTORY_SECONDS,))


def history(path, now=None):
    now = int(time.time()) if now is None else now
    if not path.exists():
        return []
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(
            "SELECT * FROM samples WHERE timestamp >= ? AND timestamp <= ? ORDER BY timestamp",
            (now - HISTORY_SECONDS, now),
        )]


def start(path, read_status):
    def collect():
        previous = None
        while True:
            try:
                current = cpu_times()
                record(path, read_status(), cpu_usage(previous, current), int(time.time()))
                previous = current
            except (OSError, ValueError, sqlite3.Error):
                previous = None
                logging.exception("Could not collect host metrics")
            time.sleep(INTERVAL)

    Thread(target=collect, name="host-metrics", daemon=True).start()
