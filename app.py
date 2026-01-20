import json, os, sys, asyncio, httpx, re, shutil, uuid, time
from datetime import datetime, timedelta
from fastapi import FastAPI, Body, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote

SCRIPT_DIR = os.path.join(os.path.dirname(__file__), "script")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import db_store

app = FastAPI()

# 跨域配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"]
)

# 目录配置
CONFIG_DB_KEY = "endpoints"
TEMP_DIR = "temp_downloads"
EXPORT_DIR = "exports"
BACKUP_ROOT = os.getenv("BACKUP_ROOT", "/data/db-backup").strip()
BACKUP_DOWNLOAD_BASE_URL = os.getenv("BACKUP_DOWNLOAD_BASE_URL", "/downloads").strip()
DB_EVENT_QUERY_LIMIT = int(os.getenv("DB_EVENT_QUERY_LIMIT", "2000"))
DEFAULT_EXECUTOR = os.getenv("DEFAULT_EXECUTOR", "").strip()

for d in [TEMP_DIR, EXPORT_DIR]:
    if not os.path.exists(d): os.makedirs(d)

app.mount("/downloads", StaticFiles(directory=EXPORT_DIR), name="downloads")

tasks_status = {}

# --- 工具函数：递归扫描远程目录 ---
async def get_all_file_urls(client, base_url, current_path):
    """
    当用户点击“打包文件夹”时，后端需要递归检索该文件夹下所有文件的直链
    """
    files = []
    target = urljoin(base_url, current_path.lstrip('/'))
    try:
        resp = await client.get(target, timeout=10.0)
        soup = BeautifulSoup(resp.text, "html.parser")
        container = soup.find("pre")
        if not container: return []

        for link in container.find_all("a"):
            href = link.get("href")
            if not href or href.startswith("..") or href.startswith("/"): continue
            
            # 拼接完整路径
            full_item_path = urljoin(current_path, href)
            
            if href.endswith('/'):
                # 如果是子目录，递归查找
                sub_files = await get_all_file_urls(client, base_url, full_item_path)
                files.extend(sub_files)
            else:
                # 如果是文件，记录完整直链
                files.append(urljoin(base_url, full_item_path))
    except Exception as e:
        print(f"扫描目录失败: {e}")
    return files

# --- 自动清理逻辑 ---
async def auto_cleanup_task():
    while True:
        now = time.time()
        for folder in [EXPORT_DIR, TEMP_DIR]:
            if not os.path.exists(folder): continue
            for f in os.listdir(folder):
                fp = os.path.join(folder, f)
                if os.stat(fp).st_mtime < now - 3600: # 清理1小时前的文件
                    try:
                        if os.path.isfile(fp): os.remove(fp)
                        else: shutil.rmtree(fp)
                    except: pass
        await asyncio.sleep(600)

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(auto_cleanup_task())

# --- 基础接口 ---
def normalize_data(data):
    if not isinstance(data, dict):
        data = {}

    groups = data.get("groups")
    if not isinstance(groups, list):
        data["groups"] = []
    for group in data["groups"]:
        if not isinstance(group, dict):
            continue
        nodes = group.get("nodes")
        if not isinstance(nodes, list):
            group["nodes"] = []

    dashboard = data.get("dashboard")
    if not isinstance(dashboard, dict):
        dashboard = {}
        data["dashboard"] = dashboard

    if "total_storage_gb" not in dashboard:
        dashboard["total_storage_gb"] = None

    restore_drill = dashboard.get("restore_drill")
    if not isinstance(restore_drill, dict):
        restore_drill = {}
        dashboard["restore_drill"] = restore_drill

    restore_drill.setdefault("date", "")
    restore_drill.setdefault("status", "unknown")
    restore_drill.setdefault("note", "")

    storage_nodes = data.get("storage_nodes")
    if not isinstance(storage_nodes, list):
        data["storage_nodes"] = []
    for node in data.get("storage_nodes", []):
        if not isinstance(node, dict):
            continue


    return data


def safe_int(value):
    try:
        return int(value)
    except Exception:
        return None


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


def db_execute(sql, params=None):
    conn = db_store.get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
    finally:
        conn.close()


def load_config_from_db():
    try:
        rows = db_fetch_rows(
            "SELECT config_value FROM app_config WHERE config_key=%s LIMIT 1",
            (CONFIG_DB_KEY,),
        )
    except Exception:
        return None
    if not rows:
        return None
    value = rows[0].get("config_value")
    if not value:
        return None
    try:
        return json.loads(value)
    except Exception:
        return None


def save_config_to_db(payload):
    data = json.dumps(payload, ensure_ascii=False)
    db_execute(
        "INSERT INTO app_config (config_key, config_value) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE config_value=VALUES(config_value)",
        (CONFIG_DB_KEY, data),
    )


def load_dashboard_from_db():
    data = load_config_from_db()
    if isinstance(data, dict):
        if "dashboard" in data:
            dashboard = data.get("dashboard")
            if isinstance(dashboard, dict):
                return dashboard
        if "total_storage_gb" in data or "restore_drill" in data:
            return data
    return {}


def load_biz_lines_from_db():
    try:
        return db_fetch_rows(
            "SELECT id, name, code, owner, sort_order "
            "FROM biz_line "
            "WHERE is_active=1 "
            "ORDER BY sort_order, id"
        )
    except Exception:
        return []


def load_storage_nodes_from_db():
    try:
        return db_fetch_rows(
            "SELECT id, name, base_url, executor, access_host, access_port "
            "FROM storage_node "
            "WHERE is_active=1 "
            "ORDER BY id"
        )
    except Exception:
        return []


def load_storage_node_map():
    nodes = load_storage_nodes_from_db()
    mapping = {}
    for node in nodes:
        try:
            key = int(node.get("id"))
        except Exception:
            continue
        mapping[key] = node
    return mapping


def load_db_instances_from_db():
    try:
        return db_fetch_rows(
            "SELECT id, biz_line_id, storage_node_id, name, env, mysql_version, "
            "backup_id, backup_root "
            "FROM db_instance "
            "WHERE is_active=1 "
            "ORDER BY id"
        )
    except Exception:
        return []


def normalize_storage_nodes_payload(payload):
    nodes = payload.get("storage_nodes")
    if not isinstance(nodes, list):
        return []
    normalized = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        name = str(node.get("name") or "").strip()
        base_url = str(node.get("base_url") or "").strip()
        executor = str(node.get("executor") or "").strip()
        access_host = str(node.get("access_host") or "").strip()
        access_port_value = safe_int(node.get("access_port"))
        access_port = access_port_value if access_port_value is not None else 0
        node_id = safe_int(node.get("id"))
        if not name or not base_url:
            continue
        normalized.append(
            {
                "id": node_id,
                "name": name,
                "base_url": base_url,
                "executor": executor,
                "access_host": access_host,
                "access_port": access_port,
            }
        )
    return normalized


def save_storage_nodes_to_db(nodes):
    existing = db_fetch_rows("SELECT id, name FROM storage_node")
    id_map = {row.get("id"): row for row in existing if row.get("id") is not None}
    name_to_id = {row.get("name"): row.get("id") for row in existing if row.get("name")}
    active_ids = [node.get("id") for node in nodes if node.get("id")]

    if active_ids:
        placeholders = ", ".join(["%s"] * len(active_ids))
        db_execute(
            f"UPDATE storage_node SET is_active=0 WHERE id NOT IN ({placeholders})",
            active_ids,
        )
    else:
        db_execute("UPDATE storage_node SET is_active=0")

    for node in nodes:
        node_id = node.get("id")
        name = node.get("name") or ""
        base_url = node.get("base_url") or ""
        executor = node.get("executor") or ""
        access_host = node.get("access_host") or ""
        access_port = safe_int(node.get("access_port"))
        access_port = access_port if access_port is not None else 0
        if node_id and node_id in id_map:
            db_execute(
                "UPDATE storage_node SET name=%s, base_url=%s, executor=%s, access_host=%s, access_port=%s, is_active=1 WHERE id=%s",
                (name, base_url, executor, access_host, access_port, node_id),
            )
        elif name in name_to_id:
            db_execute(
                "UPDATE storage_node SET base_url=%s, executor=%s, access_host=%s, access_port=%s, is_active=1 WHERE id=%s",
                (base_url, executor, access_host, access_port, name_to_id[name]),
            )
        else:
            db_execute(
                "INSERT INTO storage_node (name, base_url, executor, access_host, access_port, is_active) VALUES (%s, %s, %s, %s, %s, 1)",
                (name, base_url, executor, access_host, access_port),
            )


def build_storage_node_url(base_url, backup_id):
    if not base_url:
        return ""
    base = str(base_url).strip()
    if not base:
        return ""
    backup = str(backup_id or "").strip().strip("/")
    if not backup:
        return ""
    return ensure_trailing_slash(f"{base.rstrip('/')}/{backup}")


def build_groups_from_db():
    biz_lines = load_biz_lines_from_db()
    instances = load_db_instances_from_db()
    storage_nodes = load_storage_node_map()
    groups = []
    line_map = {}
    for line in biz_lines:
        name = line.get("name") or "未命名业务线"
        group = {"name": name, "nodes": []}
        groups.append(group)
        line_map[line.get("id")] = group

    unassigned_nodes = []
    for instance in instances:
        storage_node_id = instance.get("storage_node_id")
        backup_id = instance.get("backup_id") or ""
        base_url = ""
        if storage_node_id is not None:
            try:
                base_url = storage_nodes.get(int(storage_node_id), {}).get("base_url") or ""
            except Exception:
                base_url = ""
        url = build_storage_node_url(base_url, backup_id)
        node = {
            "name": instance.get("name") or backup_id or f"实例 {instance.get('id')}",
            "url": url,
            "env": instance.get("env") or "",
            "backup_id": backup_id,
            "storage_node_id": storage_node_id,
        }
        line_id = instance.get("biz_line_id")
        if line_id in line_map:
            line_map[line_id]["nodes"].append(node)
        else:
            unassigned_nodes.append(node)

    if unassigned_nodes:
        groups.append({"name": "未分配业务线", "nodes": unassigned_nodes})
    return groups


def normalize_groups_payload(payload):
    groups = payload.get("groups")
    if not isinstance(groups, list):
        return []

    normalized = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        name = str(group.get("name") or "").strip()
        if not name:
            continue
        nodes = group.get("nodes")
        if not isinstance(nodes, list):
            nodes = []
        normalized_nodes = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            backup_id = str(node.get("backup_id") or "").strip()
            node_name = str(node.get("name") or "").strip()
            storage_node_id = safe_int(node.get("storage_node_id"))
            if not backup_id:
                backup_id = node_name
            if not backup_id:
                continue
            normalized_nodes.append(
                {
                    "name": node_name or backup_id,
                    "backup_id": backup_id,
                    "env": str(node.get("env") or "").strip(),
                    "storage_node_id": storage_node_id,
                }
            )
        normalized.append({"name": name, "nodes": normalized_nodes})
    return normalized


def validate_backup_ids_unique(groups):
    seen = set()
    duplicates = []
    for group in groups:
        for node in group.get("nodes", []):
            backup_id = node.get("backup_id") or ""
            if not backup_id:
                continue
            if backup_id in seen:
                duplicates.append(backup_id)
            else:
                seen.add(backup_id)
    if duplicates:
        dup_list = ", ".join(sorted(set(duplicates)))
        raise HTTPException(status_code=400, detail=f"backup_id 重复: {dup_list}")


def save_groups_to_db(groups):
    existing_lines = db_fetch_rows("SELECT id, name FROM biz_line")
    name_to_id = {
        row.get("name"): row.get("id")
        for row in existing_lines
        if row.get("name")
    }
    group_names = [group.get("name") for group in groups if group.get("name")]
    if group_names:
        placeholders = ", ".join(["%s"] * len(group_names))
        db_execute(
            f"UPDATE biz_line SET is_active=0 WHERE name NOT IN ({placeholders})",
            group_names,
        )
    else:
        db_execute("UPDATE biz_line SET is_active=0")

    for idx, group in enumerate(groups):
        name = group.get("name") or ""
        if not name:
            continue
        if name in name_to_id:
            db_execute(
                "UPDATE biz_line SET is_active=1, sort_order=%s WHERE id=%s",
                (idx, name_to_id[name]),
            )
        else:
            db_execute(
                "INSERT INTO biz_line (name, sort_order, is_active) VALUES (%s, %s, 1)",
                (name, idx),
            )
            rows = db_fetch_rows("SELECT id FROM biz_line WHERE name=%s", (name,))
            if rows:
                name_to_id[name] = rows[0].get("id")
        group["_biz_line_id"] = name_to_id.get(name)

    existing_instances = db_fetch_rows("SELECT id, backup_id FROM db_instance")
    backup_to_id = {
        row.get("backup_id"): row.get("id")
        for row in existing_instances
        if row.get("backup_id")
    }
    backup_ids = [
        node.get("backup_id")
        for group in groups
        for node in group.get("nodes", [])
        if node.get("backup_id")
    ]
    if backup_ids:
        placeholders = ", ".join(["%s"] * len(backup_ids))
        db_execute(
            f"UPDATE db_instance SET is_active=0 WHERE backup_id NOT IN ({placeholders})",
            backup_ids,
        )
    else:
        db_execute("UPDATE db_instance SET is_active=0")

    for group in groups:
        line_id = group.get("_biz_line_id")
        for node in group.get("nodes", []):
            backup_id = node.get("backup_id") or ""
            if not backup_id:
                continue
            name = node.get("name") or backup_id
            env = node.get("env") or ""
            storage_node_id = safe_int(node.get("storage_node_id"))
            if backup_id in backup_to_id:
                db_execute(
                    "UPDATE db_instance "
                    "SET biz_line_id=%s, "
                    "storage_node_id=COALESCE(%s, storage_node_id), "
                    "name=COALESCE(NULLIF(%s, ''), name), "
                    "env=COALESCE(NULLIF(%s, ''), env), "
                    "is_active=1 "
                    "WHERE id=%s",
                    (
                        line_id,
                        storage_node_id,
                        name,
                        env,
                        backup_to_id[backup_id],
                    ),
                )
            else:
                db_execute(
                    "INSERT INTO db_instance "
                    "(biz_line_id, storage_node_id, name, env, mysql_version, backup_id, backup_root, is_active) "
                    "VALUES (%s, %s, %s, %s, '', %s, '', 1)",
                    (line_id, storage_node_id, name, env, backup_id),
                )


def check_db_connection():
    try:
        conn = db_store.get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        finally:
            conn.close()
        return True, ""
    except Exception as exc:
        return False, str(exc)


def build_download_url(file_path):
    base = BACKUP_DOWNLOAD_BASE_URL.rstrip("/")
    if not base or not file_path:
        return ""
    try:
        rel = os.path.relpath(file_path, BACKUP_ROOT)
    except Exception:
        rel = os.path.basename(file_path)
    if rel.startswith(".."):
        rel = os.path.basename(file_path)
    rel = rel.replace("\\", "/")
    return f"{base}/{rel.lstrip('/')}"


def event_row_to_record(row):
    payload = parse_payload(row.get("payload"))
    record = dict(row)
    record["payload"] = payload
    return record


def event_row_to_summary(row):
    payload = parse_payload(row.get("payload"))
    return {
        "event_time": row.get("event_time") or "",
        "type": row.get("type") or "",
        "status": row.get("status") or "",
        "task_id": row.get("task_id") or "",
        "message": payload.get("message") or "",
        "file": payload.get("file") or payload.get("backup_file") or "",
        "size": payload.get("size") or payload.get("tar_size") or payload.get("file_size"),
        "total": payload.get("total"),
        "success_count": payload.get("success_count") or payload.get("ok"),
        "failed": payload.get("failed"),
        "cost_seconds": payload.get("cost_seconds") or payload.get("cost"),
        "stage": payload.get("stage") or "",
        "progress": payload.get("progress"),
        "target": payload.get("target") or {},
        "executor": row.get("executor") or "",
        "mysql_version": payload.get("mysql_version") or "",
        "db_instance_id": row.get("db_instance_id"),
    }


def pick_latest_time(summary):
    times = []
    for key in ("latest_backup", "latest_verify", "latest_restore"):
        value = (summary.get(key) or {}).get("event_time") or ""
        if value:
            times.append(value)
    return max(times) if times else ""


def load_events(backup_id="", task_id="", event_type="", status="", start_time="", end_time="", limit=200):
    where = []
    params = []
    if backup_id:
        where.append("backup_id=%s")
        params.append(backup_id)
    if task_id:
        where.append("task_id=%s")
        params.append(task_id)
    if event_type:
        types = [t.strip() for t in str(event_type).split(",") if t.strip()]
        if len(types) == 1:
            where.append("type=%s")
            params.append(types[0])
        elif types:
            placeholders = ", ".join(["%s"] * len(types))
            where.append(f"type IN ({placeholders})")
            params.extend(types)
    if status:
        statuses = [s.strip() for s in str(status).split(",") if s.strip()]
        if len(statuses) == 1:
            where.append("status=%s")
            params.append(statuses[0])
        elif statuses:
            placeholders = ", ".join(["%s"] * len(statuses))
            where.append(f"status IN ({placeholders})")
            params.extend(statuses)
    if start_time:
        where.append("event_time >= %s")
        params.append(start_time)
    if end_time:
        where.append("event_time <= %s")
        params.append(end_time)

    sql = (
        "SELECT event_time, type, status, backup_id, task_id, db_instance_id, executor, payload "
        "FROM backup_event"
    )
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY event_time DESC"
    if limit and int(limit) > 0:
        sql += " LIMIT %s"
        params.append(int(limit))
    return db_fetch_rows(sql, params)


def load_latest_files(backup_ids):
    if not backup_ids:
        return {}
    uniq_ids = [x for x in sorted(set(backup_ids)) if x]
    if not uniq_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(uniq_ids))
    sql = (
        "SELECT backup_id, file_path, file_name, size_bytes, mysql_version, "
        "created_at, last_seen_at, db_instance_id "
        "FROM backup_file "
        f"WHERE is_deleted=0 AND backup_id IN ({placeholders}) "
        "ORDER BY created_at DESC"
    )
    rows = db_fetch_rows(sql, uniq_ids)
    latest = {}
    for row in rows:
        backup_id = row.get("backup_id") or ""
        if backup_id and backup_id not in latest:
            row["download_url"] = build_download_url(row.get("file_path") or "")
            latest[backup_id] = row
    return latest


def load_db_instance_map():
    try:
        rows = db_fetch_rows(
            "SELECT di.id, di.name, di.env, di.mysql_version, di.backup_id, di.biz_line_id, "
            "bl.name AS biz_line_name "
            "FROM db_instance di "
            "LEFT JOIN biz_line bl ON di.biz_line_id = bl.id"
        )
    except Exception:
        return {}
    mapping = {}
    for row in rows:
        try:
            key = int(row.get("id"))
        except Exception:
            continue
        mapping[key] = row
    return mapping


def load_backup_id_map():
    try:
        rows = db_fetch_rows("SELECT backup_id, id FROM db_instance WHERE backup_id<>''")
    except Exception:
        return {}
    mapping = {}
    for row in rows:
        backup_id = row.get("backup_id") or ""
        if not backup_id:
            continue
        mapping[backup_id] = row.get("id")
    return mapping


def pick_db_instance_id(summary, backup_id_map=None):
    for key in ("latest_backup", "latest_verify", "latest_restore"):
        block = summary.get(key) or {}
        value = block.get("db_instance_id")
        if value is not None:
            return value
    latest_file = summary.get("latest_file") or {}
    if latest_file.get("db_instance_id") is not None:
        return latest_file.get("db_instance_id")
    if backup_id_map:
        backup_id = summary.get("backup_id") or ""
        if backup_id:
            return backup_id_map.get(backup_id)
    return None


def resolve_env(summary, instance_map, backup_id_map=None):
    db_instance_id = pick_db_instance_id(summary, backup_id_map)
    if db_instance_id is None:
        return ""
    info = instance_map.get(db_instance_id)
    if isinstance(info, dict):
        return info.get("env") or info.get("biz_line_name") or info.get("name") or str(db_instance_id)
    return str(db_instance_id)


def resolve_mysql_version(summary, instance_map, backup_id_map=None):
    for key in ("latest_backup", "latest_verify", "latest_restore"):
        block = summary.get(key) or {}
        value = block.get("mysql_version") or ""
        if value:
            return value
    latest_file = summary.get("latest_file") or {}
    value = latest_file.get("mysql_version") or ""
    if value:
        return value
    db_instance_id = pick_db_instance_id(summary, backup_id_map)
    info = instance_map.get(db_instance_id) if db_instance_id is not None else None
    if isinstance(info, dict):
        return info.get("mysql_version") or ""
    return ""


def build_backup_summaries(events_rows):
    summaries = {}
    for row in events_rows:
        backup_id = row.get("backup_id") or ""
        if not backup_id:
            continue
        summary = summaries.setdefault(backup_id, {"backup_id": backup_id})
        event_type = str(row.get("type") or "").lower()
        if event_type == "backup" and "latest_backup" not in summary:
            summary["latest_backup"] = event_row_to_summary(row)
        elif event_type in {"verify", "check"} and "latest_verify" not in summary:
            summary["latest_verify"] = event_row_to_summary(row)
        elif event_type == "restore" and "latest_restore" not in summary:
            summary["latest_restore"] = event_row_to_summary(row)
    return summaries


def load_status_maps_from_db(backup_ids):
    backup_map = {}
    verify_map = {}
    restore_map = {}
    if not backup_ids:
        return backup_map, verify_map, restore_map
    uniq_ids = [x for x in sorted(set(backup_ids)) if x]
    if not uniq_ids:
        return backup_map, verify_map, restore_map
    placeholders = ", ".join(["%s"] * len(uniq_ids))
    sql = (
        "SELECT event_time, type, status, backup_id, task_id, payload "
        "FROM backup_event "
        f"WHERE backup_id IN ({placeholders}) "
        "ORDER BY event_time DESC"
    )
    rows = db_fetch_rows(sql, uniq_ids)
    for row in rows:
        backup_id = row.get("backup_id") or ""
        if not backup_id:
            continue
        event_type = str(row.get("type") or "").lower()
        if event_type == "backup" and backup_id not in backup_map:
            payload = parse_payload(row.get("payload"))
            backup_map[backup_id] = {
                "status": row.get("status") or "",
                "time": row.get("event_time") or "",
                "size": payload.get("size") or payload.get("tar_size") or payload.get("file_size"),
                "file": payload.get("file") or payload.get("backup_file") or "",
                "message": payload.get("message") or "",
            }
        elif event_type in {"verify", "check"} and backup_id not in verify_map:
            payload = parse_payload(row.get("payload"))
            verify_map[backup_id] = {
                "status": row.get("status") or "",
                "time": row.get("event_time") or "",
                "task_id": row.get("task_id") or "",
                "total": payload.get("total"),
                "success_count": payload.get("success_count") or payload.get("ok"),
                "failed": payload.get("failed"),
                "cost_seconds": payload.get("cost_seconds") or payload.get("cost"),
                "message": payload.get("message") or "",
            }
        elif event_type == "restore" and backup_id not in restore_map:
            payload = parse_payload(row.get("payload"))
            restore_map[backup_id] = {
                "status": row.get("status") or "",
                "time": row.get("event_time") or "",
                "task_id": row.get("task_id") or "",
                "message": payload.get("message") or "",
                "progress": payload.get("progress"),
                "stage": payload.get("stage") or "",
            }
    return backup_map, verify_map, restore_map


def ensure_trailing_slash(url):
    if not url:
        return ""
    return url if url.endswith("/") else url + "/"


def build_rel_path(*parts):
    cleaned = [str(p).strip("/") for p in parts if p]
    return "/".join([p for p in cleaned if p])


def parse_list_datetime(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%d-%b-%Y %H:%M")
    except Exception:
        return None


def parse_size_bytes(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        try:
            return int(text)
        except Exception:
            return None
    match = re.match(r"^([\d\.]+)\s*([KMGTP]?)(B)?$", text, re.IGNORECASE)
    if not match:
        return None
    num = float(match.group(1))
    unit = match.group(2).upper()
    scale = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}.get(unit, 1)
    return int(num * scale)


def is_log_file(name):
    return str(name or "").lower().endswith(".log")


def is_tar_file(name):
    lower = str(name or "").lower()
    return (
        lower.endswith(".tar")
        or lower.endswith(".tar.gz")
        or lower.endswith(".tgz")
        or lower.endswith(".tar.bz2")
        or lower.endswith(".tar.xz")
    )


async def fetch_directory_entries(base_url, path):
    full_target = urljoin(base_url, path.lstrip('/'))
    async with httpx.AsyncClient(follow_redirects=True) as client:
        resp = await client.get(full_target, timeout=10.0)
    soup = BeautifulSoup(resp.text, "html.parser")
    entries = []
    container = soup.find("pre")
    content = container.get_text() if container else ""
    for line in content.splitlines():
        line = line.strip()
        if not line or "Parent Directory" in line or line.startswith("../"):
            continue
        match = re.search(r'^(.*?)\s+(\d{2}-\w{3}-\d{4}\s+\d{2}:\d{2})\s+([\d\w\.-]+)', line)
        if match:
            name = match.group(1).strip()
            size_str = match.group(3)
            entries.append({
                "name": name,
                "is_dir": name.endswith('/'),
                "date": match.group(2),
                "size": size_str,
            })
    return entries


def pick_latest_entry(entries):
    if not entries:
        return None
    def sort_key(item):
        return (
            parse_list_datetime(item.get("date")) or datetime.min,
            item.get("name") or "",
        )
    return sorted(entries, key=sort_key, reverse=True)[0]


def build_file_info(base_url, rel_dir, entry):
    if not entry:
        return None
    rel_path = build_rel_path(rel_dir, entry.get("name") or "")
    url = urljoin(ensure_trailing_slash(base_url), rel_path)
    return {
        "name": entry.get("name") or "",
        "date": entry.get("date") or "",
        "size": entry.get("size") or "",
        "size_bytes": parse_size_bytes(entry.get("size")),
        "url": url,
    }


async def build_asset_record(base_url, rel_dir, entries, status_maps):
    tar_entries = [e for e in entries if not e.get("is_dir") and is_tar_file(e.get("name"))]
    log_entries = [e for e in entries if not e.get("is_dir") and is_log_file(e.get("name"))]
    tar_entry = pick_latest_entry(tar_entries)
    log_entry = pick_latest_entry(log_entries)
    backup_id = rel_dir.strip("/").split("/")[-1] if rel_dir else ""
    backup_status_map, verify_status_map, restore_status_map = status_maps
    status = {
        "backup": backup_status_map.get(backup_id),
        "verify": verify_status_map.get(backup_id),
        "restore": restore_status_map.get(backup_id),
    }
    return {
        "backup_id": backup_id,
        "path": rel_dir,
        "tar": build_file_info(base_url, rel_dir, tar_entry),
        "log": build_file_info(base_url, rel_dir, log_entry),
        "status": status,
    }


def task_row_to_status(row):
    if not isinstance(row, dict):
        return None
    payload = parse_payload(row.get("payload"))
    return {
        "task_id": row.get("task_id") or "",
        "type": row.get("type") or "",
        "backup_id": row.get("backup_id") or "",
        "status": row.get("status") or "unknown",
        "message": payload.get("message") or "",
        "start_time": payload.get("start_time") or row.get("event_time") or "",
        "end_time": payload.get("end_time") or "",
    }


def resolve_db_instance_id(backup_id):
    if not backup_id:
        return None
    try:
        rows = db_fetch_rows(
            "SELECT id FROM db_instance WHERE backup_id=%s LIMIT 1",
            (backup_id,),
        )
    except Exception:
        return None
    if not rows:
        return None
    return rows[0].get("id")


def resolve_executor_for_instance(db_instance_id):
    if db_instance_id is None or db_instance_id == "":
        return ""
    try:
        rows = db_fetch_rows(
            "SELECT s.executor "
            "FROM db_instance d "
            "JOIN storage_node s ON d.storage_node_id = s.id "
            "WHERE d.id=%s LIMIT 1",
            (db_instance_id,),
        )
    except Exception:
        return ""
    if not rows:
        return ""
    return rows[0].get("executor") or ""


def resolve_executor_for_backup(backup_id):
    if not backup_id:
        return ""
    try:
        rows = db_fetch_rows(
            "SELECT s.executor "
            "FROM db_instance d "
            "JOIN storage_node s ON d.storage_node_id = s.id "
            "WHERE d.backup_id=%s LIMIT 1",
            (backup_id,),
        )
    except Exception:
        return ""
    if not rows:
        return ""
    return rows[0].get("executor") or ""


def create_task_event(task_type, payload):
    task_id = str(uuid.uuid4())
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    backup_id = ""
    executor = ""
    message = ""
    db_instance_id = None
    mysql_version = ""
    if isinstance(payload, dict):
        backup_id = payload.get("backup_id") or ""
        executor = payload.get("executor") or ""
        message = payload.get("message") or ""
        db_instance_id = safe_int(payload.get("db_instance_id"))
        mysql_version = payload.get("mysql_version") or ""
    if db_instance_id is None and backup_id:
        db_instance_id = resolve_db_instance_id(backup_id)
    if not executor and db_instance_id is not None:
        executor = resolve_executor_for_instance(db_instance_id)
    if not executor and backup_id:
        executor = resolve_executor_for_backup(backup_id)
    if not executor:
        executor = DEFAULT_EXECUTOR or "backend"
    event = {
        "time": now,
        "task_id": task_id,
        "type": task_type,
        "backup_id": backup_id,
        "executor": executor,
        "status": "queued",
        "message": message,
    }
    if isinstance(payload, dict):
        if payload.get("backup_file") or payload.get("file"):
            event["backup_file"] = payload.get("backup_file") or payload.get("file")
        for key in [
            "method",
            "mode",
            "bind_host",
            "port",
            "container_name",
            "keep_container",
            "keep_workdir",
            "work_base",
            "target",
        ]:
            if key in payload:
                event[key] = payload.get(key)
    if db_instance_id is not None:
        event["db_instance_id"] = db_instance_id
    if mysql_version:
        event["mysql_version"] = mysql_version
    db_store.insert_event(event, db_instance_id=db_instance_id)
    return task_id


def load_latest_task_row(task_id):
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


def load_latest_running_task_row(task_id):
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

def compute_total_storage_gb():
    try:
        rows = db_fetch_rows(
            "SELECT SUM(f.size_bytes) AS total_bytes "
            "FROM backup_file f "
            "JOIN ("
            "  SELECT backup_id, MAX(id) AS max_id "
            "  FROM backup_file "
            "  WHERE is_deleted=0 "
            "  GROUP BY backup_id"
            ") latest ON f.id = latest.max_id"
        )
    except Exception:
        return None
    if not rows:
        return None
    total_bytes = rows[0].get("total_bytes")
    if total_bytes is None:
        return None
    try:
        return round(float(total_bytes) / (1024 ** 3), 2)
    except Exception:
        return None


def load_daily_backup_storage(days=14):
    try:
        days_int = int(days)
    except Exception:
        days_int = 14
    if days_int <= 0:
        days_int = 14
    days_int = min(days_int, 365)
    start_date = datetime.now() - timedelta(days=days_int - 1)
    start_time = start_date.strftime("%Y-%m-%d 00:00:00")
    sql = (
        "SELECT DATE(f.created_at) AS day, f.backup_id, f.size_bytes "
        "FROM backup_file f "
        "JOIN ("
        "  SELECT backup_id, DATE(created_at) AS day, MAX(id) AS max_id "
        "  FROM backup_file "
        "  WHERE is_deleted=0 AND created_at >= %s "
        "  GROUP BY backup_id, DATE(created_at)"
        ") latest ON f.id = latest.max_id "
        "ORDER BY day ASC"
    )
    rows = db_fetch_rows(sql, (start_time,))
    items = []
    for row in rows:
        day_value = row.get("day")
        if hasattr(day_value, "strftime"):
            day_str = day_value.strftime("%Y-%m-%d")
        else:
            day_str = str(day_value)[:10]
        items.append(
            {
                "day": day_str,
                "backup_id": row.get("backup_id") or "",
                "size_bytes": int(row.get("size_bytes") or 0),
            }
        )
    return items


def load_all_data():
    dashboard = load_dashboard_from_db()
    total_storage_gb = compute_total_storage_gb()
    if total_storage_gb is not None:
        dashboard["total_storage_gb"] = total_storage_gb
    groups = build_groups_from_db()
    storage_nodes = load_storage_nodes_from_db()
    return normalize_data({"dashboard": dashboard, "groups": groups, "storage_nodes": storage_nodes})


@app.post("/api/save")
async def save_data(payload: dict = Body(...)):
    has_storage_nodes = isinstance(payload, dict) and "storage_nodes" in payload
    payload = normalize_data(payload)
    if isinstance(payload.get("dashboard"), dict):
        payload["dashboard"].pop("daily_backup", None)
        payload["dashboard"].pop("daily_backup_raw", None)
        payload["dashboard"].pop("backup_status_status", None)
    groups = normalize_groups_payload(payload)
    storage_nodes = normalize_storage_nodes_payload(payload) if has_storage_nodes else None
    validate_backup_ids_unique(groups)
    try:
        save_config_to_db({"dashboard": payload.get("dashboard", {})})
        if storage_nodes is not None:
            save_storage_nodes_to_db(storage_nodes)
        save_groups_to_db(groups)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return load_all_data()


@app.get("/api/config")
async def get_config():
    return load_all_data()


@app.get("/api/db_status")
async def get_db_status():
    ok, error = check_db_connection()
    return {
        "ok": ok,
        "error": error,
        "db": {
            "host": os.getenv("DB_HOST", "").strip(),
            "port": int(os.getenv("DB_PORT", "3306")),
            "name": os.getenv("DB_NAME", "").strip(),
            "user": os.getenv("DB_USER", "").strip(),
        },
    }


@app.get("/api/backups")
async def list_backups(limit: int = 200):
    limit = max(1, min(int(limit), 500))
    event_limit = max(limit * 5, 200)
    if DB_EVENT_QUERY_LIMIT > 0:
        event_limit = min(event_limit, DB_EVENT_QUERY_LIMIT)
    rows = load_events(limit=event_limit)
    summaries = build_backup_summaries(rows)
    latest_files = load_latest_files(list(summaries.keys()))
    for backup_id, file_row in latest_files.items():
        summaries[backup_id]["latest_file"] = file_row
    items = list(summaries.values())
    instance_map = load_db_instance_map()
    backup_id_map = load_backup_id_map()
    for summary in items:
        summary["env"] = resolve_env(summary, instance_map, backup_id_map)
        summary["mysql_version"] = resolve_mysql_version(summary, instance_map, backup_id_map)
    items.sort(key=pick_latest_time, reverse=True)
    return {"items": items[:limit]}


@app.get("/api/backups/{backup_id}")
async def get_backup(backup_id: str):
    rows = load_events(backup_id=backup_id, limit=500)
    summaries = build_backup_summaries(rows)
    summary = summaries.get(backup_id, {"backup_id": backup_id})
    latest_files = load_latest_files([backup_id])
    if backup_id in latest_files:
        summary["latest_file"] = latest_files[backup_id]
    instance_map = load_db_instance_map()
    summary["env"] = resolve_env(summary, instance_map)
    summary["mysql_version"] = resolve_mysql_version(summary, instance_map)
    return summary


@app.get("/api/backups/{backup_id}/files")
async def get_backup_files(backup_id: str, limit: int = 200, include_deleted: bool = False):
    params = [backup_id]
    sql = (
        "SELECT backup_id, file_path, file_name, size_bytes, mysql_version, "
        "created_at, last_seen_at, is_deleted, deleted_at, delete_reason, db_instance_id "
        "FROM backup_file WHERE backup_id=%s"
    )
    if not include_deleted:
        sql += " AND is_deleted=0"
    sql += " ORDER BY created_at DESC"
    if limit and int(limit) > 0:
        sql += " LIMIT %s"
        params.append(int(limit))
    rows = db_fetch_rows(sql, params)
    for row in rows:
        row["download_url"] = build_download_url(row.get("file_path") or "")
    return {"items": rows}


@app.get("/api/backups/{backup_id}/events")
async def get_backup_events(backup_id: str, limit: int = 200):
    rows = load_events(backup_id=backup_id, limit=limit)
    return {"items": [event_row_to_record(row) for row in rows]}


@app.get("/api/events")
async def get_events(
    backup_id: str = "",
    task_id: str = "",
    event_type: str = "",
    status: str = "",
    start_time: str = "",
    end_time: str = "",
    limit: int = 200,
):
    rows = load_events(
        backup_id=backup_id,
        task_id=task_id,
        event_type=event_type,
        status=status,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
    )
    return {"items": [event_row_to_record(row) for row in rows]}


@app.get("/api/backup_storage_daily")
async def get_backup_storage_daily(days: int = 14):
    return {"items": load_daily_backup_storage(days)}


@app.post("/api/tasks/verify")
async def create_verify_task(payload: dict = Body(...)):
    raise HTTPException(
        status_code=410,
        detail="verify task is disabled; status is sourced from verify events",
    )


@app.post("/api/tasks/restore")
async def create_restore_task(payload: dict = Body(...)):
    backup_id = payload.get("backup_id")
    mode = payload.get("mode")
    if not backup_id:
        raise HTTPException(status_code=400, detail="backup_id is required")
    if mode not in {"test", "overwrite"}:
        raise HTTPException(status_code=400, detail="mode must be test or overwrite")
    task_id = create_task_event("restore", payload)
    return {"task_id": task_id}


@app.post("/api/tasks/{task_id}/cancel")
async def cancel_task(task_id: str, payload: dict = Body(None)):
    payload = payload or {}
    row = load_latest_task_row(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="task not found")
    status = str(row.get("status") or "").lower()
    if status in {"success", "failed", "canceled", "timeout"}:
        return {"task_id": task_id, "status": status, "message": "task already finished"}
    if status == "cancel_requested":
        return {"task_id": task_id, "status": "cancel_requested"}
    message = payload.get("message") or "cancel requested"
    reason = payload.get("reason") or ""
    cancel_by = payload.get("cancel_by") or "ui"
    running_row = load_latest_running_task_row(task_id)
    latest_payload = row.get("payload") or {}
    running_payload = running_row.get("payload") or {}

    def pick_payload_value(key):
        value = running_payload.get(key)
        if value is not None and value != "":
            return value
        value = latest_payload.get(key)
        if value is not None and value != "":
            return value
        return None
    event = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "task_id": task_id,
        "type": row.get("type") or "",
        "backup_id": row.get("backup_id") or "",
        "executor": row.get("executor") or DEFAULT_EXECUTOR or "backend",
        "status": "cancel_requested",
        "message": message,
        "cancel_reason": reason,
        "cancel_by": cancel_by,
        "force": True,
    }
    for key in [
        "stage",
        "progress",
        "log_tail",
        "log_file",
        "heartbeat_time",
        "workdir",
        "container",
        "target",
        "backup_file",
        "file",
    ]:
        value = pick_payload_value(key)
        if value is not None:
            event[key] = value
    db_instance_id = row.get("db_instance_id")
    if db_instance_id is not None and db_instance_id != "":
        event["db_instance_id"] = db_instance_id
    db_store.insert_event(event, db_instance_id=db_instance_id)
    return {"task_id": task_id, "status": "cancel_requested"}


@app.get("/api/tasks/{task_id}")
async def get_task_status(task_id: str):
    rows = db_fetch_rows(
        "SELECT event_time, type, status, backup_id, task_id, payload "
        "FROM backup_event WHERE task_id=%s "
        "ORDER BY event_time DESC LIMIT 1",
        (task_id,),
    )
    if not rows:
        return {"task_id": task_id, "status": "not_found", "message": "no task event", "start_time": "", "end_time": ""}
    status = task_row_to_status(rows[0])
    if not status:
        return {"task_id": task_id, "status": "not_found", "message": "no task event", "start_time": "", "end_time": ""}
    return status


@app.get("/api/assets")
async def get_assets(url: str, path: str = ""):
    if not url:
        raise HTTPException(status_code=400, detail="url is required")
    base_url = ensure_trailing_slash(url)
    rel_path = path.lstrip("/")

    try:
        entries = await fetch_directory_entries(base_url, rel_path)
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))

    dir_entries = [e for e in entries if e.get("is_dir")]
    assets = []

    if dir_entries:
        backup_ids = []
        for entry in dir_entries:
            dir_name = str(entry.get("name") or "").strip("/")
            if dir_name:
                backup_ids.append(dir_name)
        status_maps = load_status_maps_from_db(backup_ids)
        for entry in dir_entries:
            dir_name = str(entry.get("name") or "").strip("/")
            if not dir_name:
                continue
            sub_dir = build_rel_path(rel_path, dir_name)
            if sub_dir and not sub_dir.endswith("/"):
                sub_dir = sub_dir + "/"
            try:
                sub_entries = await fetch_directory_entries(base_url, sub_dir)
            except Exception:
                sub_entries = []
            assets.append(await build_asset_record(base_url, sub_dir, sub_entries, status_maps))
    else:
        rel_dir = rel_path
        if rel_dir and not rel_dir.endswith("/"):
            rel_dir = rel_dir + "/"
        backup_id = rel_dir.strip("/").split("/")[-1] if rel_dir else ""
        status_maps = load_status_maps_from_db([backup_id] if backup_id else [])
        assets.append(await build_asset_record(base_url, rel_dir, entries, status_maps))

    return {
        "assets": assets,
        "path": rel_path,
        "source": base_url,
    }


@app.get("/api/list")
async def list_path(url: str, path: str = ""):
    full_target = urljoin(url, path.lstrip('/'))
    try:
        async with httpx.AsyncClient(follow_redirects=True) as client:
            resp = await client.get(full_target, timeout=10.0)
        soup = BeautifulSoup(resp.text, "html.parser")
        entries = []
        container = soup.find("pre")
        content = container.get_text() if container else ""
        for line in content.splitlines():
            line = line.strip()
            if not line or "Parent Directory" in line or line.startswith("../"): continue
            # 适配 Apache/Nginx 索引列表的正则
            match = re.search(r'^(.*?)\s+(\d{2}-\w{3}-\d{4}\s+\d{2}:\d{2})\s+([\d\w\.-]+)', line)
            if match:
                name = match.group(1).strip()
                size_str = match.group(3)
                entries.append({
                    "name": name, 
                    "is_dir": name.endswith('/'), 
                    "date": match.group(2), 
                    "size": size_str
                })
        return {"entries": entries}
    except Exception as e:
        return {"entries": [], "error": str(e)}

# --- 核心逻辑：打包任务 ---
async def background_zip_logic(task_id, input_urls):
    try:
        task_path = os.path.join(TEMP_DIR, task_id)
        os.makedirs(task_path, exist_ok=True)
        
        all_final_urls = []
        async with httpx.AsyncClient(follow_redirects=True) as client:
            # 1. 解析所有 URL（处理文件夹递归）
            tasks_status[task_id]["status"] = "解析资源结构..."
            for u in input_urls:
                if u.endswith('/'):
                    # 如果是目录，解析基准 URL 和相对路径
                    # 假设 URL 格式为 http://ip:port/path/to/dir/
                    base_url = '/'.join(u.split('/')[:3]) + '/'
                    rel_path = '/' + '/'.join(u.split('/')[3:])
                    dir_files = await get_all_file_urls(client, base_url, rel_path)
                    all_final_urls.extend(dir_files)
                else:
                    all_final_urls.append(u)
            
            if not all_final_urls:
                raise Exception("未找到可下载的文件")

            # 2. 下载文件
            local_files = []
            total = len(all_final_urls)
            for i, url in enumerate(all_final_urls):
                tasks_status[task_id]["status"] = f"正在下载 ({i+1}/{total})"
                # 保持目录结构或简化文件名
                fname = unquote(url.split("/")[-1])
                l_file = os.path.join(task_path, f"{i}_{fname}")
                
                async with client.stream("GET", url, timeout=None) as resp:
                    if resp.status_code == 200:
                        with open(l_file, "wb") as f:
                            async for chunk in resp.aiter_bytes(): f.write(chunk)
                        local_files.append((l_file, fname))
                
                tasks_status[task_id]["percent"] = int(((i + 1) / total) * 70) # 下载占70%

            # 3. 压缩
            tasks_status[task_id]["status"] = "正在封包中..."
            zip_name = f"bundle_{task_id[:8]}.zip"
            zip_path = os.path.join(EXPORT_DIR, zip_name)
            
            import zipfile
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for i, (f_path, original_name) in enumerate(local_files):
                    zf.write(f_path, original_name)
                    tasks_status[task_id]["percent"] = 70 + int(((i + 1) / len(local_files)) * 29)

        # 4. 完成
        shutil.rmtree(task_path, ignore_errors=True)
        tasks_status[task_id].update({"percent": 100, "status": "completed", "file": zip_name})
    except Exception as e:
        tasks_status[task_id].update({"status": "failed", "error": str(e)})

@app.post("/api/batch_zip_task")
async def create_task(payload: dict = Body(...)):
    urls = payload.get("urls", [])
    if not urls: raise HTTPException(status_code=400, detail="No URLs provided")
    
    task_id = str(uuid.uuid4())
    tasks_status[task_id] = {"percent": 0, "status": "preparing", "file": ""}
    asyncio.create_task(background_zip_logic(task_id, urls))
    return {"taskId": task_id}

@app.get("/api/zip_status/{task_id}")
async def get_status(task_id: str):
    if task_id not in tasks_status: return {"status": "not_found"}
    return tasks_status[task_id]

@app.get("/api/view")
async def view_file(file_url: str):
    try:
        async with httpx.AsyncClient() as client:
            # 预览只取前 128KB 避免内存崩溃
            resp = await client.get(file_url, headers={"Range": "bytes=0-131072"}, timeout=5.0)
            return PlainTextResponse(resp.text)
    except:
        return PlainTextResponse("无法读取文件内容")

@app.get("/api/proxy_download")
async def proxy_download(file_url: str):
    async def stream_generator():
        async with httpx.AsyncClient() as client:
            async with client.stream("GET", file_url, timeout=None) as resp:
                async for chunk in resp.aiter_bytes(): yield chunk
    
    filename = unquote(file_url.split('/')[-1])
    return StreamingResponse(
        stream_generator(), 
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8002)
