"""Persist timestamped console events independently of scientific checkpoints."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from sc_analyst.storage import now, read_json


def legacy_activity(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Describe only historical events whose timestamps were actually recorded."""
    records = []
    if manifest.get("created_at"):
        records.append({"at": manifest["created_at"], "stage": "run", "event": "created", "message": "Analysis created. Detailed processing history was not recorded by this version.", "level": "info"})
    for event in manifest.get("events", []):
        records.append({"at": event.get("at"), "stage": event.get("stage") or "run", "event": event.get("event", "recorded"), "message": event.get("message") or str(event.get("event", "Recorded stage event")).replace("_", " "), "level": "info"})
    return [{"id": index, **record} for index, record in enumerate(records, start=1)]


def record_activity(run: Path, stage: str, event: str, message: str, level: str = "info", at: str | None = None) -> None:
    """Atomically append one event from the coordinator or scientific subprocess."""
    with closing(sqlite3.connect(run / "activity.sqlite3", timeout=30)) as database, database:
        database.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at TEXT, stage TEXT NOT NULL, event TEXT NOT NULL, message TEXT NOT NULL, level TEXT NOT NULL)")
        if not database.execute("SELECT 1 FROM events LIMIT 1").fetchone() and (run / "run.json").exists():
            for record in legacy_activity(read_json(run / "run.json")):
                database.execute("INSERT INTO events (at,stage,event,message,level) VALUES (?,?,?,?,?)", tuple(record[key] for key in ("at", "stage", "event", "message", "level")))
        database.execute("INSERT INTO events (at,stage,event,message,level) VALUES (?,?,?,?,?)", (at or now(), stage, event, message, level))


def read_activity(run: Path, after: int = 0, limit: int = 250) -> dict[str, Any]:
    """Page recorded events by insertion order without inventing older history."""
    if not (run / "activity.sqlite3").exists():
        events = [record for record in legacy_activity(read_json(run / "run.json")) if record["id"] > after][:limit]
    else:
        with closing(sqlite3.connect(f"{(run / 'activity.sqlite3').resolve().as_uri()}?mode=ro", uri=True, timeout=30)) as database:
            database.row_factory = sqlite3.Row
            events = [dict(row) for row in database.execute("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (after, limit))]
    return {"events": events, "cursor": events[-1]["id"] if events else after, "has_more": len(events) == limit}
