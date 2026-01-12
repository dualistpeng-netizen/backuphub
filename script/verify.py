#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import time
import shlex
import shutil
import socket
import argparse
import subprocess
import tempfile
import threading
from pathlib import Path
from datetime import datetime
import db_store


# ===================== 配置 =====================
DEFAULT_DB_INSTANCE_ID = os.getenv("DB_INSTANCE_ID", "").strip()
DEFAULT_MYSQL_VERSION = os.getenv("MYSQL_VERSION", "").strip()
WORK_BASE = "/data/db-backup/tmp"
TASK_LOG_DIR = os.getenv("TASK_LOG_DIR", "/data/db-backup/logs")
TASK_LOG_TAIL = int(os.getenv("TASK_LOG_TAIL", "4000"))
TASK_REPORT_INTERVAL = int(os.getenv("TASK_REPORT_INTERVAL", "5"))

MYSQL_57 = "mysql:5.7.37"
MYSQL_80 = "mysql:8.0"
XTRA_57 = "percona/percona-xtrabackup:2.4.28"
XTRA_80 = "percona/percona-xtrabackup:8.0.35"

LOG_HANDLE = None
LOG_PATH = ""
LOG_LOCK = threading.Lock()


# ===================== 基础工具 =====================
def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    line = f"[verify] {msg}"
    print(line, flush=True)
    write_log(line + "\n")


def safe_name(value):
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.replace("\\", "_").replace("/", "_")
    cleaned = []
    for ch in text:
        if ch.isalnum() or ch in {"-", "_", "."}:
            cleaned.append(ch)
        else:
            cleaned.append("_")
    return "".join(cleaned)


def build_log_path(task_type, backup_id, task_id):
    safe_backup = safe_name(backup_id) or "backup"
    safe_task = safe_name(task_id) or "task"
    filename = f"{task_type}-{safe_backup}-{safe_task}.log"
    return str(Path(TASK_LOG_DIR) / filename)


def set_log_file(path):
    global LOG_HANDLE, LOG_PATH
    if not path:
        return
    LOG_PATH = path
    ensure_dir(Path(path).parent)
    LOG_HANDLE = open(path, "a", encoding="utf-8")


def close_log_file():
    global LOG_HANDLE
    if LOG_HANDLE is None:
        return
    try:
        LOG_HANDLE.close()
    finally:
        LOG_HANDLE = None


def write_log(text):
    if not text or LOG_HANDLE is None:
        return
    with LOG_LOCK:
        LOG_HANDLE.write(text)
        LOG_HANDLE.flush()


def read_log_tail(path, max_bytes):
    if not path:
        return ""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            offset = max(size - max_bytes, 0)
            handle.seek(offset)
            data = handle.read()
        return data.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def normalize_int(value):
    try:
        return int(value)
    except Exception:
        return None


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


def sanitize_mysql_cnf(source_path, workdir):
    if not source_path or not workdir:
        return ""
    source = Path(source_path)
    if not source.is_file():
        return ""
    target = Path(workdir) / "merged-my.sanitized.cnf"
    remove_keys = {
        "datadir",
        "innodb_data_home_dir",
        "innodb_log_group_home_dir",
        "innodb_directories",
        "innodb_undo_directory",
        "innodb_temp_data_file_path",
        "innodb_tmpdir",
        "tmpdir",
    }
    try:
        with source.open("r", encoding="utf-8", errors="ignore") as handle:
            lines = handle.readlines()
        cleaned = []
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith(";"):
                cleaned.append(line)
                continue
            key = stripped.split("=", 1)[0].strip().lower()
            if key in remove_keys:
                continue
            cleaned.append(line)
        target.write_text("".join(cleaned), encoding="utf-8")
        return str(target)
    except Exception:
        return ""


def resolve_backup_id(backup_id, backup_file):
    original = backup_id or ""
    derived = ""
    if backup_file:
        try:
            derived = Path(backup_file).parent.name
        except Exception:
            derived = ""
    if derived and derived != original:
        return derived, original
    if not original and derived:
        return derived, ""
    return original, ""


def write_event(ev: dict, db_instance_id=None, mysql_version=""):
    if db_instance_id is not None:
        ev["db_instance_id"] = db_instance_id
    if mysql_version:
        ev["mysql_version"] = mysql_version
    db_store.insert_event(ev, db_instance_id=db_instance_id)

def progress_for_stage(stage):
    mapping = {
        "check_backup_file": 5,
        "touch_backup_file": 8,
        "prepare_workdir": 10,
        "prepare_dirs": 12,
        "extract": 20,
        "find_backup_dir": 25,
        "decompress": 35,
        "prepare": 45,
        "copy-back": 60,
        "validate_datadir": 70,
        "ensure_runtime_dirs": 75,
        "fix_permissions": 80,
        "cleanup_container": 82,
        "start_mysql": 85,
        "wait_mysql": 90,
        "check_business_db": 95,
        "done": 100,
    }
    return mapping.get(stage, 0)


def start_reporter(
    task_type,
    backup_id,
    task_id,
    executor,
    db_instance_id,
    mysql_version,
    stage_ref,
    progress_ref,
    runtime_ref,
    log_path,
):
    if TASK_REPORT_INTERVAL <= 0:
        return None, None
    stop_event = threading.Event()

    def loop():
        while not stop_event.wait(TASK_REPORT_INTERVAL):
            payload = {
                "time": now(),
                "type": task_type,
                "backup_id": backup_id,
                "task_id": task_id,
                "executor": executor,
                "status": "running",
                "stage": stage_ref.get("value") or "",
                "progress": int(progress_ref.get("value") or 0),
                "heartbeat_time": now(),
                "log_tail": read_log_tail(log_path, TASK_LOG_TAIL),
                "log_file": log_path,
                "workdir": runtime_ref.get("workdir") or "",
                "container": runtime_ref.get("container") or "",
            }
            write_event(payload, db_instance_id=db_instance_id, mysql_version=mysql_version)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return stop_event, thread


def run(cmd, check=True):
    log(f"CMD => {cmd}")
    p = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    if p.stdout:
        print(p.stdout, end="")
        write_log(p.stdout)
    if p.stderr:
        print(p.stderr, end="")
        write_log(p.stderr)
    if check and p.returncode != 0:
        raise RuntimeError(p.stderr or p.stdout or cmd)
    return p


def try_run(cmd):
    subprocess.run(cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ensure_dir(path):
    Path(path).mkdir(parents=True, exist_ok=True)


def port_free(host, port):
    s = socket.socket()
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pick_free_port(host):
    s = socket.socket()
    try:
        s.bind((host, 0))
        return s.getsockname()[1]
    finally:
        s.close()


# ===================== Ready 探测（核心：TCP优先 + socket尝试兜底 + 日志兜底） =====================
def mysql_ready_tcp(host, port, retry=120):
    """
    通过 TCP 尝试连接 MySQL（优先方式）
    依赖宿主机有 mysql 客户端（你原脚本已依赖）
    """
    for _ in range(retry):
        ok = subprocess.call(
            f"mysql -h {shlex.quote(host)} -P {int(port)} -uroot -e 'select 1' >/dev/null 2>&1",
            shell=True,
        )
        if ok == 0:
            return True
        time.sleep(1)
    return False


def mysql_ready_socket_in_container(container_name: str, retry=60):
    """
    兜底：进入容器内尝试使用 socket 连接（不依赖宿主机 socket 路径可见性）
    """
    socket_candidates = [
        "/var/lib/mysql/mysql.sock",
        "/var/lib/mysql/mysql80.sock",
        "/var/run/mysqld/mysqld.sock",
    ]

    # 先保证容器还活着
    for _ in range(retry):
        ps = subprocess.call(
            f"docker inspect -f '{{{{.State.Running}}}}' {shlex.quote(container_name)} >/dev/null 2>&1",
            shell=True,
        )
        if ps == 0:
            break
        time.sleep(1)

    for _ in range(retry):
        for sock in socket_candidates:
            # 1) socket 文件是否存在（容器内）
            exists = subprocess.call(
                f"docker exec {shlex.quote(container_name)} sh -lc "
                f"{shlex.quote(f'test -S {sock}')}"
                f" >/dev/null 2>&1",
                shell=True,
            )
            if exists != 0:
                continue

            # 2) 真正用 socket 连接执行 SQL（更可靠）
            ok = subprocess.call(
                f"docker exec {shlex.quote(container_name)} sh -lc "
                f"{shlex.quote(f'mysql --protocol=SOCKET --socket={sock} -uroot -e \"select 1\"')}"
                f" >/dev/null 2>&1",
                shell=True,
            )
            if ok == 0:
                log(f"mysql ready by socket in container: {sock}")
                return True

        time.sleep(1)

    return False


def mysql_ready(container_name: str, bind_host: str, port: int, timeout=120):
    """
    ready 判定顺序：
    1) TCP（优先）
    2) socket（容器内尝试，兜底）
    3) 日志关键字兜底
    """
    # TCP 检测：bind_host=0.0.0.0 时用 127.0.0.1
    check_host = "127.0.0.1" if str(bind_host).strip() in {"", "0.0.0.0"} else str(bind_host).strip()

    # 1) TCP 优先
    if port and int(port) > 0:
        if mysql_ready_tcp(check_host, int(port), retry=min(timeout, 120)):
            log("mysql ready (tcp)")
            return True

    # 2) socket 兜底（不强制成功）
    if mysql_ready_socket_in_container(container_name, retry=min(timeout, 60)):
        return True

    # 3) 日志兜底（最后保底）
    try:
        logs = subprocess.check_output(
            f"docker logs --tail 120 {shlex.quote(container_name)}",
            shell=True,
            text=True,
        ).lower()
        if "ready for connections" in logs:
            log("mysql ready (log detected)")
            return True
    except Exception:
        pass

    return False


def list_business_databases(container_name: str):
    sql = (
        "SELECT schema_name FROM information_schema.schemata "
        "WHERE schema_name NOT IN ('mysql','information_schema','performance_schema','sys')"
    )
    cmd = f"docker exec {shlex.quote(container_name)} sh -lc {shlex.quote(f'mysql -uroot -N -e \"{sql}\"')}"
    try:
        output = subprocess.check_output(cmd, shell=True, text=True, errors="ignore")
    except Exception:
        return []
    return [line.strip() for line in output.splitlines() if line.strip()]


def detect_images(backup_file: str, backup_id="", mysql_version=""):
    version = mysql_version or detect_mysql_version(backup_id) or detect_mysql_version(backup_file)
    if version.startswith("8"):
        return XTRA_80, MYSQL_80, "8.0"
    if version.startswith("5.7"):
        return XTRA_57, MYSQL_57, "5.7"
    if "80" in backup_file or "8.0" in backup_file:
        return XTRA_80, MYSQL_80, "8.0"
    return XTRA_57, MYSQL_57, "5.7"


def find_single_subdir(path):
    subs = [d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))]
    if len(subs) != 1:
        raise RuntimeError(f"expect exactly 1 subdir, got: {subs}")
    return os.path.join(path, subs[0])


def assert_copyback_ok(datadir):
    missing = []
    if not os.path.isfile(os.path.join(datadir, "ibdata1")):
        missing.append("ibdata1")
    if not os.path.isdir(os.path.join(datadir, "mysql")):
        missing.append("mysql/")
    if missing:
        log("datadir content:")
        run(f"ls -lah {shlex.quote(datadir)}", check=False)
        raise RuntimeError(f"copy-back failed, missing: {missing}")


def ensure_mysql_runtime_dirs(datadir, mysql_version):
    if not datadir or not mysql_version:
        return
    if not str(mysql_version).startswith("8"):
        return
    for name in ("#innodb_redo", "#innodb_temp"):
        path = Path(datadir) / name
        path.mkdir(parents=True, exist_ok=True)


# ===================== 主逻辑 =====================
def restore(
    backup_id,
    backup_file,
    task_id,
    executor,
    bind_host,
    port,
    container_name,
    keep_container,
    keep_workdir,
    db_instance_id=None,
):
    start_time = now()
    start_ts = time.time()
    db_instance_id = normalize_int(db_instance_id or DEFAULT_DB_INSTANCE_ID)
    backup_id, backup_id_input = resolve_backup_id(backup_id, backup_file)
    detected_version = detect_mysql_version(backup_id) or detect_mysql_version(backup_file)
    mysql_version = detected_version or DEFAULT_MYSQL_VERSION
    backup_run_id = backup_run_id_from_file(backup_file)
    log_path = build_log_path("verify", backup_id, task_id)
    set_log_file(log_path)

    port_value = normalize_int(port) or 0
    if port_value <= 0:
        port = pick_free_port(bind_host)
        log(f"assigned random port: {bind_host}:{port}")
    elif not port_free(bind_host, port_value):
        new_port = pick_free_port(bind_host)
        log(f"port in use, switch to random port: {bind_host}:{new_port}")
        port = new_port
    else:
        port = port_value

    status = "failed"
    message = ""
    workdir = None
    stage = "init"
    stage_ref = {"value": stage}
    progress_ref = {"value": progress_for_stage(stage)}
    runtime_ref = {"workdir": "", "container": container_name}
    docker_log_tail = ""

    write_event(
        {
            "time": start_time,
            "type": "verify",
            "backup_id": backup_id,
            "backup_id_input": backup_id_input,
            "backup_run_id": backup_run_id,
            "file": backup_file,
            "task_id": task_id,
            "executor": executor,
            "status": "running",
            "target": {"host": bind_host, "port": port, "container": container_name},
            "stage": stage_ref.get("value") or "",
            "progress": int(progress_ref.get("value") or 0),
            "heartbeat_time": now(),
            "message": "",
            "log_file": log_path,
            "workdir": "",
            "container": container_name,
        },
        db_instance_id=db_instance_id,
        mysql_version=mysql_version,
    )

    def set_stage(value):
        nonlocal stage
        stage = value
        stage_ref["value"] = value
        progress_ref["value"] = max(progress_ref.get("value", 0), progress_for_stage(value))

    reporter_stop, reporter_thread = start_reporter(
        "verify",
        backup_id,
        task_id,
        executor,
        db_instance_id,
        mysql_version,
        stage_ref,
        progress_ref,
        runtime_ref,
        log_path,
    )

    try:
        log("restore start")
        log(f"backup_id={backup_id}")
        log(f"backup_file={backup_file}")

        set_stage("check_backup_file")
        if not os.path.isfile(backup_file):
            db_store.mark_backup_file_deleted(backup_id, backup_file, reason="missing")
            raise RuntimeError(f"backup file not found: {backup_file}")

        set_stage("touch_backup_file")
        db_store.touch_backup_file_seen(backup_id, backup_file, seen_time=now())
        set_stage("prepare_workdir")
        ensure_dir(WORK_BASE)

        workdir = tempfile.mkdtemp(prefix="restore_", dir=WORK_BASE)
        runtime_ref["workdir"] = workdir
        restore_root = os.path.join(workdir, "restore")
        datadir = os.path.join(workdir, "data")

        set_stage("prepare_dirs")
        ensure_dir(restore_root)
        ensure_dir(datadir)

        xb_image, mysql_image, version = detect_images(backup_file, backup_id, mysql_version)

        log(f"mysql version = {version}")
        log(f"workdir = {workdir}")
        log(f"restore_root = {restore_root}")
        log(f"datadir = {datadir}")

        # ---------- 解包 ----------
        set_stage("extract")
        log("extract tar")
        run(f"tar -xf {shlex.quote(backup_file)} -C {shlex.quote(restore_root)}")

        run(f"chown -R 0:0 {shlex.quote(restore_root)}")
        run(f"chmod -R 0755 {shlex.quote(restore_root)}")

        set_stage("find_backup_dir")
        real = find_single_subdir(restore_root)
        real_in_docker = real.replace(workdir, "/work")

        merged_cnf = os.path.join(real, "merged-my.cnf")
        if not os.path.isfile(merged_cnf):
            raise RuntimeError("merged-my.cnf not found")
        merged_cnf_fixed = sanitize_mysql_cnf(merged_cnf, workdir) or merged_cnf

        # ---------- decompress ----------
        set_stage("decompress")
        log("xtrabackup --decompress")
        run(
            f"docker run --rm --user 0:0 -v {workdir}:/work {xb_image} "
            f"sh -c 'xtrabackup --decompress --target-dir={real_in_docker} || true'"
        )

        # ---------- prepare ----------
        set_stage("prepare")
        log("xtrabackup --prepare")
        run(
            f"docker run --rm --user 0:0 -v {workdir}:/work {xb_image} "
            f"sh -c 'xtrabackup --prepare --target-dir={real_in_docker}'"
        )

        # ---------- copy-back ----------
        set_stage("copy-back")
        log("xtrabackup --copy-back")
        run(
            f"docker run --rm --user 0:0 -v {workdir}:/work {xb_image} "
            f"sh -c 'xtrabackup --copy-back --target-dir={real_in_docker} --datadir=/work/data'"
        )

        set_stage("validate_datadir")
        assert_copyback_ok(datadir)
        set_stage("ensure_runtime_dirs")
        ensure_mysql_runtime_dirs(datadir, mysql_version)

        # 权限修复（非常关键）
        set_stage("fix_permissions")
        run(f"chown -R mysql:mysql {shlex.quote(datadir)}", check=False)
        run(f"chown -R 999:999 {shlex.quote(datadir)}", check=False)
        run(f"chmod -R 0755 {shlex.quote(datadir)}", check=False)

        log("datadir ready:")
        run(f"ls -lah {shlex.quote(datadir)}", check=False)

        # ---------- 启动 MySQL ----------
        set_stage("cleanup_container")
        try_run(f"docker rm -f {container_name}")

        set_stage("start_mysql")
        log("starting mysql container")
        run(
            f"docker run -d --name {container_name} "
            f"-p {bind_host}:{port}:3306 "
            f"-v {datadir}:/var/lib/mysql "
            f"-v {merged_cnf_fixed}:/etc/my.cnf:ro "
            f"{mysql_image} "
            f"--defaults-file=/etc/my.cnf "
            f"--datadir=/var/lib/mysql "
            f"--port=3306 "
            f"--bind-address=0.0.0.0 "
            f"--skip-networking=0 "
            f"--skip-grant-tables"
        )

        set_stage("wait_mysql")
        log("waiting mysql ready ...")
        if not mysql_ready(container_name, bind_host, port, timeout=120):
            run(f"docker logs --tail 200 {container_name}", check=False)
            raise RuntimeError("mysql not ready")

        set_stage("check_business_db")
        biz_dbs = list_business_databases(container_name)
        if not biz_dbs:
            raise RuntimeError("no business database found")

        set_stage("done")
        status = "success"
        message = ""
        log(f"RESTORE SUCCESS: {bind_host}:{port}")

    except Exception as e:
        status = "failed"
        raw_message = str(e)
        if stage:
            message = f"{stage}: {raw_message}" if raw_message else stage
        else:
            message = raw_message
        log(f"ERROR: {message}")
        if container_name:
            try:
                docker_log_tail = subprocess.check_output(
                    f"docker logs --tail 200 {shlex.quote(container_name)}",
                    shell=True,
                    text=True,
                    errors="ignore",
                )
            except Exception:
                docker_log_tail = ""

    finally:
        if reporter_stop:
            reporter_stop.set()
            if reporter_thread:
                reporter_thread.join(timeout=2)

        if not keep_container:
            try_run(f"docker rm -f {container_name}")

        if workdir and not keep_workdir:
            shutil.rmtree(workdir, ignore_errors=True)

        log_tail = read_log_tail(log_path, TASK_LOG_TAIL)
        if docker_log_tail:
            docker_log_tail = docker_log_tail[-TASK_LOG_TAIL:]

        write_event(
            {
                "time": now(),
                "type": "verify",
                "backup_id": backup_id,
                "backup_id_input": backup_id_input,
                "backup_run_id": backup_run_id,
                "file": backup_file,
                "task_id": task_id,
                "executor": executor,
                "status": status,
                "start_time": start_time,
                "end_time": now(),
                "cost_seconds": int(time.time() - start_ts),
                "target": {"container": container_name, "host": bind_host, "port": port},
                "message": message,
                "log_file": log_path,
                "log_tail": log_tail,
                "docker_log_tail": docker_log_tail,
                "progress": 100 if status == "success" else int(progress_ref.get("value") or 0),
                "workdir": workdir or "",
                "container": container_name,
            },
            db_instance_id=db_instance_id,
            mysql_version=mysql_version,
        )

        close_log_file()

    if status != "success":
        sys.exit(1)


# ===================== CLI =====================
def main():
    p = argparse.ArgumentParser("restore mysql backup")
    p.add_argument("--backup-id", required=True)
    p.add_argument("--backup-file", required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--executor", default="worker")
    p.add_argument("--db-instance-id", default="")

    p.add_argument("--bind-host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=13306)

    p.add_argument("--container-name", default="")
    p.add_argument("--keep-container", action="store_true")
    p.add_argument("--keep-workdir", action="store_true")

    args = p.parse_args()

    if not args.container_name:
        args.container_name = f"restore-{args.backup_id}-{args.task_id}".replace("/", "_")[:80]

    restore(
        backup_id=args.backup_id,
        backup_file=args.backup_file,
        task_id=args.task_id,
        executor=args.executor,
        bind_host=args.bind_host,
        port=args.port,
        container_name=args.container_name,
        keep_container=args.keep_container,
        keep_workdir=args.keep_workdir,
        db_instance_id=args.db_instance_id,
    )


if __name__ == "__main__":
    main()
