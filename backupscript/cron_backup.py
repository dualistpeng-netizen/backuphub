#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
import requests
import json

# =========================================================
# 配置
# =========================================================
BASE_DIR = "/opt/db-backup/script"
BACKUP_ROOT = "/data/db-backup"
PYTHON = "python3"

DOWNLOAD_HOST_PORT = "http://10.234.4.233:8080"

STATE_FILE = "/opt/db-backup/script/status/backup_status.jsonl"

JOBS = [
    { "name": "xzyc4-224_3306",  "backup": "xzyc4-224-mysql57-3306.py",  "verify": None },
    { "name": "xzyc4-224_3307",  "backup": "xzyc4-224-mysql80-3307.py",  "verify": None },
    { "name": "xzyc4-226_13308", "backup": "xzyc4-226-mysql80-13308.py", "verify": None },
    { "name": "xzyc4-226_3306",  "backup": "xzyc4-226-mysql80-3306.py",  "verify": None },

    # ✅ 统一校验脚本：只执行一次
    { "name": "verify-all", "backup": None, "verify": "verifyab.py" }
]

# =========================================================
# 工具
# =========================================================

def now():
    return datetime.now().strftime("%F %T")


def run_cmd_raw(cmd):
    return subprocess.run(cmd, shell=True)


def run_cmd_capture(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)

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

# 数值字段可能来自 stdout，做一次安全转换
def to_int(value):
    try:
        return int(value)
    except Exception:
        return None

# =========================================================
# ✅ 新版通知 → SendMsgToUser
# =========================================================

def send_webhook(text):
    try:
        message = text
        receiver = "101400"    # ← 固定

        json_data = {
            "appid": "1f60d9c3fa424f78a7192b1acde2c796",
            "receiver": receiver,
            "message": message,
        }

        headers = {"token": "0793b9d8"}
        url = "http://easy-api.tpo.xzoa.com/api/SendMsgToUser"

        r = requests.post(url, json=json_data, headers=headers, timeout=10)

        try:
            body = r.json()
        except:
            body = r.text

        print(f"[Notify] status={r.status_code}, resp={body}")

        if r.status_code != 200:
            print("[Notify] 状态码不是 200 → 视为失败")

    except Exception as e:
        print(f"[Notify] 通知失败: {e}")

# =========================================================
# 原逻辑不动
# =========================================================
def extract_biz(script_path: str) -> str:
    text = Path(script_path).read_text(encoding="utf-8", errors="ignore")

    m = re.search(r'BACKUP_LABEL_VALUE\s*=\s*["\']([^"\']+)["\']', text)
    if m:
        return m.group(1).strip().strip("/")

    m2 = re.search(r'BACKUP_LABEL_VALUE\s*=\s*f[\'"](.+?)[\'"]', text)
    if not m2:
        return ""

    tmpl = m2.group(1)

    nid = ""
    port = ""
    p1 = re.search(r'NODE_ID\s*=\s*["\']([^"\']+)["\']', text)
    if p1:
        nid = p1.group(1)

    p2 = re.search(r'PORT\s*=\s*["\']([^"\']+)["\']', text)
    if p2:
        port = p2.group(1)

    version = ""
    if "80" in tmpl:
        version = "mysql80"
    elif "57" in tmpl:
        version = "mysql57"

    if nid and version and port:
        return f"{nid}-{version}-{port}".strip("/")

    raw = re.sub(r"{.*?}", "", tmpl)
    return raw.strip().strip("/")


def find_latest_tar(biz: str):
    root = Path(BACKUP_ROOT) / biz
    if not root.exists():
        return None, None
    tars = sorted(root.glob("*.tar"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not tars:
        return None, None
    tar_file = tars[0]
    base = tar_file.stem
    return str(tar_file), base


def format_size(num_bytes: int) -> str:
    gb = num_bytes / (1024 ** 3)
    if gb >= 1:
        return f"{gb:.2f} GB"
    mb = num_bytes / (1024 ** 2)
    return f"{mb:.2f} MB"

def list_history(biz, limit=3):
    root = Path(BACKUP_ROOT) / biz
    if not root.exists():
        return ""
    tars = sorted(root.glob("*.tar"), key=lambda p: p.stat().st_mtime, reverse=True)
    return "\n".join(
        f"文件名: {p.name}, 文件大小: {format_size(p.stat().st_size)}"
        for p in tars[:limit]
    )


# =========================================================
# 主流程
# =========================================================
def main():

    batch_start_dt = datetime.now()
    batch_start_str = batch_start_dt.strftime("%Y-%m-%d %H:%M:%S")

    print(f"========== {now()}  batch start ==========\n")

    for item in JOBS:
        biz_name = item["name"]

        print(f"==== {now()} 开始业务: {biz_name} ====\n")

        last_biz = ""
        last_backup_name = ""

        # ============================
        #     1) 备份
        # ============================
        if item.get("backup"):
            script = os.path.join(BASE_DIR, item["backup"])
            t0 = time.time()

            print(f"{now()} → 执行备份: {script}")
            ret = run_cmd_raw(f"{PYTHON} {script}")
            cost = int(time.time() - t0)
            finish = now()

            biz = extract_biz(script)
            if biz:
                last_biz = biz

            if ret.returncode != 0:
                update_state(biz_name, {
                    "type": "backup",
                    "success": False,
                    "tar_size": 0,
                    "last_backup_time": finish
                })
                text = (
                    f"备份失败\n"
                    f"业务: {biz_name}\n"
                    f"脚本: {item['backup']}\n"
                    f"耗时: {cost}s\n"
                    f"时间: {finish}"
                )
                send_webhook(text)
                print(text)
                continue

            tar_file, backup_name = find_latest_tar(last_biz)
            if not tar_file:
                text = (
                    f"备份成功但未找到 tar\n"
                    f"业务: {biz_name}\n"
                    f"时间: {finish}"
                )
                send_webhook(text)
                print(text)
                continue

            size = Path(tar_file).stat().st_size

            update_state(biz_name, {
              "type": "backup",
              "success": True,
              "tar_size": size,
              "last_backup_time": finish
            })

            last_backup_name = backup_name
            history_lines = list_history(last_biz, limit=3)

            h = cost // 3600
            m = (cost % 3600) // 60
            s = cost % 60

            text = (
                f"备份完成通知: {biz_name}\n"
                f"备份启动时间: {batch_start_str}\n"
                f"备份耗时: {h}小时{m}分钟{s}秒\n"
                f"历史备份信息:\n"
                f"{history_lines}\n"
                f"下载链接: {DOWNLOAD_HOST_PORT}"
            )

            send_webhook(text)
            print(text)

        # ============================
        #     2) 校验（统一脚本）
        # ============================
        if item.get("verify"):
            script = os.path.join(BASE_DIR, item["verify"])

            print(f"{now()} → 执行校验: {script}")
            t0 = time.time()
            ret = run_cmd_capture(f"{PYTHON} {script}")
            cost = int(time.time() - t0)
            finish = now()

            stdout = ret.stdout or ""
            status = "成功" if ret.returncode == 0 else "失败"

            # == 解析汇总 ==
            summary_total = summary_ok = summary_fail = "?"
            m = re.search(r"总计:\s*(\d+)\s*\|\s*成功:\s*(\d+)\s*\|\s*失败:\s*(\d+)", stdout)
            if m:
                summary_total, summary_ok, summary_fail = m.group(1), m.group(2), m.group(3)

            # 校验结果也写入 JSONL，供后端读取展示
            verify_info = {
                "type": "verify",
                "success": ret.returncode == 0,
                "cost": cost
            }
            total_val = to_int(summary_total)
            ok_val = to_int(summary_ok)
            fail_val = to_int(summary_fail)
            if total_val is not None:
                verify_info["total"] = total_val
            if ok_val is not None:
                verify_info["success_count"] = ok_val
            if fail_val is not None:
                verify_info["failed"] = fail_val
            update_state(biz_name, verify_info)

            text = (
                f"校验{status}\n"
                f"业务: {biz_name}\n"
                f"总计: {summary_total} | 成功: {summary_ok} | 失败: {summary_fail}\n"
                f"耗时: {cost}s\n"
                f"时间: {finish}"
            )

            # 失败详情
            if summary_fail != "0":
                fails = "\n".join(
                    [line for line in stdout.splitlines() if line.startswith("✗")]
                )
                if fails:
                    text += f"\n失败详情:\n{fails}"

            send_webhook(text)
            print(text)

        print(f"==== {now()} 业务结束: {biz_name} ====\n")

    print(f"========== {now()}  batch end ==========\n")


if __name__ == "__main__":
    main()
