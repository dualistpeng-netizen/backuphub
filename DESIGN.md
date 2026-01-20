# Backup Hub 设计文档

## 1. 概览
Backup Hub 是一个“备份资产展示 + 任务调度”的运维平台：
- 后端（FastAPI）负责配置管理、事件聚合、任务创建与查询。
- Worker 负责执行校验/还原等危险操作。
- 事件以“追加写（append-only）”方式记录（MySQL `backup_event`）。
- 前端为单页应用，提供仪表盘、资产浏览、任务触发等能力。

## 2. 架构与组件
### 2.1 前端
- `front/` 目录为 Vite + React + Tailwind（shadcn UI）前端。
- 读取 `/api/config`、`/api/backups`、`/api/assets`、`/api/list` 等接口。
- 支持配置中心、资产浏览、备份打包下载、校验/还原任务触发。

### 2.2 后端
- `app.py`：FastAPI 应用入口，提供 API 与静态下载目录。
- 通过 `script/db_store.py` 统一访问 MySQL。
- 任务创建写入事件表（`backup_event`），前端查询/仪表盘展示均从 MySQL 汇总。

### 2.3 Worker/脚本
- `script/worker.py` 轮询 MySQL `backup_event` 中的 queued 任务，并从 `backup_file` 获取最新备份路径后执行 `verify.py` / `restore.py`。
- `script/backup.py` 调度备份脚本并写入事件、索引文件。

### 2.4 存储
- MySQL：主数据存储（事件、配置、文件索引）。
- 文件系统：备份文件按业务线分层（`BACKUP_ROOT/<biz_line>/<backup_id>`），导出包（zip）独立存储。
- 存储节点：`storage_node` 统一管理 Nginx/base_url；节点 URL 由 `base_url + backup_id` 生成，`executor` 用于 worker 远程调用映射，`access_*` 用于恢复连接地址。

## 3. 数据模型
### 3.1 MySQL 表
来源：`script/DB_SCHEMA.md`
- `app_config`：配置中心数据（替代 `endpoints.json`）。
- `backup_event`：事件流（任务与状态）。
- `backup_file`：备份文件索引与删除标记。
- `db_instance`：实例/环境映射（用于前端展示 env/mysql_version）。
- `storage_node`：统一管理存储节点 base_url（Nginx 路径入口），包含 `executor` 映射与 `access_*` 访问地址。

### 3.2 事件载体
- 事件字段统一写入 `backup_event.payload`（JSON）。
- 事件表（MySQL）是状态与任务查询的唯一数据源。

### 3.3 需要的库表与字段清单（同步自 `DB_REQUIRED_FIELDS.md`）
本文基于当前实现（后端 `app.py` / `script/*.py` 与前端 `front/`）统计必须存在的 MySQL 表与字段，以及事件 `payload` 的关键字段，便于后续整理与裁剪。

#### MySQL 表（必须存在）
##### app_config（配置中心）
- 字段：`config_key`（PK，固定为 `endpoints`）、`config_value`（JSON）
- 备注：`updated_at` 可选，用于审计。

##### biz_line（业务线）
- 字段：`id`、`name`、`sort_order`、`is_active`
- 推荐：`code`（用于目录分层）、`owner`
- 备注：`name` 需要唯一；目录分层依赖 `code`/`name`/`id`。

##### storage_node（存储节点）
- 字段：`id`、`name`、`base_url`、`executor`、`access_host`、`access_port`、`is_active`
- 备注：`executor` 用于 worker 远程调用分配，`access_*` 用于恢复连接地址映射。

##### db_instance（备份实例）
- 字段：`id`、`biz_line_id`、`storage_node_id`、`name`、`env`、`mysql_version`、`backup_id`、`backup_root`、`is_active`
- 约束：`backup_id` 唯一。
- 备注：
  - `backup_root` 为空时使用 `BACKUP_ROOT/<biz_line>/<backup_id>`。
  - `storage_node_id` + `backup_id` 用于拼接节点 URL。

##### backup_event（事件流）
- 字段：`id`、`event_time`、`type`、`status`、`backup_id`、`task_id`、`db_instance_id`、`executor`、`payload`
- 备注：`task_id` 仅任务类事件需要；`payload` 保存各类型事件细节。

##### backup_file（文件索引）
- 字段：`id`、`backup_id`、`db_instance_id`、`file_path`、`file_name`、`size_bytes`、`mysql_version`、`created_at`、`last_seen_at`、`is_deleted`、`deleted_at`、`delete_reason`
- 备注：`is_deleted=0` 为可用文件；用于下载与 worker 定位最新备份。

#### backup_event.payload 必需字段
##### 通用字段（所有事件）
- `time` 或 `start_time`/`end_time`（用于生成 `event_time`）
- `type`、`status`、`backup_id`
- `task_id`（verify/restore 任务必需；backup 可为空）
- `executor`（可由后端/worker 填充）
- `message`（失败原因或补充说明）

##### backup 事件
- `file`（tar 路径）
- `size`（文件字节数）
- `backup_run_id`（单次备份标识）
- `mysql_version`（用于展示）
- `backup_root`（可选，调试/追踪）

##### verify 事件
- `file`
- `target`: `{host, port, container}`
- `start_time`、`end_time`、`cost_seconds`
- `total`、`success_count`、`failed`（前端任务汇总使用）
- `mysql_version`（用于展示）

##### restore 事件
- `file`
- `target`: `{host, port, container}`
- `start_time`、`end_time`、`cost_seconds`
- `mysql_version`（用于展示）
- `connection`：`{host, port, access_host, access_port, container, user, password_hint, mysql_cli}`（成功时写入）

##### queued 任务事件（verify/restore）
- `backup_file`（可选；为空时 worker 从 `backup_file` 表取最新）
- `bind_host`、`port`、`container_name`
- `keep_container`、`keep_workdir`
- `mode`/`method`（如有）

#### 前端展示依赖字段（摘要）
- `/api/backups`：`backup_event.latest_backup.status/event_time/file/size` + `backup_file.download_url/size_bytes` + `db_instance.env/mysql_version`
- `/api/events`（verify/restore）：`backup_event.status/event_time` + `payload.message/start_time/end_time`
- `/api/config`：`biz_line.name` + `db_instance.backup_id/env/storage_node_id`（构建业务线与节点列表）

## 4. 关键流程
### 4.1 备份流程（脚本驱动）
1. `script/backup.py` 执行备份脚本。
2. 根据业务线目录（`BACKUP_ROOT/<biz_line>/<backup_id>`）或 `db_instance.backup_root` 定位最新归档包（支持 `.tar/.tar.gz/.tgz/.tar.bz2/.tar.xz`）。
3. 写入 `backup_event`（成功/失败）。
4. 更新 `backup_file` 索引并标记删除文件。

### 4.2 校验流程（Worker 驱动）
1. Worker 读取 `queued` 的 `verify` 事件。
2. 调用 `script/verify.py`，解包并启动临时 MySQL 容器。
3. 通过 TCP/Socket/日志判断 MySQL 是否就绪。
4. 写入校验事件（成功/失败）。

### 4.3 还原流程（Worker 驱动）
1. Worker 读取 `queued` 的 `restore` 事件。
2. 调用 `script/restore.py`，完成解包、prepare、copy-back。
3. 启动 MySQL 容器，检查就绪。
4. 写入还原事件（成功/失败）。

### 4.4 资产浏览与下载
1. 前端调用 `/api/list` 读取目录索引。
2. 资产按文件名规则聚合为“备份资产”（tar + log）。
3. 右键菜单或批量打包触发 `/api/batch_zip_task`。
4. 轮询 `/api/zip_status/{task_id}`，完成后通过 `/downloads/{file}` 下载。

## 5. 脚本与模块说明
### 后端与通用模块
- `app.py`：FastAPI 后端入口与 API 实现，挂载 `/downloads` 静态目录（zip 导出）。
- `script/db_store.py`：MySQL 连接与写入工具（事件写入、文件索引、删除标记）。

### 任务/Worker
- `script/worker.py`：消费 queued 任务并执行校验/还原脚本。
- `script/verify.py`：验证备份可用性（恢复到临时 MySQL 并检测就绪），默认 `--bind-host 0.0.0.0`。
- `script/restore.py`：真正还原流程（xtrabackup prepare/copy-back + 启动 MySQL）。

### 备份与派生
- `script/backup.py`：调用备份脚本、定位最新包、写入事件、同步文件索引。

### 其他
- `start_dev.ps1`：Windows 开发启动脚本（加载 `app.env` 并启动 uvicorn）。
- `openapi.yaml`：API 描述文件（包含部分历史接口，需与 `app.py` 对齐）。
- `endpoints.json`：历史配置文件（当前配置以 `app_config` 为主）。

## 6. 后端接口（app.py）
### 配置与状态
- `GET /api/config`：读取配置（MySQL `app_config`）。
- `POST /api/save`：保存配置（MySQL `app_config`）。
- `GET /api/db_status`：检测数据库连通性。

### 事件与备份
- `GET /api/backups`：按事件聚合备份概览（含 env/mysql_version）。
- `GET /api/backups/{backup_id}`：单个备份详情。
- `GET /api/backups/{backup_id}/files`：备份文件列表（可带下载链接）。
- `GET /api/backups/{backup_id}/events`：备份事件列表。
- `GET /api/events`：事件查询（支持筛选）。

### 任务
- `POST /api/tasks/verify`：创建校验任务（写入事件，状态 queued）。
- `POST /api/tasks/restore`：创建还原任务（写入事件，状态 queued）。
- `GET /api/tasks/{task_id}`：查询任务状态（从事件表获取最新记录）。

### 资产与目录
- `GET /api/assets`：面向业务的资产聚合（读取目录并融合事件状态）。
- `GET /api/list`：目录浏览（解析 HTTP 索引页）。

### 下载与打包
- `POST /api/batch_zip_task`：创建打包下载任务。
- `GET /api/zip_status/{task_id}`：查询打包任务状态。
- `GET /api/view`：预览文件内容（取前 128KB）。
- `GET /api/proxy_download`：代理下载文件。
- 静态目录 `/downloads/*`：用于 zip 导出文件下载。

## 7. 前端设计（front）
### 7.1 页面结构
- 左侧：导航侧栏（仪表盘/备份/资产/任务/设置）。
- 顶部：环境与全局搜索提示。
- 内容区：各页面独立渲染（Home/Backups/Assets/Tasks/Settings）。

### 7.2 核心功能
- 仪表盘统计与节点在线检测（基于 `/api/config` + `/api/list`）。
- 备份归档列表（基于 `/api/backups`）。
- 资产浏览与打包下载（基于 `/api/list` + `/api/batch_zip_task`）。
- 任务监控（基于 `/api/events` 汇总任务状态）。
- 配置中心（读取/保存 `/api/config`、`/api/save`）。

### 7.3 数据与交互
- 通过 `VITE_API_BASE` 指定后端地址；本地开发默认 `http://localhost:8002`。
- 资产浏览以节点 URL + 路径为准，打包任务轮询间隔 2s。
- 节点 URL 由 `storage_node.base_url` + `db_instance.backup_id` 拼接。

## 8. 配置与运行
### 8.1 环境变量（示例）
后端：
- `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DB_CHARSET`
- `BACKUP_ROOT`, `BACKUP_DOWNLOAD_BASE_URL`, `DB_EVENT_QUERY_LIMIT`
- `DEFAULT_EXECUTOR`（任务默认 executor，优先于 fallback）

Worker/脚本：
- `CURSOR_FILE`, `WORKER_QUERY_LIMIT`
- `BACKUP_ROOT`, `VERIFY_SCRIPT`, `RESTORE_SCRIPT`, `EXECUTOR`

### 8.2 启动
- Windows：`start_dev.ps1 -EnvFile .\app.env -Port 8002 -BindHost 0.0.0.0 -Reload`
- Linux：`python -m uvicorn app:app --host 0.0.0.0 --port 8002`

### 8.3 下载目录
建议通过 Nginx 或对象存储将 `BACKUP_ROOT` 映射为静态下载地址（`BACKUP_DOWNLOAD_BASE_URL`），用于返回备份文件直链。

## 9. 兼容与演进说明
- `openapi.yaml` 与 `app.py` 不完全一致，建议以 `app.py` 为准。
