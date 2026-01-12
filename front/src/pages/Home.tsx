import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Database, AlertCircle, CheckCircle2, Clock, Server, HardDrive, Shield, BarChart3 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import {
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  ChartTooltipContent,
} from "@/components/ui/chart";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  XAxis,
  YAxis,
} from "recharts";

type UiNode = {
  name: string;
  url?: string;
  last_backup: string;
  status: "success" | "failed" | "warning";
  storage_usage: string;
};

type UiGroup = {
  name: string;
  status: "healthy" | "warning" | "critical";
  nodes: UiNode[];
};

type DashboardStats = {
  total_storage: string;
  backup_success_rate: number;
  active_alerts: number;
};

const ALL_BIZ_LINE = "__all__";
const UNASSIGNED_LINE = "未分配业务线";
const CHART_DAYS = 14;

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
  };
  latest_file?: {
    size_bytes?: number;
    created_at?: string;
    last_seen_at?: string;
    download_url?: string;
    mysql_version?: string;
  };
};

type BackupEntry = {
  backup_id: string;
  env: string;
  status: "success" | "failed" | "running" | "warning";
  time: string;
  size: string;
  mysql_version: string;
  download_url?: string;
  sortKey: string;
};

type AppConfig = {
  dashboard?: {
    total_storage_gb?: number | string | null;
  };
  groups?: {
    name?: string;
    nodes?: { name?: string; url?: string; backup_id?: string }[];
  }[];
};

function formatTotalStorage(value: unknown) {
  if (value === null || value === undefined || value === "") {
    return "未配置";
  }
  const num = Number(value);
  if (Number.isFinite(num)) {
    return `${num.toFixed(2)} GB`;
  }
  return String(value);
}

function formatStorageFromBytes(bytes?: number) {
  if (!bytes || bytes <= 0) return "-";
  const gb = bytes / (1024 ** 3);
  return `${gb.toFixed(2)} GB`;
}

function formatBytes(size?: number) {
  if (!size || size <= 0) return "-";
  const gb = size / (1024 ** 3);
  if (gb >= 1) return `${gb.toFixed(2)} GB`;
  const mb = size / (1024 ** 2);
  return `${mb.toFixed(2)} MB`;
}

function pickBackupTime(summary: BackupSummary) {
  return (
    summary.latest_backup?.event_time ||
    summary.latest_file?.created_at ||
    summary.latest_file?.last_seen_at ||
    ""
  );
}

function normalizeStatus(value?: string) {
  const status = String(value || "").toLowerCase();
  if (["success", "ok", "completed", "done"].includes(status)) return "success";
  if (["failed", "error"].includes(status)) return "failed";
  if (["running", "queued", "pending"].includes(status)) return "warning";
  return "warning";
}

function deriveGroupStatus(nodes: UiNode[]) {
  if (nodes.some((node) => node.status === "failed")) return "critical";
  if (nodes.some((node) => node.status === "warning")) return "warning";
  return "healthy";
}

function formatDateKey(date: Date) {
  const year = date.getFullYear();
  const month = `${date.getMonth() + 1}`.padStart(2, "0");
  const day = `${date.getDate()}`.padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function buildRecentDays(count: number) {
  const days: string[] = [];
  const today = new Date();
  for (let offset = count - 1; offset >= 0; offset -= 1) {
    const current = new Date(today);
    current.setDate(today.getDate() - offset);
    days.push(formatDateKey(current));
  }
  return days;
}

function extractDateKey(value?: string) {
  if (!value) return "";
  const raw = String(value).trim();
  if (!raw) return "";
  if (raw.includes("T")) {
    return raw.split("T")[0];
  }
  return raw.split(" ")[0];
}

function getEventSize(payload?: Record<string, unknown>) {
  if (!payload) return 0;
  const raw =
    payload.size ??
    payload.tar_size ??
    payload.file_size ??
    payload.fileSize ??
    payload.total_size;
  const size = Number(raw);
  if (!Number.isFinite(size) || size <= 0) return 0;
  return size;
}

function buildChartSeries(
  events: EventRecord[],
  backupIdToLine: Record<string, string>,
  selectedLine: string
) {
  const days = buildRecentDays(CHART_DAYS);
  const daySet = new Set(days);
  const dayStats = new Map<string, { success: number; failed: number; sizeBytes: number }>();
  days.forEach((day) => {
    dayStats.set(day, { success: 0, failed: 0, sizeBytes: 0 });
  });

  const lineFilter = selectedLine === ALL_BIZ_LINE ? "" : selectedLine;

  events.forEach((event) => {
    const eventType = String(event.type || "").toLowerCase();
    if (eventType && eventType !== "backup") return;
    const backupId = String(event.backup_id || "").trim();
    if (!backupId) return;
    const lineName = backupIdToLine[backupId] || UNASSIGNED_LINE;
    if (lineFilter && lineName !== lineFilter) return;
    const dayKey = extractDateKey(event.event_time);
    if (!dayKey || !daySet.has(dayKey)) return;
    const target = dayStats.get(dayKey);
    if (!target) return;
    const status = normalizeStatus(event.status);
    if (status === "success") {
      target.success += 1;
      target.sizeBytes += getEventSize(event.payload);
    } else if (status === "failed") {
      target.failed += 1;
    }
  });

  return days.map((day) => {
    const stats = dayStats.get(day) || { success: 0, failed: 0, sizeBytes: 0 };
    const total = stats.success + stats.failed;
    const successRate = total > 0 ? Math.round((stats.success / total) * 1000) / 10 : 0;
    const sizeGb = Number((stats.sizeBytes / (1024 ** 3)).toFixed(2));
    return {
      day,
      success: stats.success,
      failed: stats.failed,
      successRate,
      sizeGb,
    };
  });
}

export default function Dashboard() {
  const [stats, setStats] = useState<DashboardStats>({
    total_storage: "未配置",
    backup_success_rate: 0,
    active_alerts: 0,
  });
  const [groups, setGroups] = useState<UiGroup[]>([]);
  const [events, setEvents] = useState<EventRecord[]>([]);
  const [bizLineOptions, setBizLineOptions] = useState<string[]>([]);
  const [selectedBizLine, setSelectedBizLine] = useState<string>(ALL_BIZ_LINE);
  const [backupIdToLine, setBackupIdToLine] = useState<Record<string, string>>({});
  const [backupSummaries, setBackupSummaries] = useState<BackupSummary[]>([]);
  const [dashboardTotalStorage, setDashboardTotalStorage] = useState<unknown>(null);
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
        setDashboardTotalStorage(config.dashboard?.total_storage_gb ?? null);

        const backupEntries = summaries
          .map((summary) => {
            const backupId = summary.backup_id || "";
            if (!backupId) return null;
            const latestBackup = summary.latest_backup || {};
            const latestFile = summary.latest_file || {};
            const time = pickBackupTime(summary);
            const status = normalizeStatus(latestBackup.status);
            const env = (summary.env || "").trim() || "未分配业务线";
            return {
              backup_id: backupId,
              env,
              status,
              time: time || "未知",
              size: formatBytes(latestBackup.size || latestFile.size_bytes),
              mysql_version: summary.mysql_version || latestFile.mysql_version || "",
              download_url: latestFile.download_url,
              sortKey: time || "",
            } as BackupEntry;
          })
          .filter(Boolean) as BackupEntry[];

        const entryMap = new Map<string, BackupEntry>();
        backupEntries.forEach((entry) => entryMap.set(entry.backup_id, entry));

        (config.groups || []).forEach((group) => {
          const groupName = group.name || "未命名业务组";
          (group.nodes || []).forEach((node) => {
            const key = (node.backup_id || node.name || "").trim();
            if (!key || entryMap.has(key)) return;
            entryMap.set(key, {
              backup_id: key,
              env: groupName,
              status: "warning",
              time: "暂无记录",
              size: "-",
              mysql_version: "",
              download_url: undefined,
              sortKey: "",
            });
          });
        });

        const lineOrder: string[] = [];
        const lineSet = new Set<string>();
        const backupLineMap = new Map<string, string>();

        const addLine = (value: string) => {
          const label = value || UNASSIGNED_LINE;
          if (!lineSet.has(label)) {
            lineSet.add(label);
            lineOrder.push(label);
          }
          return label;
        };

        (config.groups || []).forEach((group) => {
          const groupName = addLine(group.name || "未命名业务组");
          (group.nodes || []).forEach((node) => {
            const key = (node.backup_id || node.name || "").trim();
            if (!key || backupLineMap.has(key)) return;
            backupLineMap.set(key, groupName);
          });
        });

        backupEntries.forEach((entry) => {
          const lineName = addLine(entry.env || UNASSIGNED_LINE);
          if (!backupLineMap.has(entry.backup_id)) {
            backupLineMap.set(entry.backup_id, lineName);
          }
        });

        if (lineOrder.length === 0) {
          addLine(UNASSIGNED_LINE);
        }

        setBizLineOptions(lineOrder);
        setBackupIdToLine(Object.fromEntries(backupLineMap));
        setSelectedBizLine((prev) => (prev === ALL_BIZ_LINE || lineSet.has(prev) ? prev : ALL_BIZ_LINE));
        setEvents(loadedEvents);

        const baseGroups: UiGroup[] = (config.groups || []).map((group) => ({
          name: group.name || "未命名业务组",
          status: "warning",
          nodes: (group.nodes || []).map((node) => {
            const key = (node.backup_id || node.name || "").trim();
            const entry = key ? entryMap.get(key) : undefined;
            const status = entry?.status === "failed" ? "failed" : entry?.status === "success" ? "success" : "warning";
            return {
              name: node.name || node.url || "未命名节点",
              url: node.url,
              last_backup: entry?.time || "未知",
              status,
              storage_usage: entry?.size || "-",
            };
          }),
        }));

        setGroups(baseGroups);

        const updatedGroups = await Promise.all(
          baseGroups.map(async (group) => {
            const nodes = await Promise.all(
              group.nodes.map(async (node) => {
                if (!node.url) {
                  return {
                    ...node,
                    status: "failed",
                    last_backup: node.last_backup === "未知" ? "未配置地址" : node.last_backup,
                  };
                }
                try {
                  await api.get("/api/list", { params: { url: node.url, path: "/" } });
                  return { ...node };
                } catch (err) {
                  return { ...node, status: "failed" };
                }
              })
            );
            return {
              ...group,
              nodes,
              status: deriveGroupStatus(nodes),
            };
          })
        );

        if (!active) return;
        setGroups(updatedGroups);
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

  const chartData = useMemo(
    () => buildChartSeries(events, backupIdToLine, selectedBizLine),
    [events, backupIdToLine, selectedBizLine]
  );

  useEffect(() => {
    const totalSuccess = chartData.reduce((sum, item) => sum + (item.success || 0), 0);
    const totalFailed = chartData.reduce((sum, item) => sum + (item.failed || 0), 0);
    const total = totalSuccess + totalFailed;
    const successRate = total > 0 ? Math.round((totalSuccess / total) * 1000) / 10 : 0;

    const lineFilter = selectedBizLine === ALL_BIZ_LINE ? "" : selectedBizLine;
    const filteredSummaries = lineFilter
      ? backupSummaries.filter((summary) => {
          const backupId = summary.backup_id || "";
          const lineName = backupIdToLine[backupId] || UNASSIGNED_LINE;
          return lineName === lineFilter;
        })
      : backupSummaries;

    const totalBytes = filteredSummaries.reduce((sum, summary) => {
      const size = summary.latest_file?.size_bytes ?? summary.latest_backup?.size;
      const value = Number(size);
      if (Number.isFinite(value) && value > 0) {
        return sum + value;
      }
      return sum;
    }, 0);

    const totalStorage = totalBytes > 0
      ? formatStorageFromBytes(totalBytes)
      : formatTotalStorage(dashboardTotalStorage);

    setStats({
      total_storage: totalStorage,
      backup_success_rate: successRate,
      active_alerts: totalFailed,
    });
  }, [chartData, selectedBizLine, backupSummaries, backupIdToLine, dashboardTotalStorage]);

  const currentBizLineLabel = selectedBizLine === ALL_BIZ_LINE ? "全部业务线" : selectedBizLine;
  const successRateConfig = {
    successRate: {
      label: "成功率",
      color: "var(--chart-1)",
    },
  };
  const backupCountConfig = {
    success: {
      label: "成功",
      color: "var(--chart-2)",
    },
    failed: {
      label: "失败",
      color: "var(--chart-3)",
    },
  };
  const storageConfig = {
    sizeGb: {
      label: "存储量",
      color: "var(--chart-4)",
    },
  };

  return (
    <div className="space-y-8">
      {/* 1. Header & Quick Stats */}
      <div className="flex flex-col md:flex-row gap-4 justify-between items-start md:items-center">
        <div>
            <h1 className="text-3xl font-semibold tracking-tight text-foreground">备份概览</h1>
            <p className="text-muted-foreground mt-1 text-sm">全业务线数据保护实时状态监控。</p>
        </div>
        <div className="flex gap-4">
            <div className="flex items-center gap-2 px-4 py-2 bg-card rounded-lg border shadow-sm">
                <CheckCircle2 className="h-4 w-4 text-green-600" />
                <div className="flex flex-col">
                    <span className="text-[10px] uppercase text-muted-foreground font-semibold">成功率</span>
                    <span className="text-lg font-bold leading-none">{stats.backup_success_rate}%</span>
                </div>
            </div>
            <div className="flex items-center gap-2 px-4 py-2 bg-card rounded-lg border shadow-sm">
                <HardDrive className="h-4 w-4 text-primary" />
                <div className="flex flex-col">
                    <span className="text-[10px] uppercase text-muted-foreground font-semibold">总存储量</span>
                    <span className="text-lg font-bold leading-none">{stats.total_storage}</span>
                </div>
            </div>
            <div className="flex items-center gap-2 px-4 py-2 bg-card rounded-lg border shadow-sm">
                <AlertCircle className="h-4 w-4 text-destructive" />
                <div className="flex flex-col">
                    <span className="text-[10px] uppercase text-muted-foreground font-semibold">近14天失败告警</span>
                    <span className="text-lg font-bold leading-none">{stats.active_alerts}</span>
                </div>
            </div>
        </div>
      </div>

      {/* 2. Charts */}
      <div className="space-y-4">
        <div className="flex flex-col md:flex-row gap-4 justify-between items-start md:items-center">
          <div>
            <h2 className="text-lg font-medium flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-muted-foreground" />
              趋势与统计
            </h2>
            <p className="text-xs text-muted-foreground mt-1">
              最近 {CHART_DAYS} 天 · 当前视图：{currentBizLineLabel}
            </p>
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

        <div className="grid gap-6 lg:grid-cols-3">
          <Card className="border shadow-sm">
            <CardHeader className="py-3 border-b">
              <CardTitle className="text-base font-medium">备份成功率趋势</CardTitle>
            </CardHeader>
            <CardContent className="pt-4">
              <ChartContainer config={successRateConfig}>
                <LineChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="day" tickFormatter={(value) => String(value).slice(5)} />
                  <YAxis domain={[0, 100]} tickFormatter={(value) => `${value}%`} />
                  <ChartTooltip
                    content={<ChartTooltipContent formatter={(value) => `${value}%`} />}
                  />
                  <Line
                    type="monotone"
                    dataKey="successRate"
                    stroke="var(--color-successRate)"
                    strokeWidth={2}
                    dot={false}
                  />
                </LineChart>
              </ChartContainer>
            </CardContent>
          </Card>

          <Card className="border shadow-sm">
            <CardHeader className="py-3 border-b">
              <CardTitle className="text-base font-medium">每日备份次数</CardTitle>
            </CardHeader>
            <CardContent className="pt-4">
              <ChartContainer config={backupCountConfig}>
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="day" tickFormatter={(value) => String(value).slice(5)} />
                  <YAxis allowDecimals={false} />
                  <ChartTooltip content={<ChartTooltipContent />} />
                  <ChartLegend content={<ChartLegendContent />} />
                  <Bar dataKey="success" stackId="total" fill="var(--color-success)" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="failed" stackId="total" fill="var(--color-failed)" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ChartContainer>
            </CardContent>
          </Card>

          <Card className="border shadow-sm">
            <CardHeader className="py-3 border-b">
              <CardTitle className="text-base font-medium">新增备份存储量</CardTitle>
            </CardHeader>
            <CardContent className="pt-4">
              <ChartContainer config={storageConfig}>
                <AreaChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="day" tickFormatter={(value) => String(value).slice(5)} />
                  <YAxis tickFormatter={(value) => `${value} GB`} />
                  <ChartTooltip
                    content={<ChartTooltipContent formatter={(value) => `${value} GB`} />}
                  />
                  <Area
                    type="monotone"
                    dataKey="sizeGb"
                    stroke="var(--color-sizeGb)"
                    fill="var(--color-sizeGb)"
                    fillOpacity={0.2}
                  />
                </AreaChart>
              </ChartContainer>
            </CardContent>
          </Card>
        </div>
      </div>

      {/* 3. Business Units Grid */}
      <div>
        <h2 className="text-lg font-medium mb-4 flex items-center gap-2">
            <Server className="h-4 w-4 text-muted-foreground" />
            业务单元
        </h2>
        <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3">
            {groups.map((group) => (
                <Card key={group.name} className="overflow-hidden border shadow-sm hover:shadow-md transition-shadow">
                    <CardHeader className="bg-muted/30 py-3 border-b flex flex-row items-center justify-between space-y-0">
                        <CardTitle className="text-base font-medium">{group.name}</CardTitle>
                        <Badge variant={group.status === 'healthy' ? 'default' : group.status === 'warning' ? 'secondary' : 'destructive'} 
                            className={`capitalize ${group.status === 'healthy' ? 'bg-green-100 text-green-700 hover:bg-green-100' : 
                                       group.status === 'warning' ? 'bg-amber-100 text-amber-700 hover:bg-amber-100' : ''}`}>
                            {group.status === 'healthy' ? '健康' : group.status === 'warning' ? '警告' : '危急'}
                        </Badge>
                    </CardHeader>
                    <CardContent className="p-0">
                        <div className="divide-y">
                            {group.nodes.map((node) => (
                                <div key={node.name} className="flex items-center justify-between p-4 hover:bg-muted/5 transition-colors">
                                    <div className="flex items-center gap-3">
                                        <div className={`w-2 h-2 rounded-full ${
                                            node.status === 'success' ? 'bg-green-500' : 
                                            node.status === 'warning' ? 'bg-amber-500' : 'bg-red-500'
                                        }`} />
                                        <div className="flex flex-col">
                                            <span className="text-sm font-medium text-foreground">{node.name}</span>
                                            <span className="text-xs text-muted-foreground flex items-center gap-1">
                                                <Clock className="h-3 w-3" /> {node.last_backup}
                                            </span>
                                        </div>
                                    </div>
                                    <div className="text-right">
                                        <span className="text-xs font-mono bg-secondary px-1.5 py-0.5 rounded text-secondary-foreground">
                                            {node.storage_usage}
                                        </span>
                                    </div>
                                </div>
                            ))}
                        </div>
                    </CardContent>
                </Card>
            ))}
        </div>
      </div>

      {/* 4. Footer / Status Line */}
      <div className="border-t pt-6 mt-8 flex justify-between items-center text-xs text-muted-foreground">
        <div className="flex gap-4">
            <span className="flex items-center gap-1"><Shield className="h-3 w-3" /> 数据策略: 严格</span>
            <span className="flex items-center gap-1"><Database className="h-3 w-3" /> 保留周期: 90 天</span>
        </div>
        <div>
            最后更新: {new Date().toLocaleTimeString()}
        </div>
      </div>
      {error && <div className="text-xs text-destructive">{error}</div>}
    </div>
  );
}
