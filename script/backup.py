#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import subprocess
import time
from datetime import datetime
from pathlib import Path
import db_store

# =========================================================
# 配置
# =========================================================
BASE_DIR = "/opt/backup"
BACKUP_ROOT = "/data/db-backup"
PYTHON = os.getenv("PYTHON", sys.executable)

DEFAULT_DB_INSTANCE_ID = os.getenv("DB_INSTANCE_ID", "").strip()
DEFAULT_MYSQL_VERSION = os.getenv("MYSQL_VERSION", "").strip()

JOBS = [
        {"name": "k8s-worker-1", "backup": "run.py", "backup_id": "k8s-worker-1-mysql57-3306","db_instance_id": 1},
        {"name": "k8s-worker-1", "backup": "run1.py", "backup_id": "k8s-worker-1-mysql80-3308","db_instance_id": 2},
    ]
# =========================================================
# 通用工具
# =========================================================
def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_int(value):
    try:
        return int(value)
    except Exception:
        return None


def db_fetch_rows(sql, params=None):
    try:
        conn = db_store.get_connection()
    except Exception as exc:
        if getattr(db_store, "DB_STRICT", True):
            raise
        print(f"[db error] {exc}")
        return []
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


def load_db_instance(db_instance_id):
    if not db_instance_id:
        return None
    rows = db_fetch_rows(
        "SELECT id, biz_line_id, name, env, mysql_version, backup_id, backup_root "
        "FROM db_instance WHERE id=%s",
        (db_instance_id,),
    )
    return rows[0] if rows else None


def load_biz_line(biz_line_id):
    if not biz_line_id:
        return None
    rows = db_fetch_rows(
        "SELECT id, name, code FROM biz_line WHERE id=%s",
        (biz_line_id,),
    )
    return rows[0] if rows else None


def sanitize_path_segment(value):
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.replace("\\", "/").strip("/")
    return text.replace("/", "_")


def pick_biz_line_dir(biz_line):
    if not isinstance(biz_line, dict):
        return ""
    code = sanitize_path_segment(biz_line.get("code"))
    if code:
        return code
    name = sanitize_path_segment(biz_line.get("name"))
    if name:
        return name
    return sanitize_path_segment(biz_line.get("id"))


def build_backup_root(backup_id, biz_line_dir=""):
    if biz_line_dir:
        return os.path.join(BACKUP_ROOT, biz_line_dir, backup_id)
    return os.path.join(BACKUP_ROOT, backup_id)


def detect_mysql_version(text):
    if not text:
        return ""
    low = str(text).lower()
    if "mysql80" in low or "8.0" in low:
        return "8.0"
    if "mysql57" in low or "5.7" in low:
        return "5.7"
    return ""


def backup_run_id_from_file(path):
    if not path:
        return ""
    name = Path(path).name
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tar"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return Path(name).stem


def write_event(event: dict, db_instance_id=None, mysql_version=""):
    if db_instance_id is not None:
        event["db_instance_id"] = db_instance_id
    if mysql_version:
        event["mysql_version"] = mysql_version
    db_store.insert_event(event, db_instance_id=db_instance_id)


def run_cmd(cmd):
    return subprocess.run(cmd, shell=True)



# =========================================================
# ✅ 新：从磁盘推断最新备份（核心修复）
# =========================================================
def find_backup_archives(search_root):
    root = Path(search_root)
    if not root.exists():
        return []
    patterns = ("*.tar", "*.tar.gz", "*.tgz", "*.tar.bz2", "*.tar.xz")
    tars = []
    for pattern in patterns:
        tars.extend(root.rglob(pattern))
    return tars


def find_latest_backup(search_root):
    """
    Find latest backup archive under a specific root.
    Returns (file_path, backup_id).
    """
    tars = find_backup_archives(search_root)
    if not tars:
        return None, None

    tars.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    latest = tars[0]

    backup_id = latest.parent.name
    return str(latest), backup_id


def format_size(n: int) -> str:
    if n >= 1024 ** 3:
        return f"{n / 1024**3:.2f} GB"
    return f"{n / 1024**2:.2f} MB"


def format_mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return now()


def sync_backup_files(search_root, backup_id, db_instance_id=None, mysql_version_hint=""):
    if not backup_id:
        return
    disk_files = []
    for path in find_backup_archives(search_root):
        if path.parent.name != backup_id:
            continue
        disk_files.append(path)
    if not disk_files:
        return

    disk_set = {str(p) for p in disk_files}
    for path in disk_files:
        size = path.stat().st_size
        created_at = format_mtime(path)
        detected_version = detect_mysql_version(backup_id) or detect_mysql_version(str(path))
        mysql_version = mysql_version_hint or detected_version or DEFAULT_MYSQL_VERSION
        db_store.upsert_backup_file(
            backup_id,
            str(path),
            size,
            created_at,
            db_instance_id=db_instance_id,
            mysql_version=mysql_version,
        )

    existing = db_store.list_backup_files(backup_id, db_instance_id=db_instance_id)
    for file_path in existing:
        if file_path not in disk_set:
            db_store.mark_backup_file_deleted(backup_id, file_path, reason="retention")


# =========================================================
# 主流程
# =========================================================
def main():
    print(f"========== {now()} batch start ==========")

    for item in JOBS:
        script = os.path.join(BASE_DIR, item["backup"])
        name = item["name"]
        db_instance_id = normalize_int(item.get("db_instance_id") or DEFAULT_DB_INSTANCE_ID)
        job_mysql_version = item.get("mysql_version") or ""
        job_backup_id = item.get("backup_id") or ""

        instance = load_db_instance(db_instance_id) if db_instance_id else None
        if instance:
            job_backup_id = instance.get("backup_id") or job_backup_id
            job_mysql_version = instance.get("mysql_version") or job_mysql_version

        backup_id_hint = job_backup_id or name or ""
        mysql_version = job_mysql_version or DEFAULT_MYSQL_VERSION
        failure_backup_id = job_backup_id or backup_id_hint
        search_root = build_backup_root(backup_id_hint)

        print(f"\n>>> 执行备份脚本: {script}")

        start_ts = time.time()
        ret = run_cmd(f"{PYTHON} {script}")
        cost = int(time.time() - start_ts)
        finish = now()

        # -------- 失败 ----------
        if ret.returncode != 0:
            event = {
                "time": finish,
                "type": "backup",
                "backup_id": failure_backup_id,
                "backup_id_hint": backup_id_hint,
                "backup_root": search_root,
                "status": "failed",
                "message": "backup script exited non-zero",
                "script": script,
                "job": name,
                "returncode": ret.returncode,
            }
            write_event(event, db_instance_id=db_instance_id, mysql_version=mysql_version)

            continue

        # -------- 成功后：自动定位最新 tar --------
        tar_path, backup_id = find_latest_backup(search_root)

        if not tar_path:
            event = {
                "time": finish,
                "type": "backup",
                "backup_id": failure_backup_id,
                "backup_id_hint": backup_id_hint,
                "backup_root": search_root,
                "status": "failed",
                "message": "backup finished but tar not found",
                "script": script,
                "job": name,
            }
            write_event(event, db_instance_id=db_instance_id, mysql_version=mysql_version)
            continue

        size = Path(tar_path).stat().st_size
        detected_version = detect_mysql_version(backup_id) or detect_mysql_version(tar_path)
        mysql_version = job_mysql_version or detected_version or DEFAULT_MYSQL_VERSION
        backup_run_id = backup_run_id_from_file(tar_path)

        event = {
            "time": finish,
            "type": "backup",
            "backup_id": backup_id,
            "backup_run_id": backup_run_id,
            "backup_root": search_root,
            "status": "success",
            "file": tar_path,
            "size": size,
        }

        write_event(event, db_instance_id=db_instance_id, mysql_version=mysql_version)
        db_store.upsert_backup_file(
            backup_id,
            tar_path,
            size,
            finish,
            db_instance_id=db_instance_id,
            mysql_version=mysql_version,
        )
        sync_backup_files(
            search_root,
            backup_id,
            db_instance_id=db_instance_id,
            mysql_version_hint=mysql_version,
        )

    print(f"========== {now()} batch end ==========")


if __name__ == "__main__":
    main()
