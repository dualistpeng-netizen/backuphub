#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
from datetime import datetime, timedelta
from pathlib import Path
import requests

# =========================================================
# 配置
# =========================================================
STATE_FILE = "/opt/db-backup/script/status/backup_status.jsonl"

# 统计窗口（分钟）
WINDOW_MINUTES = 120

# =========================================================
# 工具
# =========================================================
def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def format_size(num_bytes: int) -> str:
    gb = num_bytes / (1024 ** 3)
    if gb >= 1:
        return f"{gb:.2f} GB"
    mb = num_bytes / (1024 ** 2)
    return f"{mb:.2f} MB"


# =========================================================
# 读取状态并汇总
# =========================================================
def final_summary(from_dt: datetime):
    path = Path(STATE_FILE)
    if not path.exists():
        return "无备份状态文件"

    records = []

    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
                # 仅统计备份记录，跳过校验等其他类型
                if rec.get("type") and rec.get("type") != "backup":
                    continue
                rec_time = datetime.strptime(rec["time"], "%Y-%m-%d %H:%M:%S")
                if rec_time >= from_dt:
                    records.append(rec)
            except:
                continue

    if not records:
        return "统计窗口内无备份记录"

    total = len(records)
    succ = sum(1 for r in records if r.get("success"))
    fail = total - succ

    msg = [
        "备份状态汇总：",
        f"统计窗口: 最近 {WINDOW_MINUTES} 分钟",
        f"总计: {total} | 成功: {succ} | 失败: {fail}",
        "",
        "最新状态："
    ]

    latest_by_biz = {}
    for r in records:
        latest_by_biz[r["biz"]] = r

    for biz, info in latest_by_biz.items():
        ok = "成功" if info.get("success") else "失败"
        size = info.get("tar_size", 0)
        t = info.get("time", "?")
        msg.append(f"{biz}: {ok} | {format_size(size)} | 时间: {t}")

    return "\n".join(msg)


# =========================================================
# Webhook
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
# 主流程（只读状态 → 发通知）
# =========================================================
def main():
    from_dt = datetime.now() - timedelta(minutes=WINDOW_MINUTES)

    summary_text = final_summary(from_dt)
    send_webhook(summary_text)


if __name__ == "__main__":
    main()
