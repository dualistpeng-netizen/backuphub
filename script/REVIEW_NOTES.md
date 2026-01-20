# 脚本评审记录

范围：
- script/backup.py
- script/restore.py
- script/verify.py
- 相关上下文：script/db_store.py

待执行修改（已确认）：
- 后端完全以 MySQL 为数据源，移除 JSONL/SQLite 读取逻辑及相关环境变量配置。
- 删除 JSONL 相关的接口/辅助逻辑（如 backup_status_sources、events_url 等）。
- /api/assets、/api/backups、/api/events、/api/tasks* 仅从 MySQL 查询状态。
- 去掉不再使用的接口与旧逻辑（如 /api/data、/api/derived/daily_backup 的遗留实现）。
- 清理 app.py 中与 JSONL/派生数据相关的无用函数与引用。
- [前端] 首页异常备份清单“环境”列不必要（业务线已能区分大类），建议移除或仅在多环境时显示。
- [后端/前端] 任务连接地址按 executor 映射实际 IP：storage_node 增加 access_host/access_port；restore 事件写入 connection.access_* 并更新 mysql_cli；Tasks 优先展示 access_*，bind_host 仅排障展示；补充 DB 迁移说明。

问题点（按严重程度排序）：
- [高] backup.py 对每个任务都从整个 BACKUP_ROOT 里选最新 tar，多个任务并行或先后完成时，事件可能指向错误的 backup_id/file。(`script/backup.py:96`, `script/backup.py:105`, `script/backup.py:165`)
  建议：限定搜索到任务所属目录，或由任务/脚本输出明确的 backup_id/backup_root。
- [高] restore.py 在找不到 backup_file 时先抛异常，没写失败事件也没标记文件删除，导致 DB 看不到失败且“缺失即删除”不生效。(`script/restore.py:243`)
  建议：抛异常前写失败事件并调用 mark_backup_file_deleted。
- [高] restore.py 的版本识别未使用 DEFAULT_MYSQL_VERSION，文件名未包含版本时可能选错镜像（5.7/8.0）。(`script/restore.py:78`, `script/restore.py:245`)
  建议：识别为空时回退到 DEFAULT_MYSQL_VERSION。
- [中] verify.py 默认 bind_host 为 0.0.0.0，会把校验容器暴露到外部，通常没必要。(`script/verify.py:457`)
  建议：默认用 127.0.0.1，仅在需要时手动指定。
- [中] backup.py 只搜 *.tar，如果备份为 .tar.gz/.tgz/.tar.xz 会找不到。(`script/backup.py:105`)
  建议：扩展匹配的压缩后缀。
- [中] restore.py 用 mysqladmin ping 判断就绪但未携带认证信息，若数据要求认证，即使 mysqld 已启动也会误判失败。(`script/restore.py:158`)
  建议：增加日志/Socket 兜底，或统一使用 skip-grant-tables/凭据策略。
- [低] verify.py 的主函数名叫 restore，容易误导维护。(`script/verify.py:261`)
- [低] restore.py 与 verify.py 的流程相似但细节差异较大（ready 检测、xtrabackup 处理），长期易漂移。
  建议：抽取公共方法保证一致性。
- [低] backup.py 固定用 "python3" 执行子脚本，可能绕过 venv，造成依赖不一致。
  建议：改用 sys.executable 或从环境变量传入。

待确认问题/假设：
- 备份文件是否只会是 .tar？如有压缩包，需要调整搜索逻辑。
- 还原/校验是否需要保留原始 MySQL 认证，还是统一使用 skip-grant-tables？
- DB 写入失败是否允许中断任务（DB_STRICT=1）？

备份文件确实可能含有其他类型的压缩包，可扩展并调整搜索逻辑。
校验不应保留 MySQL 原始认证，还原应保留 MySQL 原始认证。
DB 写入失败是否允许中断任务（DB_STRICT=1）？待确认。
其余可以按问题点逐个进行修复。

已落实修改（2025-12-30）：
- backup.py：限定到任务目录查找最新包（支持 .tar/.tar.gz/.tgz/.tar.bz2/.tar.xz），避免跨任务误配；失败事件补充 backup_root；子脚本执行改用当前解释器（sys.executable）。
- restore.py：缺失备份文件时先写失败事件并标记删除；MySQL 版本识别为空时回退 DEFAULT_MYSQL_VERSION；db_instance_id 默认回退环境变量。
- verify.py：函数名改为 verify；默认 bind_host 改为 127.0.0.1；日志前缀统一为 [verify]。

已落实修改（2025-12-31）：
- app.py：移除 /api/data 与 /api/derived/daily_backup；状态数据不再依赖 sqlite/json。
- app.py：新增 /api/backups、/api/backups/{backup_id}、/api/backups/{backup_id}/files、/api/backups/{backup_id}/events、/api/events；/api/tasks/verify、/api/tasks/restore、/api/tasks/{task_id} 改为读写 MySQL 事件。
- app.py：/api/assets 使用 MySQL 事件状态映射。
- app.py：新增 /api/config 用于前端读取 endpoints.json。
- app.py：通过加入 script 目录到 sys.path 引入 script/db_store.py 以复用数据库配置。
- 下载方案：MySQL 索引 + Nginx 静态下载（BACKUP_DOWNLOAD_BASE_URL + 相对路径）；建议 Nginx 映射 /downloads -> /data/db-backup（或真实目录）。
- 保留接口：/api/save, /api/assets, /api/list, /api/batch_zip_task, /api/zip_status/{task_id}, /api/view, /api/proxy_download。

前端已落实（2025-12-31）：
- [前端] index.html：初始化改为先 /api/config，再 /api/backups；仪表盘不再依赖 /api/data。
- [前端] index.html：删除“每日备份状态数据源”配置区块及相关逻辑（backup_status_*）。
- [前端] index.html：dailyBackupTableRows 基于 /api/backups 的 latest_* 生成表格；数据源显示固定为 MySQL。
- [前端] index.html：saveConfig 保存后刷新配置与备份数据，不再依赖 backup_status_status。

已落实修改（2026-01-05）：
- app.env：修正 DB_HOST 仅保留主机名/IP，端口使用 DB_PORT；DB_PASSWORD 需替换为真实值。
- app.py：新增 /api/db_status，执行 SELECT 1 检测数据库连通性并返回错误信息与基础配置摘要。
- start_dev.ps1：新增 Windows 调试启动脚本，支持 -EnvFile/-Port/-BindHost/-Reload。
- app.py：/api/config 与 /api/save 改为读写 MySQL 表 app_config（config_key/config_value），不再读取 endpoints.json。
- app.py：/api/backups 与 /api/backups/{backup_id} 增加 env/mysql_version 汇总字段（env 优先来自 db_instance 表，缺省回退 db_instance_id）。
- index.html：每日备份表新增 MySQL 版本与下载链接列；环境字段改为读取后端 env 或 db_instance_id。
- MySQL：新增 app_config 表（config_key, config_value）；可选 db_instance 表提供 env/name/mysql_version 映射。

已落实修改（2026-01-07）：
- app.py：移除 JSONL/SQLite 读取链路与相关配置，状态与任务查询统一基于 MySQL（backup_event/backup_file）。
- openapi.yaml：移除 /api/data 与 /api/derived/daily_backup；补齐 /api/config、/api/db_status、/api/backups*、/api/events 等当前接口定义。
- DESIGN.md：更新为 MySQL-only 数据源描述，移除 JSONL/旧接口说明。
- script/sync_daily_backup.py：删除（历史方案，依赖已移除的 /api/data）。
- script/worker.py：改为轮询 MySQL `backup_event` 的 queued 任务，移除 JSONL/HTTP 读取逻辑；失败事件写回 MySQL，新增 `WORKER_QUERY_LIMIT` 作为批量查询上限。
- script/event_aggregator.py：删除（JSONL/SQLite 派生数据已不再使用）。

前端已落实（2026-01-07）：
- [前端] front/src/lib/api.ts：新增 API 客户端，支持 VITE_API_BASE；未配置时本地默认 `http://localhost:8002`。
- [前端] front/src/pages/Home.tsx：改为读取 /api/config + /api/backups，并基于 /api/list 检测节点连通性。
- [前端] front/src/pages/Backups.tsx：改用 /api/backups 汇总数据，下载使用 download_url，演练调用 /api/tasks/restore。
- [前端] front/src/pages/Assets.tsx：节点来源 /api/config；目录浏览 /api/list；打包走 /api/batch_zip_task + /api/zip_status；下载走 /api/proxy_download。
- [前端] front/src/pages/Tasks.tsx：改为 /api/events 汇总 verify/restore，5 秒轮询刷新。
- [前端] front/src/pages/Settings.tsx：改为 /api/config + /api/save 读写配置。
- [前端] 前端主入口切换为 front/（根目录 index.html 暂时保留但不再作为主页面）。
- [前端] front/src/main.tsx：移除 StrictMode，规避 React 19 与 Radix Portal 的 removeChild 异常。
- [前端] front/src/pages/Assets.tsx：节点选择默认值改为有效项，避免空值导致切换节点异常。
- [前端] front/src/pages/Home.tsx：新增“业务线备份情况”分组列表，按 env 展示所有库的最新备份状态/时间/大小/版本。
- [前端] front/src/pages/Tasks.tsx：任务编号展示增加防御性处理（String 化）。

已落实修改（2026-01-08）：
- app.py：/api/config 改为从 biz_line/db_instance 读取业务线与库映射；/api/save 同步更新 biz_line/db_instance，并校验 backup_id 唯一。
- app.py：备份汇总 env/mysql_version 解析支持通过 backup_id 补齐 db_instance_id 映射。
- script/DB_SCHEMA.md：新增 biz_line 表；扩展 db_instance（biz_line_id/backup_id 等），并声明 backup_id 唯一索引。
- [前端] front/src/pages/Settings.tsx：节点配置新增 backup_id 字段，用于库与业务线映射。
- openapi.yaml：/api/save 返回改为配置对象描述。

已落实修改（2026-01-08）：
- script/backup.py：优先读取 db_instance/biz_line 配置，按业务线目录构建 `backup_root`，并写入对应备份事件与索引。
- script/worker.py：从 `backup_file` 获取最新备份文件路径，不再扫描 `BACKUP_ROOT`。
- DESIGN.md：补充业务线分层目录与 Worker 从 `backup_file` 取路径的说明。
- DESIGN.md / script/DB_SCHEMA.md：同步追加“需要的库表与字段清单”，并以 `DB_REQUIRED_FIELDS.md` 作为来源。

已落实修改（2026-01-07）：
- script/db_store.py：支持从 `app.env` 或 `DB_ENV_FILE` 读取数据库配置（环境变量优先）。
- script/db_store.py：默认先读仓库根目录 `app.env`，不存在则回退到脚本目录 `script/app.env`。

已落实修改（2026-01-07）：
- MySQL：新增 `storage_node` 表；`db_instance` 使用 `storage_node_id` + `backup_id` 生成 URL，删除 `storage_path` 与 `node_url` 字段。
- app.py：/api/config 返回 `storage_nodes`；节点 URL 由 `storage_node.base_url + backup_id` 拼接；/api/save 支持写入 `storage_nodes`。
- app.py：总存储量改为“每个 backup_id 最新文件大小之和”，填充到 `dashboard.total_storage_gb`。
- app.py：任务创建时如未传 `db_instance_id`，根据 `backup_id` 自动补齐。
- front/src/pages/Settings.tsx：新增“存储节点”管理；节点映射仅保留存储节点选择（路径按 `backup_id` 自动拼接）。
- script/worker.py：并发策略按方案 B 执行（同库 restore 排他；verify 在无 running restore 时可并行）。
- app.py：移除 `node_url`/`storage_path` 读写与回退逻辑，仅使用 `storage_node_id + backup_id` 生成 URL。
- front/src/pages/Settings.tsx：移除“路径”与“兼容地址”输入，配置按规范拆分方式保存。
- script/backup.py：db_instance 查询不再包含 `node_url` 字段。

已落实修改（2026-01-08）：
- front/src/pages/Home.tsx：仪表盘顶部新增“趋势与统计”图区，按业务线切换；提供成功率趋势、每日备份次数、每日新增备份存储量三张图表（基于 /api/events）。
- front/src/pages/Home.tsx：业务单元模块下移；移除“业务线备份情况”列表，避免与业务单元信息重复。

已落实修改（2026-01-08）：
- front/src/components/AppLayout.tsx：移除顶部“全局搜索”输入（仅保留页面内搜索）。
- front/src/pages/Backups.tsx：移除“强制全量备份”按钮；操作列改为按钮组，仅保留下载/校验/还原入口。

已落实修改（2026-01-08）：
- MySQL：storage_node 新增 `executor` 字段，用于 worker 远程调用映射。
- app.py：/api/config 与 /api/save 支持 storage_node.executor；任务创建自动按 backup_id/db_instance 映射 executor，缺省回退 DEFAULT_EXECUTOR。
- script/worker.py：仅消费 executor=本机的 queued 任务（DB 轮询 + EXECUTOR 过滤）。
- front/src/pages/Settings.tsx：存储节点配置增加 executor 输入。

待确认事项（2026-01-08）：
- script/worker.py：运行事件写入策略与 error_tail 输出是否需要统一。
- script/verify.py / script/restore.py：message 字段与 stage/进度上报口径是否需要统一。
- front/src/pages/Tasks.tsx：是否展示 backup_file 与 error_tail/output_tail。

待确认事项（2026-01-08）：
- script/backup.py：备份目录构建规则（BACKUP_ROOT/<backup_id> vs db_instance.backup_root）。

待确认事项（2026-01-08）：
- script/backup.py：是否移除 webhook 通知及 requests 依赖。

待确认事项（2026-01-08）：
- script/restore.py / script/verify.py：merged-my.cnf 与 datadir/--datadir 的一致性。

待确认事项（2026-01-09）：
- script/restore.py / script/verify.py：merged-my.cnf 去除 innodb_directories/innodb_undo_directory/innodb_tmpdir；MySQL 8.0 创建 #innodb_redo/#innodb_temp。

待确认事项（2026-01-09）：
- front/src/pages/Tasks.tsx：任务详情与错误信息的展示方案。

已落实修改（2026-01-09）：
- script/restore.py / script/verify.py：运行日志写入 TASK_LOG_DIR，并周期上报 stage/log_tail/workdir/container。
- script/restore.py：失败时追加 docker logs 供排查。
- front/src/pages/Tasks.tsx：展示 log_tail 与任务详情（可展开查看）。

已落实修改（2026-01-09）：
- front/src/pages/Backups.tsx：移除导出报表；搜索改为本地过滤；筛选仅保留环境/状态；按业务线分组展示实例列表，备份ID作为副标题。

已落实修改（待执行，2026-01-09）：
- 任务监控：增加状态分类（排队/进行中/失败/完成/已取消）、最小筛选；进度条支持阶段进度与平滑过渡。
- 任务取消：新增取消接口与前端入口；支持软取消+强制停止容器并清理 workdir；任务记录 cancel_requested/canceled。
- 超时治理：running 任务写 heartbeat_time；超过阈值自动标记 timeout 并强制清理。
- verify/restore：运行中事件包含 stage/progress/container/workdir，便于取消与排查。

已落实修改（2026-01-09）：
- app.py：新增任务撤销接口 `/api/tasks/{task_id}/cancel`，写入 cancel_requested 事件。
- script/worker.py：支持撤销/超时处理；运行中轮询取消；超时自动标记 timeout 并强制清理容器与 workdir；取消/超时写入终态事件。
- script/verify.py / script/restore.py：运行中上报 heartbeat_time + progress + workdir/container；阶段进度映射用于平滑进度条。
- front/src/pages/Tasks.tsx：新增状态分类 Tabs + 类型筛选；支持撤销按钮；展示阶段与进度；兼容 canceled/timeout/canceling 状态。
- front/src/lib/mock-data.ts：补充 canceled/timeout/cancel_requested 的颜色映射。

已落实修改（待执行，2026-01-09）：
- app.py：取消任务时从最近 running 事件补齐 stage/progress/log_tail/heartbeat/workdir/container，避免“撤销中无信息”。
- front/src/pages/Tasks.tsx：当最新事件是 queued/cancel_requested 且缺少进度信息时，回退显示最近 running 事件；补充最后心跳时间与 executor。

已落实修改（2026-01-09）：
- app.py：取消任务时补齐最近 running 事件的 stage/progress/log_tail/heartbeat/workdir/container/file，解决“撤销中无信息”。
- front/src/pages/Tasks.tsx：最新事件缺信息时回退显示最近 running；展示最后心跳与 executor。

已落实修改（2026-01-09）：
- front/src/pages/Home.tsx：仪表盘统计改为与趋势图同口径：成功率/告警基于近 14 天事件；总存储量按业务线筛选汇总最新文件大小（无数据时回退配置）。

已落实修改（待执行，2026-01-09）：
- front/src/pages/Home.tsx：仪表盘“活跃告警”文案改为“近14天失败告警”。

已落实修改（2026-01-09）：
- app.py：/api/events 支持 start_time/end_time 时间过滤。
- front/src/pages/Tasks.tsx：任务监控默认仅显示最近30天；新增时间范围选择（30/90/180天）；请求携带 start_time/end_time。

已落实修改（待执行，2026-01-09）：
- front/src/pages/Home.tsx：移除页脚“保留周期：90 天”展示。

已落实修改（待执行，2026-01-09）：
- front/src/components/AppLayout.tsx：侧边栏标题改为“数据库备份中心”。
- front/index.html：页面 title 改为“数据库备份中心”。

已回退修改（2026-01-12）：
- front/src/pages/Home.tsx：回退领导视角增强（异常业务线/实例统计与 TOP5 卡片）。

已落实修改（2026-01-12）：
- app.py：引入 verify_mark 事件与 /api/backups/{backup_id}/verify 接口；/api/tasks/verify 返回 410，避免 UI 触发校验任务。
- front/src/pages/Backups.tsx：校验改为状态标记/取消，创建还原后跳转任务监控并定位 task_id。
- front/src/pages/Tasks.tsx：支持 task_id 定位高亮/自动展开；任务列表仅显示还原任务。
- openapi.yaml：标注 /api/tasks/verify 已废弃并新增校验状态接口说明。

已落实修改（2026-01-12）：
- front/src/pages/Backups.tsx：移除校验操作入口，仅展示校验状态（来自 verify 事件）。
- app.py：校验状态从 verify 事件流读取（由定时校验脚本写入）。
已落实修改（2026-01-12）：
- front/src/pages/Backups.tsx：校验状态移动到“状态”列后，新增独立“校验”列展示。
- app.py/openapi.yaml：删除 /api/backups/{backup_id}/verify 手动校验标记接口。
已落实修改（2026-01-12）：
- app.py：新增 /api/backup_storage_daily 从 backup_file 聚合每日备份存储量（同天取 backup_id 最新一条）。
- front/src/pages/Home.tsx：“新增备份存储量”改用后端聚合数据，与总存储来源保持一致。
- script/REVIEW_NOTES.md：修复问号占位行。
已落实修改（2026-01-12）：
- front/src/pages/Home.tsx：将“新增备份存储量”替换为“库体积趋势（Top5）”，按 /api/backup_storage_daily 展示每库日趋势。
- front/src/pages/Home.tsx：新增“库体积概览”表（最新大小/今日增量/连续缺失天数/异常标记），连续两天无数据判定异常。
已落实修改（2026-01-14）：
- front/src/pages/Home.tsx：指标调整为覆盖率/异常数/近14天失败率。
- front/src/pages/Home.tsx：新增业务线×环境覆盖矩阵（≤24h/≤48h/>48h）。
- front/src/pages/Home.tsx：新增异常备份清单（连续缺失≥2天）。
- front/src/pages/Home.tsx：移除趋势图与业务单元卡片，聚焦风险概览。

已落实修改（2026-01-14）：
- front/src/pages/Home.tsx：新增覆盖分布堆叠柱图（按环境汇总正常/预警/异常）。
- front/src/pages/Home.tsx：新增异常备份趋势折线（近14天）。
- front/src/pages/Home.tsx：覆盖矩阵改为热力图样式（业务线×环境着色）。

已落实修改（2026-01-14）：
- front/src/pages/Home.tsx：异常清单列拆分为业务线/实例名称/实例ID（backup_id）。

已落实修改（2026-01-14）：
- front/src/pages/Home.tsx：业务线×环境热力图调整为业务线健康度汇总（业务线/总数/正常/>24h/>48h/健康度）。

已落实修改（2026-01-14）：
- front/src/pages/Settings.tsx：节点映射新增环境（env）输入，用于写回 db_instance.env。

已落实修改（2026-01-14）：
- front/src/pages/Home.tsx：业务线健康度表增加对应底色，弱化单调感。

已落实修改（2026-01-14）：
- front/src/pages/Home.tsx：业务线健康度表的底色统一跟随健康度，并改为椭圆标签样式。

已落实修改（2026-01-14）：
- front/src/pages/Home.tsx：仪表盘顶部卡片样式对齐参考图（圆形图标、右侧标签与说明）。
- front/src/pages/Home.tsx：覆盖分布/异常趋势图颜色与表现优化（绿/橙/红配色、折线节点）。
- front/src/pages/Home.tsx：业务线健康度表改为圆角计数标签 + 进度条展示。
- front/src/pages/Home.tsx：异常清单增加环境胶囊与缺失天数红色标签样式。

待落实修改（2026-01-16）：
 [前端] 首页异常备份清单“环境”列不必要（业务线已能区分大类），建议移除或仅在多环境时显示。

已落实修改（2026-01-16）：
- [后端/前端] 任务连接地址按 executor 映射实际 IP：storage_node 增加 access_host/access_port；restore 事件写入 connection.access_* 并更新 mysql_cli；Tasks 优先展示 access_*，bind_host 仅排障展示；补充 DB 迁移说明。
