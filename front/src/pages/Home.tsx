import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { AlertCircle, BarChart3, CheckCircle2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";

const ALL_BIZ_LINE = "__all__";
const UNASSIGNED_LINE = "未分配业务线";
const ENV_UNKNOWN = "未设置环境";
const WINDOW_DAYS = 14;
const DAY_MS = 24 * 60 * 60 * 1000;
const COVERAGE_OK_HOURS = 24;
const COVERAGE_WARN_HOURS = 48;
const ABNORMAL_DAYS = 2;

type EventRecord = {
  event_time?: string;
  type?: string;
  status?: string;
  backup_id?: string;
  payload?: Record<string, unknown>;
};

type BackupSummary = {
  backup_id?: string;
  env?: string;
  mysql_version?: string;
  latest_backup?: {
    status?: string;
    event_time?: string;
    size?: number;
    message?: string;
  };
  latest_file?: {
    size_bytes?: number;
    created_at?: string;
    last_seen_at?: string;
    download_url?: string;
    mysql_version?: string;
  };
};

type ConfigNode = {
  name?: string;
  url?: string;
  backup_id?: string;
  env?: string;
};

type ConfigGroup = {
  name?: string;
  nodes?: ConfigNode[];
};

type AppConfig = {
  groups?: ConfigGroup[];
};

type EventStats = {
  lastEventMs?: number;
  lastEventTime?: string;
  lastEventStatus?: string;
  lastEventMessage?: string;
  lastSuccessMs?: number;
  lastSuccessTime?: string;
};

type BackupHealth = {
  backup_id: string;
  display_name: string;
  biz_line: string;
  env: string;
  status: "ok" | "warn" | "critical";
  last_success_time: string;
  missing_days: number;
  last_event_status: string;
  last_event_message: string;
  last_event_time: string;
};

type CoverageCell = {
  total: number;
  ok: number;
  warn: number;
  critical: number;
};

function parseTimestamp(value?: string) {
  const raw = String(value || "").trim();
  if (!raw) return null;
  const cleaned = raw.includes("T") ? raw : raw.replace(" ", "T");
  const ts = new Date(cleaned).getTime();
  return Number.isFinite(ts) ? ts : null;
}

function formatDateTimeFromMs(ms?: number | null) {
  if (!ms) return "";
  const date = new Date(ms);
  const pad = (val: number) => String(val).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function pickEventTime(event: EventRecord) {
  const payload = event.payload || {};
  const time = typeof payload.time === "string" ? payload.time : "";
  const endTime = typeof payload.end_time === "string" ? payload.end_time : "";
  const startTime = typeof payload.start_time === "string" ? payload.start_time : "";
  return event.event_time || endTime || startTime || time || "";
}

function pickEventMessage(payload?: Record<string, unknown>) {
  const message = payload?.message;
  return typeof message === "string" ? message : "";
}

function normalizeStatus(value?: string) {
  const status = String(value || "").toLowerCase();
  if (["success", "ok", "completed", "done"].includes(status)) return "success";
  if (["failed", "error"].includes(status)) return "failed";
  if (["running", "queued", "pending"].includes(status)) return "warning";
  return "warning";
}

function statusLabel(status?: string) {
  const normalized = normalizeStatus(status);
  if (normalized === "success") return "成功";
  if (normalized === "failed") return "失败";
  return "进行中";
}

function formatPercent(value: number) {
  if (!Number.isFinite(value)) return "-";
  return `${value.toFixed(1)}%`;
}

function trimText(value: string, max = 80) {
  if (!value) return "";
  if (value.length <= max) return value;
  return `${value.slice(0, max)}...`;
}

function createCoverageCell(): CoverageCell {
  return { total: 0, ok: 0, warn: 0, critical: 0 };
}

function computeHealthScore(cell: CoverageCell) {
  if (!cell.total) return 0;
  return ((cell.ok + cell.warn * 0.5) / cell.total) * 100;
}

export default function Dashboard() {
  const [events, setEvents] = useState<EventRecord[]>([]);
  const [bizLineOptions, setBizLineOptions] = useState<string[]>([]);
  const [selectedBizLine, setSelectedBizLine] = useState<string>(ALL_BIZ_LINE);
  const [backupIdToLine, setBackupIdToLine] = useState<Record<string, string>>({});
  const [backupIdToName, setBackupIdToName] = useState<Record<string, string>>({});
  const [backupIdToEnv, setBackupIdToEnv] = useState<Record<string, string>>({});
  const [backupSummaries, setBackupSummaries] = useState<BackupSummary[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;

    const load = async () => {
      try {
        const [configRes, backupsRes, eventsRes] = await Promise.all([
          api.get("/api/config"),
          api.get("/api/backups", { params: { limit: 500 } }),
          api
            .get("/api/events", { params: { event_type: "backup", limit: 2000 } })
            .catch(() => ({ data: { items: [] as EventRecord[] } })),
        ]);

        if (!active) return;
        const config = (configRes.data || {}) as AppConfig;
        const summaries = (backupsRes.data?.items || []) as BackupSummary[];
        const loadedEvents = (eventsRes.data?.items || []) as EventRecord[];

        setBackupSummaries(summaries);
        setEvents(loadedEvents);

        const groups = config.groups || [];
        const lineOrder: string[] = [];
        const lineSet = new Set<string>();
        const backupLineMap = new Map<string, string>();
        const backupNameMap = new Map<string, string>();
        const backupEnvMap = new Map<string, string>();

        const addLine = (value: string) => {
          const label = value || UNASSIGNED_LINE;
          if (!lineSet.has(label)) {
            lineSet.add(label);
            lineOrder.push(label);
          }
          return label;
        };

        groups.forEach((group) => {
          const groupName = addLine(group.name || "未命名业务组");
          (group.nodes || []).forEach((node) => {
            const key = String(node.backup_id || node.name || "").trim();
            if (!key) return;
            if (!backupLineMap.has(key)) {
              backupLineMap.set(key, groupName);
            }
            backupNameMap.set(key, node.name || key);
            const envLabel = String(node.env || "").trim() || ENV_UNKNOWN;
            backupEnvMap.set(key, envLabel);
          });
        });

        summaries.forEach((summary) => {
          const backupId = String(summary.backup_id || "").trim();
          if (!backupId) return;
          if (!backupLineMap.has(backupId)) {
            backupLineMap.set(backupId, addLine(UNASSIGNED_LINE));
          }
          if (!backupNameMap.has(backupId)) {
            backupNameMap.set(backupId, backupId);
          }
          if (!backupEnvMap.has(backupId)) {
            const envLabel = String(summary.env || "").trim() || ENV_UNKNOWN;
            backupEnvMap.set(backupId, envLabel);
          }
        });

        if (lineOrder.length === 0) {
          addLine(UNASSIGNED_LINE);
        }

        setBizLineOptions(lineOrder);
        setBackupIdToLine(Object.fromEntries(backupLineMap));
        setBackupIdToName(Object.fromEntries(backupNameMap));
        setBackupIdToEnv(Object.fromEntries(backupEnvMap));
        setSelectedBizLine((prev) => (prev === ALL_BIZ_LINE || lineSet.has(prev) ? prev : ALL_BIZ_LINE));
      } catch (err) {
        if (!active) return;
        setError("数据加载失败，请检查后端服务");
      }
    };

    load();
    return () => {
      active = false;
    };
  }, []);

  const summaryMap = useMemo(() => {
    const map = new Map<string, BackupSummary>();
    backupSummaries.forEach((summary) => {
      const key = summary.backup_id || "";
      if (!key) return;
      map.set(key, summary);
    });
    return map;
  }, [backupSummaries]);

  const eventStats = useMemo(() => {
    const map = new Map<string, EventStats>();
    events.forEach((event) => {
      const backupId = String(event.backup_id || "").trim();
      if (!backupId) return;
      const eventTime = pickEventTime(event);
      const eventMs = parseTimestamp(eventTime);
      if (eventMs === null) return;
      const message = pickEventMessage(event.payload);
      const status = String(event.status || "");
      const current = map.get(backupId) || {};
      if (!current.lastEventMs || eventMs > current.lastEventMs) {
        current.lastEventMs = eventMs;
        current.lastEventTime = eventTime;
        current.lastEventStatus = status;
        current.lastEventMessage = message;
      }
      if (normalizeStatus(status) === "success") {
        if (!current.lastSuccessMs || eventMs > current.lastSuccessMs) {
          current.lastSuccessMs = eventMs;
          current.lastSuccessTime = eventTime;
        }
      }
      map.set(backupId, current);
    });
    return map;
  }, [events]);

  const allBackupIds = useMemo(() => {
    const ids = new Set<string>();
    Object.keys(backupIdToLine).forEach((id) => ids.add(id));
    backupSummaries.forEach((summary) => {
      if (summary.backup_id) ids.add(summary.backup_id);
    });
    events.forEach((event) => {
      if (event.backup_id) ids.add(event.backup_id);
    });
    return Array.from(ids);
  }, [backupIdToLine, backupSummaries, events]);

  const backupHealthList = useMemo<BackupHealth[]>(() => {
    const nowMs = Date.now();
    return allBackupIds.map((backupId) => {
      const line = backupIdToLine[backupId] || UNASSIGNED_LINE;
      const displayName = backupIdToName[backupId] || backupId;
      const env = backupIdToEnv[backupId] || ENV_UNKNOWN;
      const stat = eventStats.get(backupId);
      const summary = summaryMap.get(backupId);
      const summaryBackup = summary?.latest_backup;

      let lastSuccessMs = stat?.lastSuccessMs ?? null;
      let lastSuccessTime = stat?.lastSuccessTime || "";
      if (!lastSuccessMs && normalizeStatus(summaryBackup?.status) === "success") {
        const summaryTime = summaryBackup?.event_time || "";
        const summaryMs = parseTimestamp(summaryTime);
        if (summaryMs !== null) {
          lastSuccessMs = summaryMs;
          lastSuccessTime = summaryTime;
        }
      }
      if (!lastSuccessTime && lastSuccessMs) {
        lastSuccessTime = formatDateTimeFromMs(lastSuccessMs);
      }

      let lastEventTime = stat?.lastEventTime || summaryBackup?.event_time || "";
      const lastEventMs = stat?.lastEventMs ?? parseTimestamp(lastEventTime) ?? null;
      if (!lastEventTime && lastEventMs) {
        lastEventTime = formatDateTimeFromMs(lastEventMs);
      }

      const lastEventStatus = String(stat?.lastEventStatus || summaryBackup?.status || "");
      const lastEventMessage = String(stat?.lastEventMessage || summaryBackup?.message || "");

      let status: BackupHealth["status"] = "critical";
      if (lastSuccessMs !== null) {
        const hours = (nowMs - lastSuccessMs) / (60 * 60 * 1000);
        if (hours <= COVERAGE_OK_HOURS) {
          status = "ok";
        } else if (hours <= COVERAGE_WARN_HOURS) {
          status = "warn";
        } else {
          status = "critical";
        }
      }

      const baseMs = lastSuccessMs ?? lastEventMs;
      const missingDays = baseMs ? Math.max(0, Math.floor((nowMs - baseMs) / DAY_MS)) : 999;

      return {
        backup_id: backupId,
        display_name: displayName,
        biz_line: line,
        env,
        status,
        last_success_time: lastSuccessTime || "-",
        missing_days: missingDays,
        last_event_status: lastEventStatus,
        last_event_message: lastEventMessage,
        last_event_time: lastEventTime || "-",
      };
    });
  }, [allBackupIds, backupIdToLine, backupIdToName, backupIdToEnv, eventStats, summaryMap]);

  const filteredHealth = useMemo(() => {
    if (selectedBizLine === ALL_BIZ_LINE) return backupHealthList;
    return backupHealthList.filter((item) => item.biz_line === selectedBizLine);
  }, [backupHealthList, selectedBizLine]);

  const coverageStats = useMemo(() => {
    return filteredHealth.reduce(
      (acc, item) => {
        acc.total += 1;
        acc[item.status] += 1;
        return acc;
      },
      { total: 0, ok: 0, warn: 0, critical: 0 }
    );
  }, [filteredHealth]);

  const coverageRate = coverageStats.total
    ? ((coverageStats.ok + coverageStats.warn) / coverageStats.total) * 100
    : 0;

  const failureStats = useMemo(() => {
    const nowMs = Date.now();
    const startMs = nowMs - WINDOW_DAYS * DAY_MS;
    let total = 0;
    let failed = 0;
    events.forEach((event) => {
      const backupId = String(event.backup_id || "").trim();
      if (!backupId) return;
      const line = backupIdToLine[backupId] || UNASSIGNED_LINE;
      if (selectedBizLine !== ALL_BIZ_LINE && line !== selectedBizLine) return;
      const eventTime = pickEventTime(event);
      const eventMs = parseTimestamp(eventTime);
      if (eventMs === null || eventMs < startMs) return;
      total += 1;
      if (normalizeStatus(event.status) === "failed") {
        failed += 1;
      }
    });
    return {
      total,
      failed,
      rate: total > 0 ? (failed / total) * 100 : 0,
    };
  }, [events, backupIdToLine, selectedBizLine]);


  const lineHealthRows = useMemo(() => {
    const map = new Map<string, CoverageCell>();
    const scope = selectedBizLine === ALL_BIZ_LINE
      ? backupHealthList
      : backupHealthList.filter((item) => item.biz_line === selectedBizLine);
    scope.forEach((item) => {
      const line = item.biz_line || UNASSIGNED_LINE;
      if (!map.has(line)) {
        map.set(line, createCoverageCell());
      }
      const cell = map.get(line);
      if (!cell) return;
      cell.total += 1;
      cell[item.status] += 1;
    });

    const order = selectedBizLine === ALL_BIZ_LINE ? bizLineOptions : [selectedBizLine];
    const rows: Array<{ name: string; cell: CoverageCell; score: number }> = [];
    const added = new Set<string>();
    order.forEach((line) => {
      const cell = map.get(line);
      if (!cell) return;
      rows.push({ name: line, cell, score: computeHealthScore(cell) });
      added.add(line);
    });
    map.forEach((cell, line) => {
      if (added.has(line)) return;
      rows.push({ name: line, cell, score: computeHealthScore(cell) });
    });
    return rows.filter((row) => row.cell.total > 0 || selectedBizLine !== ALL_BIZ_LINE);
  }, [backupHealthList, bizLineOptions, selectedBizLine]);

  const abnormalList = useMemo(() => {
    return filteredHealth
      .filter((item) => item.status === "critical" && item.missing_days >= ABNORMAL_DAYS)
      .sort((a, b) => b.missing_days - a.missing_days);
  }, [filteredHealth]);
  const showEnvColumn = useMemo(() => {
    if (abnormalList.length === 0) return false;
    const envSet = new Set<string>();
    abnormalList.forEach((item) => {
      const env = String(item.env || "").trim() || ENV_UNKNOWN;
      envSet.add(env);
    });
    return envSet.size > 1;
  }, [abnormalList]);

  const coveredCount = coverageStats.ok + coverageStats.warn;
  const coverageHint = coverageStats.total ? `${coveredCount}/${coverageStats.total}` : "-";
  const failureHint = failureStats.total ? `${failureStats.failed}/${failureStats.total}` : "-";

  return (
    <div className="space-y-8">
      <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight text-foreground">备份概览</h1>
          <p className="text-muted-foreground mt-1 text-sm">聚合展示备份覆盖与异常风险。</p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-muted-foreground">业务线</span>
          <Select value={selectedBizLine} onValueChange={setSelectedBizLine}>
            <SelectTrigger className="min-w-[180px]">
              <SelectValue placeholder="选择业务线" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_BIZ_LINE}>全部业务线</SelectItem>
              {bizLineOptions.map((name) => (
                <SelectItem key={name} value={name}>
                  {name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        <Card className="border shadow-sm">
          <CardContent className="flex items-center justify-between gap-4 py-6">
            <div className="flex items-center gap-4">
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-50 text-emerald-600">
                <CheckCircle2 className="h-5 w-5" />
              </div>
              <div>
                <div className="text-2xl font-semibold leading-none">{formatPercent(coverageRate)}</div>
                <div className="text-xs text-muted-foreground">备份覆盖率</div>
              </div>
            </div>
            <div className="text-right text-xs text-muted-foreground">
              <div>覆盖 {coverageHint}</div>
              <span className="mt-1 inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] text-emerald-700">
                正常
              </span>
            </div>
          </CardContent>
        </Card>

        <Card className="border shadow-sm">
          <CardContent className="flex items-center justify-between gap-4 py-6">
            <div className="flex items-center gap-4">
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-red-50 text-red-600">
                <AlertCircle className="h-5 w-5" />
              </div>
              <div>
                <div className="text-2xl font-semibold leading-none">{abnormalList.length}</div>
                <div className="text-xs text-muted-foreground">连续缺失(≥{ABNORMAL_DAYS}天)</div>
              </div>
            </div>
            <div className="text-right text-xs text-muted-foreground">
              <div>超48小时未成功</div>
              <span className="mt-1 inline-flex items-center rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] text-red-700">
                需关注
              </span>
            </div>
          </CardContent>
        </Card>

        <Card className="border shadow-sm">
          <CardContent className="flex items-center justify-between gap-4 py-6">
            <div className="flex items-center gap-4">
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-blue-50 text-blue-600">
                <BarChart3 className="h-5 w-5" />
              </div>
              <div>
                <div className="text-2xl font-semibold leading-none">{formatPercent(failureStats.rate)}</div>
                <div className="text-xs text-muted-foreground">近{WINDOW_DAYS}天失败率</div>
              </div>
            </div>
            <div className="text-right text-xs text-muted-foreground">
              <div>失败 {failureHint}</div>
              <span className="mt-1 inline-flex items-center rounded-full border border-blue-200 bg-blue-50 px-2 py-0.5 text-[10px] text-blue-700">
                统计范围：{WINDOW_DAYS}天
              </span>
            </div>
          </CardContent>
        </Card>
      </div>

      <Card className="border shadow-sm">
        <CardHeader className="py-3 border-b">
          <CardTitle className="text-base font-medium">业务线健康度概览</CardTitle>
        </CardHeader>
        <CardContent className="pt-4">
          {lineHealthRows.length === 0 ? (
            <div className="text-xs text-muted-foreground">暂无覆盖数据</div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent border-border">
                  <TableHead>业务线</TableHead>
                  <TableHead>总数</TableHead>
                  <TableHead>正常</TableHead>
                  <TableHead className="text-amber-600">&gt;24h</TableHead>
                  <TableHead className="text-red-600">&gt;48h</TableHead>
                  <TableHead>健康度</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {lineHealthRows.map((row) => {
                  const scoreValue = Math.max(0, Math.min(100, row.score));
                  const scoreLabel = row.cell.total ? formatPercent(row.score) : "-";
                  const barColor = row.cell.total
                    ? scoreValue >= 85
                      ? "bg-emerald-400/70"
                      : scoreValue >= 70
                      ? "bg-amber-400/70"
                      : "bg-red-400/70"
                    : "bg-muted/30";
                  const totalBadgeClass =
                    "inline-flex min-w-[32px] items-center justify-center rounded-full bg-slate-100 text-slate-700 text-xs";
                  const okBadgeClass =
                    "inline-flex min-w-[32px] items-center justify-center rounded-full border border-emerald-200 bg-emerald-50 text-emerald-700 text-xs";
                  const warnClass = row.cell.warn ? "text-amber-600" : "text-muted-foreground";
                  const criticalClass = row.cell.critical ? "text-red-600" : "text-muted-foreground";
                  return (
                    <TableRow key={row.name} className="hover:bg-muted/30 border-border">
                      <TableCell className="font-medium text-sm">{row.name}</TableCell>
                      <TableCell className="text-sm">
                        <span className={totalBadgeClass}>{row.cell.total}</span>
                      </TableCell>
                      <TableCell className="text-sm">
                        <span className={okBadgeClass}>{row.cell.ok}</span>
                      </TableCell>
                      <TableCell className={`text-sm font-medium ${warnClass}`}>{row.cell.warn}</TableCell>
                      <TableCell className={`text-sm font-medium ${criticalClass}`}>{row.cell.critical}</TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <div className="h-2 w-24 rounded-full bg-muted/40 overflow-hidden">
                            <div className={`h-full ${barColor}`} style={{ width: `${scoreValue}%` }} />
                          </div>
                          <span className="text-xs text-muted-foreground">{scoreLabel}</span>
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card className="border shadow-sm">
        <CardHeader className="py-3 border-b">
          <CardTitle className="text-base font-medium">连续缺失备份清单（≥{ABNORMAL_DAYS}天）</CardTitle>
        </CardHeader>
        <CardContent className="pt-4">
          {abnormalList.length === 0 ? (
            <div className="text-xs text-muted-foreground">暂无连续缺失备份</div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent border-border">
                  <TableHead>业务线</TableHead>
                  <TableHead>实例名称</TableHead>
                  <TableHead>实例ID</TableHead>
                  {showEnvColumn && <TableHead>环境</TableHead>}
                  <TableHead>最近成功时间</TableHead>
                  <TableHead>连续缺失天数</TableHead>
                  <TableHead>最近事件</TableHead>
                  <TableHead>失败原因</TableHead>
                  <TableHead>状态</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {abnormalList.map((item) => (
                  <TableRow key={item.backup_id} className="hover:bg-muted/30 border-border">
                    <TableCell className="text-sm">{item.biz_line}</TableCell>
                    <TableCell className="font-medium text-sm">{item.display_name}</TableCell>
                    <TableCell className="text-xs text-muted-foreground font-mono">{item.backup_id}</TableCell>
                    {showEnvColumn && (
                      <TableCell className="text-sm">
                        <Badge variant="outline" className="text-[10px] uppercase text-muted-foreground">
                          {item.env || "-"}
                        </Badge>
                      </TableCell>
                    )}
                    <TableCell className="text-sm text-muted-foreground">{item.last_success_time}</TableCell>
                    <TableCell className="text-sm">
                      <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] text-red-700">
                        <AlertCircle className="h-3 w-3" />
                        {item.missing_days}
                      </span>
                    </TableCell>
                    <TableCell className="text-xs">
                      <div className="flex flex-col">
                        <span>{statusLabel(item.last_event_status)}</span>
                        <span className="text-muted-foreground">{item.last_event_time}</span>
                      </div>
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground max-w-[260px]">
                      <span title={item.last_event_message}>{trimText(item.last_event_message)}</span>
                    </TableCell>
                    <TableCell>
                      <Badge
                        variant="outline"
                        className="text-[10px] h-5 px-2 border-red-200 text-red-700 bg-red-50"
                      >
                        异常
                      </Badge>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {error && <div className="text-xs text-destructive">{error}</div>}
    </div>
  );
}
