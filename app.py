import json, os, asyncio, httpx, re, shutil, uuid, time
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, Body, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote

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
CONFIG_FILE = "endpoints.json"
TEMP_DIR = "temp_downloads"
EXPORT_DIR = "exports"

# JSONL status source (URL or local file)
BACKUP_STATUS_URL = os.getenv("BACKUP_STATUS_URL", "")
BACKUP_STATUS_FILE = os.getenv("BACKUP_STATUS_FILE", "")
BACKUP_STATUS_TIMEOUT = int(os.getenv("BACKUP_STATUS_TIMEOUT", "6"))
BACKUP_STATUS_MAX_ITEMS = int(os.getenv("BACKUP_STATUS_MAX_ITEMS", "200"))
BACKUP_STATUS_ENV = os.getenv("BACKUP_STATUS_ENV", "")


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
        data["groups"] = [{"name": "????", "nodes": []}]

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


    backup_status = dashboard.get("backup_status")
    if not isinstance(backup_status, dict):
        backup_status = {}

    backup_status_sources = dashboard.get("backup_status_sources")
    if not isinstance(backup_status_sources, list):
        backup_status_sources = [backup_status]

    normalized_sources = []
    for source in backup_status_sources:
        if isinstance(source, dict):
            normalized_sources.append(normalize_backup_status_source(source))
    if not normalized_sources:
        normalized_sources = [normalize_backup_status_source(backup_status)]

    dashboard["backup_status_sources"] = normalized_sources
    dashboard["backup_status"] = normalize_backup_status_source(normalized_sources[0]) if normalized_sources else normalize_backup_status_source({})

    return data


def safe_int(value):
    try:
        return int(value)
    except Exception:
        return None


def format_size(num_bytes):
    try:
        num = int(num_bytes)
    except Exception:
        num = 0
    gb = num / (1024 ** 3)
    if gb >= 1:
        return f"{gb:.2f} GB"
    mb = num / (1024 ** 2)
    return f"{mb:.2f} MB"


def to_slot(ts_str):
    if not ts_str:
        return ""
    try:
        return datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").strftime("%H:%M")
    except Exception:
        pass
    return ts_str[11:16] if len(ts_str) >= 16 else ""


def record_to_daily_item(record, default_env):
    if not isinstance(record, dict):
        return None
    record_type = str(record.get("type") or "backup").lower()
    env = record.get("env") or default_env or ""
    biz = record.get("biz") or record.get("name") or "unknown"
    ts = record.get("last_backup_time") or record.get("time") or record.get("timestamp") or ""
    slot = to_slot(ts)

    if record_type in {"verify", "check"}:
        success = bool(record.get("success"))
        total = safe_int(record.get("total"))
        ok = safe_int(record.get("success_count") or record.get("ok"))
        failed = safe_int(record.get("failed"))
        lines = [f"??: {biz}"]
        if total is not None:
            ok_disp = ok if ok is not None else 0
            fail_disp = failed if failed is not None else 0
            lines.append(f"??: {total} | ??: {ok_disp} | ??: {fail_disp}")
        cost = record.get("cost")
        if cost is not None:
            lines.append(f"??: {cost}s")
        if ts:
            lines.append(f"??: {ts}")
        item = {
            "type": "verify",
            "env": env,
            "time": slot,
            "title": "????" if success else "????",
            "lines": lines,
            "biz": biz,
        }
        if failed is not None:
            item["failed"] = failed
        return item

    success = bool(record.get("success"))
    size = record.get("tar_size")
    lines = [
        f"??: {biz}",
        f"??: {'??' if success else '??'}",
    ]
    if size is not None:
        lines.append(f"????: {format_size(size)}")
    download_url = record.get("download_url")
    if download_url:
        lines.append(f"????: {download_url}")
    if ts:
        lines.append(f"??: {ts}")
    item = {
        "type": "backup",
        "env": env,
        "time": slot,
        "title": f"??????: {biz}" if success else f"??????: {biz}",
        "lines": lines,
        "biz": biz,
        "success": success,
    }
    if size is not None:
        item["tar_size"] = size
    if not success:
        item["failed"] = 1
    return item


def normalize_backup_status_source(source):
    config = {
        "url": BACKUP_STATUS_URL,
        "file": BACKUP_STATUS_FILE,
        "env": BACKUP_STATUS_ENV,
        "max_items": BACKUP_STATUS_MAX_ITEMS,
        "timeout": BACKUP_STATUS_TIMEOUT,
    }
    if isinstance(source, dict):
        for key in ["url", "file", "env", "max_items", "timeout"]:
            if key in source:
                config[key] = source.get(key)
    max_items = safe_int(config.get("max_items"))
    if max_items is None:
        max_items = BACKUP_STATUS_MAX_ITEMS
    config["max_items"] = max_items
    timeout = safe_int(config.get("timeout"))
    if timeout is None:
        timeout = BACKUP_STATUS_TIMEOUT
    config["timeout"] = timeout
    return config


def get_backup_status_sources(data):
    sources = []
    if isinstance(data, dict):
        dashboard = data.get("dashboard")
        if isinstance(dashboard, dict):
            raw_sources = dashboard.get("backup_status_sources")
            if isinstance(raw_sources, list):
                for item in raw_sources:
                    if isinstance(item, dict):
                        sources.append(normalize_backup_status_source(item))
            if not sources:
                backup_status = dashboard.get("backup_status")
                if isinstance(backup_status, dict):
                    sources.append(normalize_backup_status_source(backup_status))
    if not sources:
        sources.append(normalize_backup_status_source({}))
    return sources


def parse_backup_status_jsonl(text, default_env, max_items):
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except Exception:
            continue
        item = record_to_daily_item(record, default_env)
        if item:
            items.append(item)
    if max_items > 0 and len(items) > max_items:
        items = items[-max_items:]
    return items


async def load_backup_status_text(url, file_path, timeout):
    if url:
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, timeout=timeout)
            if resp.status_code == 200:
                return resp.text, "", "url"
            return "", f"HTTP {resp.status_code}", "url"
        except Exception as e:
            return "", str(e), "url"

    if file_path:
        try:
            return Path(file_path).read_text(encoding="utf-8", errors="ignore"), "", "file"
        except Exception as e:
            return "", str(e), "file"

    return "", "", ""


async def load_daily_backup_items(sources):
    if not isinstance(sources, list):
        return [], {"status": "unset", "message": "未配置数据源", "sources": []}

    items = []
    statuses = []
    for idx, source in enumerate(sources):
        if not isinstance(source, dict):
            continue
        config = normalize_backup_status_source(source)
        url = (config.get("url") or "").strip()
        file_path = (config.get("file") or "").strip()
        if not url and not file_path:
            continue

        text, error, source_type = await load_backup_status_text(
            url,
            file_path,
            config.get("timeout", BACKUP_STATUS_TIMEOUT)
        )
        source_label = "URL" if source_type == "url" else "文件" if source_type == "file" else "数据源"
        if error:
            statuses.append({
                "status": "error",
                "message": f"{source_label}读取失败: {error}",
                "source": source_type,
                "index": idx,
            })
            continue
        if not text:
            statuses.append({
                "status": "empty",
                "message": f"{source_label}为空",
                "source": source_type,
                "index": idx,
            })
            continue

        batch = parse_backup_status_jsonl(
            text,
            config.get("env", ""),
            config.get("max_items", BACKUP_STATUS_MAX_ITEMS)
        )
        if not batch:
            statuses.append({
                "status": "empty",
                "message": f"{source_label}无有效记录",
                "source": source_type,
                "index": idx,
            })
            continue
        items.extend(batch)
        statuses.append({
            "status": "ok",
            "message": f"{source_label}读取 {len(batch)} 条",
            "source": source_type,
            "index": idx,
        })

    if not statuses:
        return [], {"status": "unset", "message": "未配置数据源", "sources": []}

    ok_count = sum(1 for s in statuses if s.get("status") == "ok")
    total = len(statuses)
    if ok_count == total:
        overall_status = "ok"
        message = f"{ok_count}/{total} 数据源读取成功"
    elif ok_count == 0:
        if any(s.get("status") == "error" for s in statuses):
            overall_status = "error"
            message = f"{total} 个数据源均不可用"
        else:
            overall_status = "empty"
            message = f"{total} 个数据源无有效数据"
    else:
        overall_status = "partial"
        message = f"{ok_count}/{total} 数据源读取成功"

    status = {"status": overall_status, "message": message, "sources": statuses}
    status["source"] = statuses[0].get("source", "") if total == 1 else "multi"
    return items, status


def load_all_data():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            try:
                return normalize_data(json.load(f))
            except Exception:
                pass
    return normalize_data({"groups": [{"name": "????", "nodes": []}]})


@app.get("/api/data")
async def get_data():
    data = load_all_data()
    sources = get_backup_status_sources(data)
    items, status = await load_daily_backup_items(sources)
    if not isinstance(data.get("dashboard"), dict):
        data["dashboard"] = {}
    data["dashboard"]["backup_status_status"] = status
    if items:
        data["dashboard"]["daily_backup"] = items
    return data


@app.post("/api/save")
async def save_data(payload: dict = Body(...)):
    payload = normalize_data(payload)
    if isinstance(payload.get("dashboard"), dict):
        payload["dashboard"].pop("daily_backup", None)
        payload["dashboard"].pop("daily_backup_raw", None)
        payload["dashboard"].pop("backup_status_status", None)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=4, ensure_ascii=False)
    return {"status": "success"}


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
