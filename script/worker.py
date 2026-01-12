#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import json
import os
import sys
import subprocess
import time
import shlex
import shutil
from datetime import datetime
from pathlib import Path

import db_store


CURSOR_FILE = os.getenv("CURSOR_FILE", "/opt/backup/status/backup_events.cursor")
PYTHON = os.getenv("PYTHON", "python3")
VERIFY_SCRIPT = os.getenv("VERIFY_SCRIPT", "/opt/backup/backuphub/script/verify.py")
RESTORE_SCRIPT = os.getenv("RESTORE_SCRIPT", "/opt/backup/backuphub/script/restore.py")
EXECUTOR = os.getenv("EXECUTOR", "backend")
WORKER_QUERY_LIMIT = int(os.getenv("WORKER_QUERY_LIMIT", "200"))
CANCEL_POLL_INTERVAL = int(os.getenv("CANCEL_POLL_INTERVAL", "2"))
VERIFY_TIMEOUT_SECONDS = int(os.getenv("VERIFY_TIMEOUT_SECONDS", "1800"))
RESTORE_TIMEOUT_SECONDS = int(os.getenv("RESTORE_TIMEOUT_SECONDS", "7200"))


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def read_cursor():
    try:
        return int(Path(CURSOR_FILE).read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def write_cursor(offset):
    Path(CURSOR_FILE).parent.mkdir(parents=True, exist_ok=True)
    Path(CURSOR_FILE).write_text(str(offset), encoding="utf-8")


def parse_payload(value):
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value)
    except Exception:
        return {}


def db_fetch_rows(sql, params=None):
    conn = db_store.get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            rows = cur.fetchall()
            if not cur.description:
                return []
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in rows]
    finally:
        conn.close()


def try_run(cmd):
    subprocess.run(cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def parse_time(value):
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(text, fmt)
        except Exception:
            continue
    return None


def is_final_status(status):
    return str(status or "").lower() in {"success", "failed", "canceled", "timeout"}


def tail_text(value, max_len=4000):
    if not value:
        return ""
    text = str(value)
    if len(text) <= max_len:
        return text
    return text[-max_len:]


def write_event(event):
    if not isinstance(event, dict):
        return
    if not event.get("executor"):
        event["executor"] = EXECUTOR
    db_store.insert_event(event, db_instance_id=event.get("db_instance_id"))


def load_latest_backup_file(backup_id, db_instance_id=None):
    if not backup_id:
        return ""
    sql = (
        "SELECT file_path FROM backup_file "
        "WHERE is_deleted=0 AND backup_id=%s"
    )
    params = [backup_id]
    if db_instance_id is not None and str(db_instance_id) != "":
        sql += " AND db_instance_id=%s"
        params.append(db_instance_id)
    sql += " ORDER BY created_at DESC, id DESC LIMIT 1"
    rows = db_fetch_rows(sql, params)
    if not rows:
        return ""
    return rows[0].get("file_path") or ""


def load_latest_task_event(task_id):
    if not task_id:
        return {}
    rows = db_fetch_rows(
        "SELECT id, event_time, type, status, backup_id, task_id, executor, payload, db_instance_id "
        "FROM backup_event WHERE task_id=%s ORDER BY id DESC LIMIT 1",
        (task_id,),
    )
    if not rows:
        return {}
    row = dict(rows[0])
    row["payload"] = parse_payload(row.get("payload"))
    return row


def load_latest_running_event(task_id):
    if not task_id:
        return {}
    rows = db_fetch_rows(
        "SELECT id, event_time, type, status, backup_id, task_id, executor, payload, db_instance_id "
        "FROM backup_event WHERE task_id=%s AND status='running' ORDER BY id DESC LIMIT 1",
        (task_id,),
    )
    if not rows:
        return {}
    row = dict(rows[0])
    row["payload"] = parse_payload(row.get("payload"))
    return row


def extract_runtime(payload):
    if not isinstance(payload, dict):
        return "", ""
    target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
    container = payload.get("container") or target.get("container") or payload.get("container_name") or ""
    workdir = payload.get("workdir") or ""
    return str(container or ""), str(workdir or "")


def is_queued_task(event):
    if not isinstance(event, dict):
        return False
    status = str(event.get("status") or "").lower()
    task_type = str(event.get("type") or "").lower()
    return status == "queued" and task_type in {"verify", "restore"}


def build_restore_args(event):
    args = []
    target = event.get("target") if isinstance(event.get("target"), dict) else {}
    bind_host = event.get("bind_host") or target.get("host")
    port = event.get("port") or target.get("port")
    container_name = event.get("container_name") or target.get("container")
    if bind_host:
        args.extend(["--bind-host", str(bind_host)])
    if port:
        args.extend(["--port", str(port)])
    if container_name:
        args.extend(["--container-name", str(container_name)])
    if event.get("keep_container"):
        args.append("--keep-container")
    if event.get("keep_workdir"):
        args.append("--keep-workdir")
    return args


def build_db_instance_arg(event):
    db_instance_id = event.get("db_instance_id")
    if db_instance_id is None or db_instance_id == "":
        return []
    return ["--db-instance-id", str(db_instance_id)]


def timeout_seconds_for_type(task_type):
    task_type = str(task_type or "").lower()
    if task_type == "restore":
        return max(RESTORE_TIMEOUT_SECONDS, 0)
    return max(VERIFY_TIMEOUT_SECONDS, 0)


def is_cancel_requested(task_id):
    status = load_latest_task_status(task_id).lower()
    return status in {"cancel_requested", "canceled", "timeout"}


def task_heartbeat_time(payload, event_time):
    if isinstance(payload, dict):
        heartbeat = payload.get("heartbeat_time") or payload.get("time")
        parsed = parse_time(heartbeat)
        if parsed:
            return parsed
    return parse_time(event_time)


def cleanup_task_runtime(task_id):
    running = load_latest_running_event(task_id)
    payload = running.get("payload") or {}
    if not payload:
        payload = load_latest_task_event(task_id).get("payload") or {}
    container, workdir = extract_runtime(payload)
    if container:
        try_run(f"docker rm -f {shlex.quote(container)}")
    if workdir:
        workdir_path = str(workdir)
        if workdir_path.startswith("/data/db-backup/") and os.path.isdir(workdir_path):
            shutil.rmtree(workdir_path, ignore_errors=True)


def write_cancel_event(event, status, message, reason=""):
    write_event({
        "time": now(),
        "type": event.get("type"),
        "backup_id": event.get("backup_id"),
        "task_id": event.get("task_id"),
        "executor": EXECUTOR,
        "status": status,
        "message": message,
        "cancel_reason": reason,
        "force": True,
        "db_instance_id": event.get("db_instance_id"),
    })


def run_task(event):
    task_type = str(event.get("type") or "").lower()
    task_id = event.get("task_id") or ""
    backup_id = event.get("backup_id") or ""
    backup_file = event.get("backup_file") or event.get("file") or ""

    if not task_id or not backup_id:
        write_event({
            "time": now(),
            "type": task_type,
            "backup_id": backup_id,
            "task_id": task_id,
            "executor": EXECUTOR,
            "status": "failed",
            "message": "missing task_id or backup_id",
            "db_instance_id": event.get("db_instance_id"),
        })
        return

    if not backup_file:
        backup_file = load_latest_backup_file(backup_id, event.get("db_instance_id"))
    if not backup_file:
        backup_file = load_latest_backup_file(backup_id, None)
    backup_file = str(backup_file or "").strip()
    if not backup_file or not Path(backup_file).is_file():
        write_event({
            "time": now(),
            "type": task_type,
            "backup_id": backup_id,
            "task_id": task_id,
            "executor": EXECUTOR,
            "status": "failed",
            "message": "backup file not found",
            "db_instance_id": event.get("db_instance_id"),
            "backup_file": backup_file,
        })
        return

    if task_type == "verify":
        if not Path(VERIFY_SCRIPT).exists():
            write_event({
                "time": now(),
                "type": task_type,
                "backup_id": backup_id,
                "task_id": task_id,
                "executor": EXECUTOR,
                "status": "failed",
                "message": "verify script not found",
                "db_instance_id": event.get("db_instance_id"),
            })
            return
        cmd = [
            PYTHON,
            VERIFY_SCRIPT,
            "--backup-id",
            backup_id,
            "--backup-file",
            backup_file,
            "--task-id",
            task_id,
            "--executor",
            EXECUTOR,
        ]
    else:
        if not Path(RESTORE_SCRIPT).exists():
            write_event({
                "time": now(),
                "type": task_type,
                "backup_id": backup_id,
                "task_id": task_id,
                "executor": EXECUTOR,
                "status": "failed",
                "message": "restore script not found",
                "db_instance_id": event.get("db_instance_id"),
            })
            return
        cmd = [
            PYTHON,
            RESTORE_SCRIPT,
            "--backup-id",
            backup_id,
            "--backup-file",
            backup_file,
            "--task-id",
            task_id,
            "--executor",
            EXECUTOR,
        ]
        cmd.extend(build_restore_args(event))

    cmd.extend(build_db_instance_arg(event))

    latest_status = load_latest_task_status(task_id).lower()
    if latest_status in {"cancel_requested", "canceled", "timeout"}:
        if latest_status == "cancel_requested":
            cleanup_task_runtime(task_id)
            write_cancel_event(event, "canceled", "task canceled before start", "cancel_requested")
        return

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stdout = ""
    stderr = ""
    while True:
        try:
            out, err = proc.communicate(timeout=CANCEL_POLL_INTERVAL)
            stdout += out or ""
            stderr += err or ""
            break
        except subprocess.TimeoutExpired:
            if is_cancel_requested(task_id):
                proc.terminate()
                try:
                    out, err = proc.communicate(timeout=5)
                except Exception:
                    proc.kill()
                    out, err = proc.communicate()
                stdout += out or ""
                stderr += err or ""
                cleanup_task_runtime(task_id)
                write_cancel_event(event, "canceled", "task canceled by request", "cancel_requested")
                return

            timeout_seconds = timeout_seconds_for_type(task_type)
            if timeout_seconds > 0:
                latest_event = load_latest_task_event(task_id)
                heartbeat = task_heartbeat_time(latest_event.get("payload"), latest_event.get("event_time"))
                if heartbeat:
                    elapsed = (datetime.now() - heartbeat).total_seconds()
                    if elapsed > timeout_seconds:
                        proc.terminate()
                        try:
                            out, err = proc.communicate(timeout=5)
                        except Exception:
                            proc.kill()
                            out, err = proc.communicate()
                        stdout += out or ""
                        stderr += err or ""
                        cleanup_task_runtime(task_id)
                        write_cancel_event(
                            event,
                            "timeout",
                            f"task timeout after {int(elapsed)} seconds",
                            "timeout",
                        )
                        return

            continue

    if proc.returncode == 0:
        return

    err = tail_text(stderr or stdout, 4000)
    latest_status = load_latest_task_status(task_id).lower()
    if latest_status in {"failed", "success", "canceled", "timeout"}:
        print(
            f"[worker] task already finalized, skip worker failure: task_id={task_id} status={latest_status}",
            flush=True,
        )
        return
    write_event({
        "time": now(),
        "type": task_type,
        "backup_id": backup_id,
        "task_id": task_id,
        "executor": EXECUTOR,
        "status": "failed",
        "message": f"task failed: exit={proc.returncode}",
        "db_instance_id": event.get("db_instance_id"),
        "backup_file": backup_file,
        "error_tail": err,
    })


def load_queued_events(after_id, limit):
    sql = (
        "SELECT id, event_time, type, status, backup_id, task_id, executor, payload, db_instance_id "
        "FROM backup_event "
        "WHERE id > %s AND status = 'queued' AND type IN ('verify', 'restore') AND executor=%s "
        "ORDER BY id ASC"
    )
    params = [int(after_id or 0), EXECUTOR]
    if limit and int(limit) > 0:
        sql += " LIMIT %s"
        params.append(int(limit))
    return db_fetch_rows(sql, params)


def load_latest_task_status(task_id):
    if not task_id:
        return ""
    rows = db_fetch_rows(
        "SELECT status FROM backup_event WHERE task_id=%s ORDER BY id DESC LIMIT 1",
        (task_id,),
    )
    if not rows:
        return ""
    return str(rows[0].get("status") or "")


def load_running_task_types(db_instance_id):
    if db_instance_id is None or db_instance_id == "":
        return set()
    rows = db_fetch_rows(
        "SELECT e.type "
        "FROM backup_event e "
        "JOIN ("
        "  SELECT task_id, MAX(id) AS max_id "
        "  FROM backup_event "
        "  WHERE task_id<>'' "
        "  GROUP BY task_id"
        ") latest ON e.id = latest.max_id "
        "WHERE e.db_instance_id=%s AND e.status IN ('running', 'cancel_requested') AND e.type IN ('verify', 'restore')",
        (db_instance_id,),
    )
    return {str(row.get("type") or "").lower() for row in rows if row.get("type")}


def load_cancel_requested_tasks(limit):
    sql = (
        "SELECT e.id, e.event_time, e.type, e.status, e.backup_id, e.task_id, e.executor, e.payload, e.db_instance_id "
        "FROM backup_event e "
        "JOIN ("
        "  SELECT task_id, MAX(id) AS max_id "
        "  FROM backup_event "
        "  WHERE task_id<>'' "
        "  GROUP BY task_id"
        ") latest ON e.id = latest.max_id "
        "WHERE e.status='cancel_requested' AND e.executor=%s"
    )
    params = [EXECUTOR]
    if limit and int(limit) > 0:
        sql += " LIMIT %s"
        params.append(int(limit))
    return db_fetch_rows(sql, params)


def load_running_tasks(limit):
    sql = (
        "SELECT e.id, e.event_time, e.type, e.status, e.backup_id, e.task_id, e.executor, e.payload, e.db_instance_id "
        "FROM backup_event e "
        "JOIN ("
        "  SELECT task_id, MAX(id) AS max_id "
        "  FROM backup_event "
        "  WHERE task_id<>'' "
        "  GROUP BY task_id"
        ") latest ON e.id = latest.max_id "
        "WHERE e.status='running' AND e.executor=%s"
    )
    params = [EXECUTOR]
    if limit and int(limit) > 0:
        sql += " LIMIT %s"
        params.append(int(limit))
    return db_fetch_rows(sql, params)


def handle_cancel_requests():
    rows = load_cancel_requested_tasks(WORKER_QUERY_LIMIT)
    for row in rows:
        event = build_event_from_row(row)
        task_id = event.get("task_id") or ""
        if not task_id:
            continue
        cleanup_task_runtime(task_id)
        write_cancel_event(event, "canceled", "task canceled by request", "cancel_requested")


def handle_timeouts():
    rows = load_running_tasks(WORKER_QUERY_LIMIT)
    now_ts = datetime.now()
    for row in rows:
        event = build_event_from_row(row)
        task_id = event.get("task_id") or ""
        if not task_id:
            continue
        timeout_seconds = timeout_seconds_for_type(event.get("type"))
        if timeout_seconds <= 0:
            continue
        payload = parse_payload(row.get("payload"))
        heartbeat = task_heartbeat_time(payload, row.get("event_time"))
        if not heartbeat:
            continue
        elapsed = (now_ts - heartbeat).total_seconds()
        if elapsed <= timeout_seconds:
            continue
        cleanup_task_runtime(task_id)
        write_cancel_event(
            event,
            "timeout",
            f"task timeout after {int(elapsed)} seconds",
            "timeout",
        )


def is_blocked_by_running(event):
    task_type = str(event.get("type") or "").lower()
    db_instance_id = event.get("db_instance_id")
    if db_instance_id is None or db_instance_id == "":
        return False
    running = load_running_task_types(db_instance_id)
    if not running:
        return False
    if task_type == "restore":
        return True
    if task_type == "verify" and "restore" in running:
        return True
    return False


def build_event_from_row(row):
    payload = parse_payload(row.get("payload"))
    event = dict(payload) if isinstance(payload, dict) else {}
    event.update({
        "type": row.get("type"),
        "status": row.get("status"),
        "backup_id": row.get("backup_id"),
        "task_id": row.get("task_id"),
        "executor": row.get("executor") or EXECUTOR,
    })
    if row.get("db_instance_id") is not None:
        event["db_instance_id"] = row.get("db_instance_id")
    return event


def process_events():
    last_id = read_cursor()
    handle_cancel_requests()
    handle_timeouts()
    rows = load_queued_events(last_id, WORKER_QUERY_LIMIT)
    if not rows:
        return 0

    processed = 0
    for row in rows:
        event_id = int(row.get("id") or last_id)
        event = build_event_from_row(row)
        latest_status = load_latest_task_status(event.get("task_id"))
        if latest_status.lower() != "queued":
            write_cursor(event_id)
            continue
        if is_queued_task(event):
            if is_blocked_by_running(event):
                print(f"[worker] blocked by running task: db_instance_id={event.get('db_instance_id')}", flush=True)
                return processed
            run_task(event)
            processed += 1
        write_cursor(event_id)
    return processed


def main():
    parser = argparse.ArgumentParser("backup tasks worker")
    parser.add_argument("--once", action="store_true", help="run once and exit")
    parser.add_argument("--sleep", type=int, default=int(os.getenv("WORKER_SLEEP", "3")))
    args = parser.parse_args()

    while True:
        process_events()
        if args.once:
            break
        time.sleep(args.sleep)


if __name__ == "__main__":
    main()
