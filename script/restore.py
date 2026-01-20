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


# ===================== 基本配置 =====================
DEFAULT_DB_INSTANCE_ID = os.getenv("DB_INSTANCE_ID", "").strip()
DEFAULT_MYSQL_VERSION = os.getenv("MYSQL_VERSION", "").strip()

# 你原来的临时工作目录（不改）
WORK_BASE = "/data/db-backup/tmp"
TASK_LOG_DIR = os.getenv("TASK_LOG_DIR", "/data/db-backup/logs")
TASK_LOG_TAIL = int(os.getenv("TASK_LOG_TAIL", "4000"))
TASK_REPORT_INTERVAL = int(os.getenv("TASK_REPORT_INTERVAL", "5"))

# ✅ 新增：最终“一个容器对应一个目录”的固定落盘目录（可通过环境变量覆盖）
# 例如：/data/mysql-restore/<backup_id>/<task_id>/data
FINAL_DATADIR_BASE = os.getenv("FINAL_DATADIR_BASE", "/opt/db-backup/mysql-restore").strip() or "/opt/db-backup/mysql-restore"

MYSQL_57 = "mysql:5.7.37"
MYSQL_80 = "mysql:8.0"
XTRA_57 = "percona/percona-xtrabackup:2.4.28"
XTRA_80 = "percona/percona-xtrabackup:8.0.35"

LOG_HANDLE = None
LOG_PATH = ""
LOG_LOCK = threading.Lock()


# ===================== 工具函数 =====================
def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    line = f"[restore] {msg}"
    print(line, flush=True)
    write_log(line + "\n")


def q(v):
    return shlex.quote(str(v))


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


def ensure_dir(p):
    Path(p).mkdir(parents=True, exist_ok=True)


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

def normalize_int(v):
    try:
        v = str(v).strip()
        return int(v) if v else None
    except Exception:
        return None


def db_fetch_one(sql, params=None):
    try:
        conn = db_store.get_connection()
    except Exception:
        return {}
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            row = cur.fetchone()
            if not row or not cur.description:
                return {}
            cols = [desc[0] for desc in cur.description]
            return dict(zip(cols, row))
    except Exception:
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def resolve_access_endpoint(executor, db_instance_id=None, backup_id=""):
    candidates = []
    if executor:
        candidates.append(
            (
                "SELECT access_host, access_port "
                "FROM storage_node "
                "WHERE executor=%s AND is_active=1 "
                "ORDER BY id LIMIT 1",
                (executor,),
            )
        )
    if db_instance_id is not None and db_instance_id != "":
        candidates.append(
            (
                "SELECT s.access_host, s.access_port "
                "FROM db_instance d "
                "JOIN storage_node s ON d.storage_node_id = s.id "
                "WHERE d.id=%s LIMIT 1",
                (db_instance_id,),
            )
        )
    if backup_id:
        candidates.append(
            (
                "SELECT s.access_host, s.access_port "
                "FROM db_instance d "
                "JOIN storage_node s ON d.storage_node_id = s.id "
                "WHERE d.backup_id=%s LIMIT 1",
                (backup_id,),
            )
        )
    for sql, params in candidates:
        row = db_fetch_one(sql, params)
        if not row:
            continue
        access_host = str(row.get("access_host") or "").strip()
        access_port = normalize_int(row.get("access_port"))
        if access_host:
            return access_host, access_port or 0
    return "", 0


def detect_mysql_version(text):
    if not text:
        return ""
    t = str(text).lower()
    if "8.0" in t or "mysql80" in t:
        return "8.0"
    if "5.7" in t or "mysql57" in t:
        return "5.7"
    return ""


def detect_images(backup_file, backup_id="", mysql_version=""):
    v = mysql_version or detect_mysql_version(backup_id) or detect_mysql_version(backup_file)
    if v.startswith("8"):
        return XTRA_80, MYSQL_80, "8.0"
    return XTRA_57, MYSQL_57, "5.7"


def pick_free_port(bind_host):
    s = socket.socket()
    s.bind((bind_host, 0))
    port = s.getsockname()[1]
    s.close()
    return port


def port_free(bind_host, port):
    try:
        s = socket.socket()
        s.bind((bind_host, int(port)))
        s.close()
        return True
    except Exception:
        return False


def tcp_open(host, port, timeout=1.0):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, int(port)))
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


# ===================== xtrabackup 结构识别 =====================
def find_xtrabackup_dir(root):
    """
    在解压后的目录中，找到真正的 xtrabackup 目录
    依据：存在 xtrabackup_checkpoints 文件
    """
    root = Path(root)

    if (root / "xtrabackup_checkpoints").exists():
        return str(root)

    for p in root.iterdir():
        if p.is_dir() and (p / "xtrabackup_checkpoints").exists():
            return str(p)

    raise RuntimeError("cannot find xtrabackup_checkpoints in extracted backup")


def find_merged_cnf(xdir):
    cand = Path(xdir) / "merged-my.cnf"
    if cand.is_file():
        return str(cand)
    return None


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


def assert_copyback_ok(datadir):
    datadir = str(datadir)
    if not os.path.exists(os.path.join(datadir, "ibdata1")):
        raise RuntimeError("ibdata1 missing after copy-back")
    if not os.path.isdir(os.path.join(datadir, "mysql")):
        raise RuntimeError("mysql system db missing")


def chown_datadir(datadir):
    datadir = str(datadir)
    # 优先 mysql:mysql，失败再兜底 999
    try_run(f"chown -R mysql:mysql {q(datadir)}")
    try_run(f"chown -R 999:999 {q(datadir)}")
    # 不递归 chmod，避免改坏权限


# ===================== MySQL 8.0 restore 必修补丁 =====================
def mysql80_post_copyback_fix(datadir):
    """
    解决：
      ./#innodb_temp/temp_1.ibt open OS error 71
      Operating system error 2
    关键：'#' 目录必须整体 quote，否则 shell 会把 # 当注释吞掉
    """
    dd = Path(datadir)

    # 1) ibtmp1 不能从备份带回
    try_run(f"rm -f {q(dd / 'ibtmp1')}")

    # 2) #innodb_temp：删目录重建（不要只清空内容）
    temp_dir = dd / "#innodb_temp"
    try_run(f"rm -rf {q(temp_dir)}")
    try_run(f"mkdir -p {q(temp_dir)}")
    try_run(f"chmod 0777 {q(temp_dir)}")
    try_run(f"chown -R 999:999 {q(temp_dir)}")

    # 3) #innodb_redo：同理重建（避免 redo 目录异常）
    redo_dir = dd / "#innodb_redo"
    try_run(f"rm -rf {q(redo_dir)}")
    try_run(f"mkdir -p {q(redo_dir)}")
    try_run(f"chmod 0777 {q(redo_dir)}")
    try_run(f"chown -R 999:999 {q(redo_dir)}")

    # 4) datadir 可进入
    try_run(f"chmod 0755 {q(dd)}")


# ===================== Ready 探测（不依赖密码） =====================
def mysql_ready(container, bind_host, port, timeout=180):
    for _ in range(timeout):
        # 最可靠方式
        if subprocess.call(
            f"docker exec {q(container)} sh -lc 'mysqladmin ping --silent >/dev/null 2>&1'",
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) == 0:
            log("mysql ready (mysqladmin ping)")
            return True

        # 日志辅助
        try:
            logs = subprocess.check_output(
                f"docker logs --tail 200 {q(container)}",
                shell=True,
                text=True,
                errors="ignore",
            ).lower()
            if "ready for connections" in logs:
                log("mysql ready (log)")
                return True
        except Exception:
            pass

        time.sleep(1)

    return False


def backup_run_id_from_file(path):
    if not path:
        return ""
    name = Path(path).name
    for s in (".tar.gz", ".tgz", ".tar"):
        if name.endswith(s):
            return name[:-len(s)]
    return Path(name).stem


def resolve_backup_id(backup_id, backup_file):
    original = backup_id or ""
    derived = ""
    if backup_file:
        try:
            derived = Path(backup_file).parent.name
        except Exception:
            pass
    if derived and derived != original:
        return derived, original
    if not original and derived:
        return derived, ""
    return original, ""


def write_event(ev, db_instance_id=None, mysql_version=""):
    if db_instance_id is not None:
        ev["db_instance_id"] = db_instance_id
    if mysql_version:
        ev["mysql_version"] = mysql_version
    db_store.insert_event(ev, db_instance_id=db_instance_id)

def progress_for_stage(stage):
    mapping = {
        "prepare_workdir": 10,
        "prepare_dirs": 12,
        "extract": 20,
        "find_backup_dir": 25,
        "find_merged_cnf": 28,
        "decompress": 35,
        "prepare": 45,
        "copy-back": 60,
        "validate_tmp_datadir": 70,
        "mysql80_post_copyback_fix": 75,
        "fix_permissions_tmp": 78,
        "finalize_datadir": 82,
        "cleanup_container": 85,
        "start_mysql": 90,
        "wait_mysql": 95,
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
    start_ts = time.time()
    start_time = now()

    db_instance_id = normalize_int(db_instance_id)
    backup_id, backup_id_input = resolve_backup_id(backup_id, backup_file)
    backup_run_id = backup_run_id_from_file(backup_file)
    log_path = build_log_path("restore", backup_id, task_id)
    set_log_file(log_path)

    if not os.path.isfile(backup_file):
        raise RuntimeError(f"backup file not found: {backup_file}")

    xb_image, mysql_image, mysql_version = detect_images(backup_file, backup_id)

    # 端口（你原有逻辑不动）
    port_val = normalize_int(port) or 0
    if port_val <= 0 or not port_free(bind_host, port_val):
        port = pick_free_port(bind_host)
    else:
        port = port_val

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
            "type": "restore",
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
        "restore",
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

    # ✅ 最终落盘目录：一个容器对应一个目录（满足你要求）
    # 目录结构：FINAL_DATADIR_BASE/<backup_id>/<task_id>/data
    final_root = Path(FINAL_DATADIR_BASE) / str(backup_id).replace("/", "_") / str(task_id).replace("/", "_")
    final_datadir = final_root / "data"

    try:
        set_stage("prepare_workdir")
        ensure_dir(WORK_BASE)
        workdir = tempfile.mkdtemp(prefix="restore_", dir=WORK_BASE)
        runtime_ref["workdir"] = workdir

        restore_root = os.path.join(workdir, "restore")
        tmp_datadir = os.path.join(workdir, "data")

        set_stage("prepare_dirs")
        ensure_dir(restore_root)
        ensure_dir(tmp_datadir)

        log(f"workdir={workdir}")
        log(f"final_datadir={final_datadir}")

        # 解压
        set_stage("extract")
        run(f"tar -xf {q(backup_file)} -C {q(restore_root)}")
        run(f"chmod -R 0755 {q(restore_root)}", check=False)

        # 找真正的 xtrabackup 目录
        set_stage("find_backup_dir")
        xb_dir = find_xtrabackup_dir(restore_root)
        xb_in_docker = xb_dir.replace(workdir, "/work")

        set_stage("find_merged_cnf")
        merged_cnf = find_merged_cnf(xb_dir)
        merged_cnf_fixed = sanitize_mysql_cnf(merged_cnf, workdir) or merged_cnf

        # ===== xtrabackup =====
        # ✅ 必须 root 运行，否则会 errno 13（你之前遇到过）
        set_stage("decompress")
        run(
            f"docker run --rm -u 0:0 -v {q(workdir)}:/work {xb_image} "
            f"sh -c {q(f'xtrabackup --decompress --target-dir={xb_in_docker} || true')}"
        )

        set_stage("prepare")
        run(
            f"docker run --rm -u 0:0 -v {q(workdir)}:/work {xb_image} "
            f"sh -c {q(f'xtrabackup --prepare --target-dir={xb_in_docker}')}"
        )

        set_stage("copy-back")
        run(
            f"docker run --rm -u 0:0 -v {q(workdir)}:/work {xb_image} "
            f"sh -c {q(f'xtrabackup --copy-back --target-dir={xb_in_docker} --datadir=/work/data')}"
        )

        set_stage("validate_tmp_datadir")
        assert_copyback_ok(tmp_datadir)

        # 🔥 MySQL 8.0 必修：修复临时表空间/redo 目录
        set_stage("mysql80_post_copyback_fix")
        if str(mysql_version).startswith("8"):
            mysql80_post_copyback_fix(tmp_datadir)

        set_stage("fix_permissions_tmp")
        chown_datadir(tmp_datadir)

        # ✅ 核心修复：落盘到固定目录（一个容器对应一个目录），避免“看似 restore，实际初始化新库”
        set_stage("finalize_datadir")
        ensure_dir(final_datadir)
        # rsync 覆盖式同步，保证最终目录干净且一致
        run(f"rsync -a --delete {q(tmp_datadir)}/ {q(final_datadir)}/")
        # 修复最终目录属主（容器 mysql 用户可写）
        chown_datadir(final_datadir)

        # ---------- 启动 MySQL ----------
        set_stage("cleanup_container")
        try_run(f"docker rm -f {q(container_name)}")

        cnf_mount = ""
        if merged_cnf_fixed and os.path.isfile(merged_cnf_fixed):
            cnf_mount = f"-v {q(merged_cnf_fixed)}:/etc/mysql/conf.d/99-restore.cnf:ro"
        else:
            log("merged-my.cnf not found, using default mysql config")

        set_stage("start_mysql")
        run(
            f"docker run -d "
            f"--name {q(container_name)} "
            f"--restart unless-stopped "
            f"-p {bind_host}:{port}:3306 "
            f"-v {q(final_datadir)}:/var/lib/mysql "
            f"{cnf_mount} "
            f"{q(mysql_image)} "
            f"--datadir=/var/lib/mysql --tmpdir=/tmp"
        )

        set_stage("wait_mysql")
        log("waiting mysql ready ...")
        if not mysql_ready(container_name, bind_host, port):
            run(f"docker logs --tail 200 {q(container_name)}", check=False)
            raise RuntimeError("mysql not ready")

        set_stage("done")
        status = "success"
        message = ""
        log(f"RESTORE SUCCESS: {bind_host}:{port}")
        log(f"DATA DIR: {final_datadir}")

    except Exception as e:
        status = "failed"
        raw_message = str(e)
        message = f"{stage}: {raw_message}" if stage else raw_message
        log(f"ERROR: {message}")
        if container_name:
            try:
                docker_log_tail = subprocess.check_output(
                    f"docker logs --tail 200 {q(container_name)}",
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

        if status != "success" and not keep_container:
            try_run(f"docker rm -f {q(container_name)}")

        # 你原逻辑：成功可删临时 workdir；最终 datadir 不删（这是“一个容器对应一个目录”的要求）
        if workdir and not keep_workdir:
            shutil.rmtree(workdir, ignore_errors=True)

        log_tail = read_log_tail(log_path, TASK_LOG_TAIL)
        if docker_log_tail:
            docker_log_tail = docker_log_tail[-TASK_LOG_TAIL:]

        connection = None
        if status == "success":
            access_host, access_port = resolve_access_endpoint(executor, db_instance_id, backup_id)
            mysql_host = access_host or bind_host
            mysql_port = access_port or port
            connection = {
                "host": bind_host,
                "port": port,
                "access_host": access_host,
                "access_port": access_port,
                "container": container_name,
                "user": "root",
                "password_hint": "使用原库密码",
                "mysql_cli": f"mysql -h {mysql_host} -P {mysql_port} -uroot -p",
            }

        write_event(
            {
                "time": now(),
                "type": "restore",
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
                "final_datadir": str(final_datadir),
                "log_file": log_path,
                "log_tail": log_tail,
                "docker_log_tail": docker_log_tail,
                "connection": connection,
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
    p = argparse.ArgumentParser("mysql restore tool")

    # 你原来就有的参数（保持）
    p.add_argument("--backup-id", required=True)
    p.add_argument("--backup-file", required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--executor", default="worker")
    p.add_argument("--db-instance-id", default=DEFAULT_DB_INSTANCE_ID)

    p.add_argument("--bind-host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=0)

    p.add_argument("--container-name", default="")
    p.add_argument("--keep-container", action="store_true")
    p.add_argument("--keep-workdir", action="store_true")

    args = p.parse_args()

    if not args.container_name:
        safe_backup = str(args.backup_id).replace("/", "_")
        safe_task = str(args.task_id).replace("/", "_")
        safe_port = str(args.port or 0)
        args.container_name = f"restore-{safe_backup}-{safe_task}-{safe_port}"[:80]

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
