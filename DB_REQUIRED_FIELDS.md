# 需要的库表与字段清单

本文基于当前实现（后端 `app.py` / `script/*.py` 与前端 `front/`）统计必须存在的 MySQL 表与字段，以及事件 `payload` 的关键字段，便于后续整理与裁剪。

## 1. MySQL 表（必须存在）

### app_config（配置中心）
- 字段：`config_key`（PK，固定为 `endpoints`）、`config_value`（JSON）
- 备注：`updated_at` 可选，用于审计。

### biz_line（业务线）
- 字段：`id`、`name`、`sort_order`、`is_active`
- 推荐：`code`（用于目录分层）、`owner`
- 备注：`name` 需要唯一；目录分层依赖 `code`/`name`/`id`。

### storage_node（存储节点）
- 字段：`id`、`name`、`base_url`、`executor`、`access_host`、`access_port`、`is_active`
- 备注：统一管理 Nginx/base_url，`executor` 用于 worker 远程调用映射，`access_*` 用于恢复提供实际访问地址。

### db_instance（备份实例）
- 字段：`id`、`biz_line_id`、`storage_node_id`、`name`、`env`、`mysql_version`、`backup_id`、`backup_root`、`is_active`
- 约束：`backup_id` 唯一。
- 备注：
  - `backup_root` 为空时使用 `BACKUP_ROOT/<biz_line>/<backup_id>`。
  - `storage_node_id` + `backup_id` 用于拼接节点 URL。

### backup_event（事件流）
- 字段：`id`、`event_time`、`type`、`status`、`backup_id`、`task_id`、`db_instance_id`、`executor`、`payload`
- 备注：`task_id` 仅任务类事件需要；`payload` 保存各类型事件细节。

### backup_file（文件索引）
- 字段：`id`、`backup_id`、`db_instance_id`、`file_path`、`file_name`、`size_bytes`、`mysql_version`、`created_at`、`last_seen_at`、`is_deleted`、`deleted_at`、`delete_reason`
- 备注：`is_deleted=0` 为可用文件；用于下载与 worker 定位最新备份。

## 2. backup_event.payload 必需字段

### 通用字段（所有事件）
- `time` 或 `start_time`/`end_time`（用于生成 `event_time`）
- `type`、`status`、`backup_id`
- `task_id`（verify/restore 任务必需；backup 可为空）
- `executor`（可由后端/worker 填充）
- `message`（失败原因或补充说明）

### backup 事件
- `file`（tar 路径）
- `size`（文件字节数）
- `backup_run_id`（单次备份标识）
- `mysql_version`（用于展示）
- `backup_root`（可选，调试/追踪）

### verify 事件
- `file`
- `target`: `{host, port, container}`
- `start_time`、`end_time`、`cost_seconds`
- `total`、`success_count`、`failed`（前端任务汇总使用）
- `mysql_version`（用于展示）

### restore 事件
- `file`
- `target`: `{host, port, container}`
- `start_time`、`end_time`、`cost_seconds`
- `mysql_version`（用于展示）
- `connection`：`{host, port, access_host, access_port, container, user, password_hint, mysql_cli}`（成功时写入）

### queued 任务事件（verify/restore）
- `backup_file`（可选；为空时 worker 从 `backup_file` 表取最新）
- `bind_host`、`port`、`container_name`
- `keep_container`、`keep_workdir`
- `mode`/`method`（如有）

## 3. 前端展示依赖字段（摘要）
- `/api/backups`：`backup_event.latest_backup.status/event_time/file/size` + `backup_file.download_url/size_bytes` + `db_instance.env/mysql_version`
- `/api/events`（verify/restore）：`backup_event.status/event_time` + `payload.message/start_time/end_time`
- `/api/config`：`biz_line.name` + `db_instance.backup_id/env/storage_node_id`（构建业务线与节点列表）
