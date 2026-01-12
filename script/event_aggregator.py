#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
import requests


EVENTS_URL = os.getenv("EVENTS_URL", "").strip()
EVENTS_TIMEOUT = int(os.getenv("EVENTS_TIMEOUT", "6"))


def iter_events(path, url):
    if url:
        try:
            resp = requests.get(url, timeout=EVENTS_TIMEOUT)
            resp.raise_for_status()
            text = resp.text
        except Exception:
            return
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except Exception:
                continue
            if isinstance(event, dict):
                yield event
        return

    if not path or not Path(path).exists():
        return
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except Exception:
                continue
            if isinstance(event, dict):
                yield event


def parse_time(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).timestamp()
        except Exception:
            continue
    return None


def pick_event_time(event):
    if not isinstance(event, dict):
        return ""
    return (
        event.get("end_time")
        or event.get("time")
        or event.get("timestamp")
        or event.get("start_time")
        or ""
    )


def to_int(value):
    try:
        return int(value)
    except Exception:
        return None


def update_latest(store, key, sort_key, event):
    if not key:
        return
    current = store.get(key)
    if not current or sort_key >= current[0]:
        store[key] = (sort_key, event)


def aggregate_events(path, url):
    latest_backup = {}
    latest_verify = {}
    latest_task = {}
    counts = {"total": 0, "backup": 0, "verify": 0, "restore": 0, "task": 0}

    for idx, event in enumerate(iter_events(path, url)):
        counts["total"] += 1
        event_type = str(event.get("type") or "").lower()
        backup_id = event.get("backup_id") or event.get("biz") or ""
        task_id = event.get("task_id") or ""
        event_time = pick_event_time(event)
        sort_key = (parse_time(event_time) or 0, idx)

        if event_type == "backup" and backup_id:
            counts["backup"] += 1
            update_latest(latest_backup, backup_id, sort_key, event)
        elif event_type == "verify" and backup_id:
            counts["verify"] += 1
            update_latest(latest_verify, backup_id, sort_key, event)
        elif event_type == "restore":
            counts["restore"] += 1

        if task_id:
            counts["task"] += 1
            update_latest(latest_task, task_id, sort_key, event)

    return {
        "latest_backup": {k: v[1] for k, v in latest_backup.items()},
        "latest_verify": {k: v[1] for k, v in latest_verify.items()},
        "latest_task": {k: v[1] for k, v in latest_task.items()},
        "counts": counts,
    }


def status_label(event):
    if not isinstance(event, dict):
        return ""
    status = event.get("status")
    if status:
        return str(status)
    if "success" in event:
        return "success" if event.get("success") else "failed"
    return ""


def extract_size(event):
    if not isinstance(event, dict):
        return None
    size = event.get("size")
    if size is None:
        size = event.get("tar_size")
    if size is None:
        size = event.get("file_size")
    return to_int(size)


def build_daily_rows(latest_backup, latest_verify):
    rows = []
    keys = set(latest_backup.keys()) | set(latest_verify.keys())
    for backup_id in keys:
        backup = latest_backup.get(backup_id)
        verify = latest_verify.get(backup_id)
        row = {
            "backup_id": backup_id,
            "backup_status": status_label(backup),
            "backup_time": pick_event_time(backup),
            "backup_size": extract_size(backup),
            "backup_file": (backup or {}).get("file") or (backup or {}).get("backup_file") or "",
            "backup_message": (backup or {}).get("message") or "",
            "verify_status": status_label(verify),
            "verify_time": pick_event_time(verify),
            "verify_total": to_int((verify or {}).get("total")),
            "verify_success": to_int((verify or {}).get("success_count") or (verify or {}).get("ok")),
            "verify_failed": to_int((verify or {}).get("failed")),
            "verify_message": (verify or {}).get("message") or "",
        }
        rows.append(row)
    return rows


def apply_pragmas(conn):
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")


def rebuild_db(conn):
    for stmt in [
        "DROP TABLE IF EXISTS backup_latest",
        "DROP TABLE IF EXISTS verify_latest",
        "DROP TABLE IF EXISTS task_latest",
        "DROP TABLE IF EXISTS daily_backup",
        "DROP TABLE IF EXISTS meta",
    ]:
        conn.execute(stmt)

    conn.execute(
        """
        CREATE TABLE backup_latest (
            backup_id TEXT PRIMARY KEY,
            status TEXT,
            event_time TEXT,
            size INTEGER,
            file TEXT,
            message TEXT,
            payload TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE verify_latest (
            backup_id TEXT PRIMARY KEY,
            task_id TEXT,
            status TEXT,
            event_time TEXT,
            total INTEGER,
            success_count INTEGER,
            failed INTEGER,
            cost_seconds INTEGER,
            message TEXT,
            payload TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE task_latest (
            task_id TEXT PRIMARY KEY,
            type TEXT,
            status TEXT,
            event_time TEXT,
            backup_id TEXT,
            message TEXT,
            payload TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE daily_backup (
            backup_id TEXT PRIMARY KEY,
            backup_status TEXT,
            backup_time TEXT,
            backup_size INTEGER,
            backup_file TEXT,
            backup_message TEXT,
            verify_status TEXT,
            verify_time TEXT,
            verify_total INTEGER,
            verify_success INTEGER,
            verify_failed INTEGER,
            verify_message TEXT,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )


def write_meta(conn, values):
    for key, value in values.items():
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (key, str(value)),
        )


def write_sqlite(db_path, result, source_label):
    latest_backup = result.get("latest_backup") or {}
    latest_verify = result.get("latest_verify") or {}
    latest_task = result.get("latest_task") or {}

    daily_rows = build_daily_rows(latest_backup, latest_verify)
    updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = sqlite3.connect(db_path)
    try:
        apply_pragmas(conn)
        conn.execute("BEGIN")
        rebuild_db(conn)

        for backup_id, event in latest_backup.items():
            conn.execute(
                """
                INSERT INTO backup_latest
                (backup_id, status, event_time, size, file, message, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    backup_id,
                    status_label(event),
                    pick_event_time(event),
                    extract_size(event),
                    event.get("file") or event.get("backup_file") or "",
                    event.get("message") or "",
                    json.dumps(event, ensure_ascii=False),
                ),
            )

        for backup_id, event in latest_verify.items():
            conn.execute(
                """
                INSERT INTO verify_latest
                (backup_id, task_id, status, event_time, total, success_count, failed, cost_seconds, message, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    backup_id,
                    event.get("task_id") or "",
                    status_label(event),
                    pick_event_time(event),
                    to_int(event.get("total")),
                    to_int(event.get("success_count") or event.get("ok")),
                    to_int(event.get("failed")),
                    to_int(event.get("cost_seconds") or event.get("cost")),
                    event.get("message") or "",
                    json.dumps(event, ensure_ascii=False),
                ),
            )

        for task_id, event in latest_task.items():
            conn.execute(
                """
                INSERT INTO task_latest
                (task_id, type, status, event_time, backup_id, message, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    event.get("type") or "",
                    status_label(event),
                    pick_event_time(event),
                    event.get("backup_id") or "",
                    event.get("message") or "",
                    json.dumps(event, ensure_ascii=False),
                ),
            )

        for row in daily_rows:
            conn.execute(
                """
                INSERT INTO daily_backup
                (
                    backup_id, backup_status, backup_time, backup_size, backup_file, backup_message,
                    verify_status, verify_time, verify_total, verify_success, verify_failed, verify_message, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row.get("backup_id"),
                    row.get("backup_status"),
                    row.get("backup_time"),
                    row.get("backup_size"),
                    row.get("backup_file"),
                    row.get("backup_message"),
                    row.get("verify_status"),
                    row.get("verify_time"),
                    row.get("verify_total"),
                    row.get("verify_success"),
                    row.get("verify_failed"),
                    row.get("verify_message"),
                    updated_at,
                ),
            )

        write_meta(
            conn,
            {
                "last_updated": updated_at,
                "source": source_label,
                "total_events": (result.get("counts") or {}).get("total", 0),
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser("aggregate jsonl events")
    parser.add_argument("--file", default="", help="path to backup_events.jsonl")
    parser.add_argument("--url", default="", help="http url of backup_events.jsonl")
    parser.add_argument("--out", default="", help="optional output json file")
    parser.add_argument("--db", default="", help="sqlite db path for derived data")
    parser.add_argument("--print", action="store_true", help="print json to stdout")
    args = parser.parse_args()

    url = args.url.strip() or EVENTS_URL
    if not url and not args.file:
        raise SystemExit("need --file or --url")
    result = aggregate_events(args.file, url)
    if args.db:
        source_label = url if url else args.file
        write_sqlite(args.db, result, source_label)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
    if args.print or (not args.out and not args.db):
        print(payload)


if __name__ == "__main__":
    main()
