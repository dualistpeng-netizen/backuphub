#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
from datetime import datetime
from pathlib import Path

def _resolve_env_path(value):
    path = Path(value)
    if path.is_absolute():
        return path
    base = Path(__file__).resolve().parent.parent
    return (base / path).resolve()


def _load_env_file(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.lower().startswith("export "):
                    line = line[7:].strip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if not key:
                    continue
                if (value.startswith("'") and value.endswith("'")) or (
                    value.startswith('"') and value.endswith('"')
                ):
                    value = value[1:-1]
                os.environ.setdefault(key, value)
        return True
    except FileNotFoundError:
        return False
    except Exception:
        return False


def _load_db_env():
    env_path = os.getenv("DB_ENV_FILE", "").strip()
    if env_path:
        _load_env_file(_resolve_env_path(env_path))
        return
    script_dir = Path(__file__).resolve().parent
    base = script_dir.parent
    if _load_env_file(base / "app.env"):
        return
    _load_env_file(script_dir / "app.env")


_load_db_env()

DB_HOST = os.getenv("DB_HOST", "").strip()
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "").strip()
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = os.getenv("DB_NAME", "").strip()
DB_CHARSET = os.getenv("DB_CHARSET", "utf8mb4")
DB_CONNECT_TIMEOUT = int(os.getenv("DB_CONNECT_TIMEOUT", "5"))
DB_STRICT = os.getenv("DB_STRICT", "1").strip().lower() not in {"0", "false", "no"}


def _require_db_config():
    missing = []
    if not DB_HOST:
        missing.append("DB_HOST")
    if not DB_USER:
        missing.append("DB_USER")
    if not DB_NAME:
        missing.append("DB_NAME")
    if missing:
        raise RuntimeError(f"missing db config: {', '.join(missing)}")


def _get_connection():
    _require_db_config()
    try:
        import pymysql
    except Exception as exc:
        raise RuntimeError("pymysql is required for mysql storage") from exc
    return pymysql.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        port=DB_PORT,
        charset=DB_CHARSET,
        connect_timeout=DB_CONNECT_TIMEOUT,
        autocommit=True,
    )


def get_connection():
    return _get_connection()


def _handle_error(exc):
    if DB_STRICT:
        raise
    print(f"[db error] {exc}")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _pick_event_time(event):
    if not isinstance(event, dict):
        return _now()
    return (
        event.get("time")
        or event.get("end_time")
        or event.get("start_time")
        or event.get("timestamp")
        or _now()
    )


def insert_event(event, db_instance_id=None):
    try:
        event_time = _pick_event_time(event)
        event_type = str(event.get("type") or "")
        status = str(event.get("status") or "")
        backup_id = event.get("backup_id") or ""
        task_id = event.get("task_id") or ""
        executor = event.get("executor") or ""
        payload = json.dumps(event, ensure_ascii=False)

        sql = """
        INSERT INTO backup_event
        (event_time, type, status, backup_id, task_id, db_instance_id, executor, payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """
        conn = _get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        event_time,
                        event_type,
                        status,
                        backup_id,
                        task_id,
                        db_instance_id,
                        executor,
                        payload,
                    ),
                )
        finally:
            conn.close()
    except Exception as exc:
        _handle_error(exc)


def list_backup_files(backup_id, db_instance_id=None):
    try:
        sql = """
        SELECT file_path
        FROM backup_file
        WHERE backup_id=%s AND is_deleted=0
        """
        params = [backup_id]
        if db_instance_id is not None:
            sql += " AND db_instance_id=%s"
            params.append(db_instance_id)
        conn = _get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
                return [row[0] for row in rows]
        finally:
            conn.close()
    except Exception as exc:
        _handle_error(exc)
    return []


def upsert_backup_file(
    backup_id,
    file_path,
    size_bytes,
    created_at,
    db_instance_id=None,
    mysql_version="",
):
    try:
        file_name = Path(file_path).name
        now_str = _now()
        sql = """
        INSERT INTO backup_file
        (backup_id, db_instance_id, file_path, file_name, size_bytes, mysql_version, created_at, last_seen_at, is_deleted, deleted_at, delete_reason)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, NULL, '')
        ON DUPLICATE KEY UPDATE
            size_bytes=VALUES(size_bytes),
            mysql_version=VALUES(mysql_version),
            last_seen_at=VALUES(last_seen_at),
            is_deleted=0,
            deleted_at=NULL,
            delete_reason=''
        """
        conn = _get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        backup_id,
                        db_instance_id,
                        file_path,
                        file_name,
                        int(size_bytes or 0),
                        mysql_version or "",
                        created_at or now_str,
                        now_str,
                    ),
                )
        finally:
            conn.close()
    except Exception as exc:
        _handle_error(exc)


def touch_backup_file_seen(backup_id, file_path, seen_time=None):
    try:
        seen = seen_time or _now()
        sql = """
        UPDATE backup_file
        SET last_seen_at=%s, is_deleted=0, deleted_at=NULL, delete_reason=''
        WHERE backup_id=%s AND file_path=%s
        """
        conn = _get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, (seen, backup_id, file_path))
        finally:
            conn.close()
    except Exception as exc:
        _handle_error(exc)


def mark_backup_file_deleted(backup_id, file_path, reason="missing"):
    try:
        deleted_at = _now()
        sql = """
        UPDATE backup_file
        SET is_deleted=1, deleted_at=%s, delete_reason=%s
        WHERE backup_id=%s AND file_path=%s
        """
        conn = _get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, (deleted_at, reason, backup_id, file_path))
        finally:
            conn.close()
    except Exception as exc:
        _handle_error(exc)
