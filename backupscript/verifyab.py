#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import subprocess
import tempfile
import shutil
import time
import argparse
import shlex
import json
from datetime import datetime
from pathlib import Path

# =========================================================
# 配置
# =========================================================
BACKUP_ROOT = "/data/db-backup"     # <<< 默认遍历该目录下所有备份目录
STATE_FILE = "/opt/db-backup/script/status/backup_status.jsonl"
VERIFY_MODE = os.getenv("VERIFY_MODE", "offline")

def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def update_state(biz, info):
    path = Path(STATE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)

    record = {
        "time": now(),
        "biz": biz,
        **info
    }

    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


# ===================== 工具函数 =====================
def run(cmd):
    print(f"[CMD] {cmd}")
    subprocess.check_call(cmd, shell=True)

def mysql_ready(container, retry=30):
    for _ in range(retry):
        ret = subprocess.call(
            f"docker exec {container} sh -c 'mysql -uroot -e \"select 1\" >/dev/null 2>&1'",
            shell=True,
        )
        if ret == 0:
            return True
        time.sleep(1)
    return False

# ===================== 备份 / 版本 =====================
def find_latest_tar(backup_dir):
    tars = [
        os.path.join(backup_dir, f)
        for f in os.listdir(backup_dir)
        if f.endswith(".tar")
    ]
    if not tars:
        raise FileNotFoundError(f"❌ 未找到 .tar in {backup_dir}")

    tars.sort(key=lambda x: os.path.getmtime(x), reverse=True)
    latest = tars[0]
    print(f"✅ 最新备份文件: {latest}")
    return latest

def detect_version(backup_dir):
    name = os.path.basename(backup_dir.rstrip("/"))
    if "80" in name or "8.0" in name:
        print("✅ 自动识别版本: 8.0")
        return "8.0"
    if "57" in name or "5.7" in name:
        print("✅ 自动识别版本: 5.7")
        return "5.7"
    raise RuntimeError(f"❌ 无法识别版本: {name}")

def find_real_backup_dir(base):
    subs = [d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))]
    if len(subs) != 1:
        raise RuntimeError(f" 找到 {len(subs)} 个子目录，预期 1: {base}")
    return os.path.join(base, subs[0])

# ===================== SQL 校验 =====================
def check_sql_result(dbname=None, tablename=None, sql=None):
    container = "mysql-verify"

    if dbname is None:
        run(f"docker exec {container} mysql -uroot -e 'select 1'")
        print("✅ 实例连通正常")
        return

    if sql is None:
        if tablename is None:
            cmd = (
                f"docker exec {container} "
                f"mysql -uroot -Nse {shlex.quote('SHOW TABLES FROM `' + dbname + '` LIMIT 1')}"
            )
            try:
                tablename = subprocess.check_output(cmd, shell=True, text=True).strip()
            except subprocess.CalledProcessError:
                raise RuntimeError(f" ❌ 库 `{dbname}` 不存在或无表")

            if not tablename:
                raise RuntimeError(f" ❌ 库 `{dbname}` 内无任何表")

        sql = f"SELECT * FROM `{dbname}`.`{tablename}` LIMIT 1;"

    out = subprocess.check_output(
        f"docker exec {container} mysql -uroot -e {shlex.quote(sql)}",
        shell=True, text=True
    )
    print("✅ SQL 执行成功：\n" + out)

# ===================== 主流程 =====================
def verify(backup_file, version, dbname=None, tablename=None, sql=None, keep_container=False):
    work_base = "/data/db-backup/tmp"
    os.makedirs(work_base, exist_ok=True)
    work = tempfile.mkdtemp(prefix="mysql_verify_", dir=work_base)

    restore_root = os.path.join(work, "restore")
    datadir = os.path.join(work, "data")
    os.makedirs(restore_root, exist_ok=True)
    os.makedirs(datadir, exist_ok=True)

    xb_image = (
        "docker-hub.tpo.xzoa.com/library/percona-xtrabackup:8.0.35"
        if version == "8.0"
        else "docker-hub.tpo.xzoa.com/library/percona-xtrabackup:2.4.28"
    )
    mysql_image = "docker-hub.tpo.xzoa.com/mysql:8.0" if version == "8.0" else "docker-hub.tpo.xzoa.com/mysql:5.7.37"

    print("=== 解 tar ===")
    run(f"tar -xf {backup_file} -C {restore_root}")
    run(f"chmod -R 0755 {restore_root} {datadir}")

    real = find_real_backup_dir(restore_root)
    print(f"real backup dir = {real}")

    real_in_docker = real.replace(work, "/work")
    datadir_in_docker = "/work/data"

    print("=== 解 .zst (若有) ===")
    run(f"docker run --rm --user 0 -v {work}:/work {xb_image} "
        f"sh -c 'xtrabackup --decompress --target-dir={real_in_docker} || true'")

    print("=== prepare ===")
    run(f"docker run --rm --user 0 -v {work}:/work {xb_image} "
        f"sh -c 'xtrabackup --prepare --target-dir={real_in_docker}'")

    print("=== copy-back ===")
    run(f"docker run --rm --user 0 -v {work}:/work {xb_image} "
        f"sh -c 'xtrabackup --copy-back --target-dir={real_in_docker} --datadir={datadir_in_docker}'")

    # ✅ 修 datadir owner → mysql:mysql
    print("=== 修复 datadir owner ===")
    run(
        f"docker run --rm "
        f"-v {datadir}:/var/lib/mysql "
        f"{mysql_image} "
        f"sh -c 'chown -R 999:999 /var/lib/mysql'"
    )

    # ✅ secure-file-priv 目录 = /var/lib/mysql-files
    mysql_files = os.path.join(datadir, "mysql-files")
    print("=== 修复 secure-file-priv 目录 ===")
    os.makedirs(mysql_files, exist_ok=True)
    run(
        f"docker run --rm "
        f"-v {mysql_files}:/var/lib/mysql-files "
        f"{mysql_image} "
        f"sh -c 'chown -R 999:999 /var/lib/mysql-files'"
    )

    run(f"chmod -R 0755 {datadir}")

    merged_cnf = os.path.join(real, "merged-my.cnf")
    if not os.path.isfile(merged_cnf):
        raise FileNotFoundError(" ❌ 未找到 merged-my.cnf")

    print("=== 启动 mysql ===")
    run(
        f"docker run -d --name mysql-verify "
        f"-v {datadir}:/var/lib/mysql "
        f"-v {mysql_files}:/var/lib/mysql-files "
        f"-v {merged_cnf}:/etc/my.cnf:ro "
        f"{mysql_image} "
        f"--defaults-file=/etc/my.cnf "
        f"--skip-grant-tables --skip-networking"
    )

    print("=== 等待 mysql ===")
    if not mysql_ready("mysql-verify"):
        run("docker rm -f mysql-verify || true")
        raise RuntimeError(" ❌ mysql 不可用")

    print("=== SQL 校验 ===")
    try:
        check_sql_result(dbname, tablename, sql)
        print("✅ 备份有效")
    finally:
        print("=== 清理 ===")
        if not keep_container:
            run("docker rm -f mysql-verify || true")
        shutil.rmtree(work)

# ===================== 遍历 =====================
def list_backup_dirs():
    return sorted([
        os.path.join(BACKUP_ROOT, d)
        for d in os.listdir(BACKUP_ROOT)
        if os.path.isdir(os.path.join(BACKUP_ROOT, d)) and d != "tmp"
    ])

# ===================== main =====================
def main():
    parser = argparse.ArgumentParser(description="MySQL 备份验证（自动遍历）")
    parser.add_argument("-d", "--database")
    parser.add_argument("-t", "--table")
    parser.add_argument("-s", "--sql")
    parser.add_argument("--keep-container", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="最多验证 N 个目录(默认全部)")

    args = parser.parse_args()

    dirs = list_backup_dirs()
    if not dirs:
        print("❌ 未发现备份目录")
        sys.exit(1)

    if args.limit > 0:
        dirs = dirs[:args.limit]

    print(f"待验证目录数: {len(dirs)}")

    results = []
    for d in dirs:
        print("=" * 80)
        print(f"Start verify dir: {d}")
        biz_name = os.path.basename(d.rstrip("/"))
        t0 = time.time()
        success = False
        err_msg = ""
        try:
            latest = find_latest_tar(d)
            version = detect_version(d)
            verify(latest, version, args.database, args.table, args.sql, keep_container=args.keep_container)
            success = True
        except Exception as e:
            err_msg = str(e)
            print(f"Verify failed: {e}")
        results.append((d, success))
        cost = int(time.time() - t0)
        record = {
            "type": "verify",
            "success": success,
            "total": 1,
            "success_count": 1 if success else 0,
            "failed": 0 if success else 1,
            "cost": cost,
            "mode": VERIFY_MODE
        }
        if err_msg:
            record["error"] = err_msg
        update_state(biz_name, record)

    print("\n" + "=" * 80)
    print("结果汇总：")
    ok = sum(1 for _, s in results if s)
    fail = len(results) - ok
    for d, s in results:
        print(("✅" if s else "❌"), d)
    print(f"总计: {len(results)} | 成功: {ok} | 失败: {fail}")

    if fail > 0:
        sys.exit(1)

if __name__ == "__main__":
    main()

