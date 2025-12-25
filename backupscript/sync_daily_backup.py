#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
from datetime import datetime
from pathlib import Path

import requests

# =========================================================
# Scheme B: sync JSONL backup status to backend daily_backup
# - Does NOT change backup/verify scripts.
# - Reads STATE_FILE (JSONL) and pushes new lines to /api/save.
# - Uses CURSOR_FILE to avoid re-sending old lines.
# =========================================================

STATE_FILE = os.getenv("STATE_FILE", "/opt/db-backup/script/status/backup_status.jsonl")
CURSOR_FILE = os.getenv("CURSOR_FILE", "/opt/db-backup/script/status/backup_status.cursor")
BACKEND_API = os.getenv("BACKEND_API", "http://127.0.0.1:8002")
BACKEND_TIMEOUT = int(os.getenv("BACKEND_TIMEOUT", "8"))
BACKUP_ENV = os.getenv("BACKUP_ENV", "")
DAILY_BACKUP_MAX_KEEP = int(os.getenv("DAILY_BACKUP_MAX_KEEP", "500"))


def read_cursor() -> int:
    try:
        return int(Path(CURSOR_FILE).read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def write_cursor(offset: int) -> None:
    Path(CURSOR_FILE).parent.mkdir(parents=True, exist_ok=True)
    Path(CURSOR_FILE).write_text(str(offset), encoding="utf-8")


def format_size(num_bytes) -> str:
    try:
        num = int(num_bytes)
    except Exception:
        num = 0
    gb = num / (1024 ** 3)
    if gb >= 1:
        return f"{gb:.2f} GB"
    mb = num / (1024 ** 2)
    return f"{mb:.2f} MB"


def to_slot(ts_str: str) -> str:
    if not ts_str:
        return ""
    try:
        return datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").strftime("%H:%M")
    except Exception:
        pass
    return ts_str[11:16] if len(ts_str) >= 16 else ""


def build_backup_item(record: dict) -> dict:
    biz = record.get("biz") or record.get("name") or "unknown"
    success = bool(record.get("success"))
    ts = record.get("last_backup_time") or record.get("time") or ""
    size = record.get("tar_size", 0)

    lines = [
        f"biz: {biz}",
        f"result: {'success' if success else 'failed'}",
        f"file_size: {format_size(size)}",
    ]
    if ts:
        lines.append(f"time: {ts}")

    item = {
        "type": "backup",
        "env": BACKUP_ENV,
        "time": to_slot(ts),
        "title": f"backup {'success' if success else 'failed'}: {biz}",
        "lines": lines,
        "biz": biz,
        "success": success,
        "tar_size": size,
    }
    if not success:
        # Let the frontend show a red tone when failures exist.
        item["failed"] = 1
    return item


def build_verify_item(record: dict) -> dict:
    biz = record.get("biz") or record.get("name") or "verify"
    success = bool(record.get("success"))
    ts = record.get("time") or ""
    total = record.get("total")
    ok = record.get("success_count") or record.get("ok") or record.get("success")
    failed = record.get("failed")

    lines = [
        f"biz: {biz}",
    ]
    if total is not None:
        lines.append(f"total: {total}")
    if ok is not None or failed is not None:
        lines.append(f"success: {ok if ok is not None else 0} | failed: {failed if failed is not None else 0}")
    if ts:
        lines.append(f"time: {ts}")

    item = {
        "type": "verify",
        "env": BACKUP_ENV,
        "time": to_slot(ts),
        "title": f"verify {'success' if success else 'failed'}: {biz}",
        "lines": lines,
        "biz": biz,
    }
    if failed is not None:
        try:
            item["failed"] = int(failed)
        except Exception:
            pass
    return item


def record_to_item(record: dict) -> dict:
    record_type = str(record.get("type") or "backup").lower()
    if record_type in {"verify", "check"}:
        return build_verify_item(record)
    return build_backup_item(record)


def read_new_items():
    path = Path(STATE_FILE)
    if not path.exists():
        return [], read_cursor()

    file_size = path.stat().st_size
    offset = read_cursor()
    if offset > file_size:
        # JSONL rotated/truncated, reset to start.
        offset = 0

    items = []
    with path.open("rb") as f:
        f.seek(offset)
        for raw in f:
            line = raw.decode("utf-8", errors="ignore").strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except Exception:
                continue
            if not isinstance(record, dict):
                continue
            item = record_to_item(record)
            if item:
                items.append(item)
        new_offset = f.tell()

    return items, new_offset


def fetch_backend_data() -> dict:
    url = f"{BACKEND_API.rstrip('/')}/api/data"
    resp = requests.get(url, timeout=BACKEND_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, dict) else {}


def save_backend_data(data: dict) -> None:
    url = f"{BACKEND_API.rstrip('/')}/api/save"
    resp = requests.post(url, json=data, timeout=BACKEND_TIMEOUT)
    resp.raise_for_status()


def append_items_to_data(data: dict, items: list) -> dict:
    if not isinstance(data, dict):
        data = {}
    dashboard = data.get("dashboard")
    if not isinstance(dashboard, dict):
        dashboard = {}
        data["dashboard"] = dashboard
    daily = dashboard.get("daily_backup")
    if not isinstance(daily, list):
        daily = []
    daily.extend(items)
    if DAILY_BACKUP_MAX_KEEP > 0 and len(daily) > DAILY_BACKUP_MAX_KEEP:
        daily = daily[-DAILY_BACKUP_MAX_KEEP:]
    dashboard["daily_backup"] = daily
    return data


def main():
    items, new_offset = read_new_items()
    if not items:
        # No new records, just advance cursor to current end.
        write_cursor(new_offset)
        print("no new records")
        return

    data = fetch_backend_data()
    data = append_items_to_data(data, items)
    save_backend_data(data)
    write_cursor(new_offset)
    print(f"synced {len(items)} items")


if __name__ == "__main__":
    main()
