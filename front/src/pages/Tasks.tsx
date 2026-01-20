import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Activity, CheckCircle2, XCircle, Loader2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { getStatusColor } from "@/lib/mock-data";
import { toast } from "sonner";
import { useLocation } from "wouter";

type TaskStatus = "running" | "completed" | "failed" | "queued" | "canceled" | "timeout" | "canceling";

const RANGE_OPTIONS = [
  { value: "30", label: "最近30天", days: 30 },
  { value: "90", label: "最近90天", days: 90 },
  { value: "180", label: "最近180天", days: 180 },
];

type TaskItem = {
  id: string;
  type: "restore";
  status: TaskStatus;
  progress: number;
  message: string;
  detail?: string;
  messageFull?: string;
  detailFull?: string;
  logTail?: string;
  file?: string;
  time: string;
  sortKey: string;
  stage?: string;
  executor?: string;
  heartbeatTime?: string;
};

type EventRecord = {
  event_time?: string;
  type?: string;
  status?: string;
  task_id?: string;
  executor?: string;
  payload?: {
    message?: string;
    error_tail?: string;
    output_tail?: string;
    log_tail?: string;
    docker_log_tail?: string;
    backup_file?: string;
    file?: string;
    stage?: string;
    progress?: number;
    connection?: ConnectionInfo;
    start_time?: string;
    end_time?: string;
    time?: string;
    heartbeat_time?: string;
  };
};

type ConnectionInfo = {
  host?: string;
  port?: number | string;
  access_host?: string;
  access_port?: number | string;
  container?: string;
  user?: string;
  password_hint?: string;
  mysql_cli?: string;
};

function normalizeStatus(status?: string): TaskStatus {
  const value = String(status || "").toLowerCase();
  if (["cancel_requested"].includes(value)) return "canceling";
  if (["canceled", "cancelled"].includes(value)) return "canceled";
  if (["timeout"].includes(value)) return "timeout";
  if (["running"].includes(value)) return "running";
  if (["queued", "pending"].includes(value)) return "queued";
  if (["success", "ok", "completed", "done"].includes(value)) return "completed";
  if (["failed", "error"].includes(value)) return "failed";
  return "queued";
}

function progressFromStatus(status: TaskStatus) {
  if (status === "completed") return 100;
  if (status === "failed") return 100;
  if (status === "canceled") return 100;
  if (status === "timeout") return 100;
  if (status === "canceling") return 60;
  if (status === "running") return 60;
  return 10;
}

function normalizeProgress(value?: number) {
  if (value === null || value === undefined) return null;
  const num = Number(value);
  if (Number.isNaN(num)) return null;
  if (num < 0) return 0;
  if (num > 100) return 100;
  return Math.round(num);
}

function statusLabel(status: TaskStatus) {
  switch (status) {
    case "completed":
      return "已完成";
    case "failed":
      return "失败";
    case "queued":
      return "排队中";
    case "running":
      return "进行中";
    case "canceling":
      return "撤销中";
    case "canceled":
      return "已取消";
    case "timeout":
      return "超时";
    default:
      return "排队中";
  }
}

function pickEventTime(event: EventRecord) {
  return (
    event.event_time ||
    event.payload?.end_time ||
    event.payload?.start_time ||
    event.payload?.time ||
    ""
  );
}

function trimValue(value: string, max = 240) {
  if (value.length <= max) return value;
  return `${value.slice(0, max)}...`;
}

function formatDateTime(date: Date) {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function subtractDays(date: Date, days: number) {
  const next = new Date(date);
  next.setDate(date.getDate() - days);
  return next;
}

function formatConnectionInfo(connection?: ConnectionInfo) {
  if (!connection) return "";
  const lines: string[] = [];
  const normalizePort = (value?: number | string) => {
    const text = String(value ?? "").trim();
    return !text || text === "0" ? "" : text;
  };
  const accessHost = String(connection.access_host || "").trim();
  const accessPort = normalizePort(connection.access_port);
  const bindHost = String(connection.host || "").trim();
  const bindPort = normalizePort(connection.port);
  const hasAccess = Boolean(accessHost);
  const hasBind = Boolean(bindHost || bindPort);
  if (hasAccess) {
    lines.push(`连接地址: ${accessHost}${accessPort ? `:${accessPort}` : ""}`);
  } else if (hasBind) {
    lines.push(`连接地址: ${bindHost}${bindPort ? `:${bindPort}` : ""}`);
  }
  if (hasAccess && hasBind && (accessHost !== bindHost || accessPort !== bindPort)) {
    lines.push(`绑定地址: ${bindHost}${bindPort ? `:${bindPort}` : ""}`);
  }
  if (connection.container) {
    lines.push(`容器: ${connection.container}`);
  }
  if (connection.user) {
    lines.push(`用户: ${connection.user}`);
  }
  if (connection.password_hint) {
    lines.push(`密码提示: ${connection.password_hint}`);
  }
  if (connection.mysql_cli) {
    lines.push(`命令: ${connection.mysql_cli}`);
  }
  return lines.join("\n");
}

function pickTaskMessage(payload?: EventRecord["payload"]) {
  const message = String(payload?.message || "").trim();
  const errorTail = String(payload?.error_tail || payload?.output_tail || "").trim();
  const dockerTail = String(payload?.docker_log_tail || "").trim();
  const stage = String(payload?.stage || "").trim();
  const connectionInfo = formatConnectionInfo(payload?.connection);
  const messageFull = message || errorTail || (stage ? `stage: ${stage}` : "");
  const detailParts: string[] = [];
  if (errorTail && errorTail !== messageFull) {
    detailParts.push(errorTail);
  }
  if (dockerTail) {
    detailParts.push(`docker logs:\n${dockerTail}`);
  }
  if (connectionInfo) {
    detailParts.push(connectionInfo);
  }
  const detailFull = detailParts.join("\n\n");
  return {
    message: messageFull ? trimValue(messageFull, 400) : "",
    detail: detailFull ? trimValue(detailFull, 400) : "",
    messageFull: messageFull || "",
    detailFull,
  };
}

export default function Tasks() {
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [statusTab, setStatusTab] = useState("all");
  const [rangeDays, setRangeDays] = useState("30");
  const [location] = useLocation();
  const [focusTaskId, setFocusTaskId] = useState("");

  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = {
      all: tasks.length,
      queued: 0,
      running: 0,
      failed: 0,
      completed: 0,
      canceled: 0,
      timeout: 0,
      canceling: 0,
    };
    tasks.forEach((task) => {
      counts[task.status] = (counts[task.status] || 0) + 1;
    });
    counts.running += counts.canceling || 0;
    return counts;
  }, [tasks]);

  const visibleTasks = useMemo(() => {
    if (statusTab === "all") return tasks;
    if (statusTab === "running") {
      return tasks.filter((task) => task.status === "running" || task.status === "canceling");
    }
    return tasks.filter((task) => task.status === statusTab);
  }, [tasks, statusTab]);

  useEffect(() => {
    const query = location.split("?")[1] || "";
    const params = new URLSearchParams(query);
    const taskId = params.get("task_id") || "";
    setFocusTaskId(taskId);
    if (taskId) {
      setExpanded((prev) => ({ ...prev, [taskId]: true }));
    }
  }, [location]);

  useEffect(() => {
    if (!focusTaskId) return;
    const target = document.getElementById(`task-${focusTaskId}`);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [focusTaskId, tasks]);

  const loadTasks = async () => {
    try {
      const days = Number(rangeDays);
      const now = new Date();
      const startTime = Number.isFinite(days) && days > 0 ? formatDateTime(subtractDays(now, days)) : "";
      const endTime = formatDateTime(now);
      const res = await api.get("/api/events", {
        params: {
          event_type: "restore",
          limit: 500,
          start_time: startTime,
          end_time: endTime,
        },
      });
      const events = (res.data?.items || []) as EventRecord[];
      const map = new Map<string, TaskItem>();
      const runningMap = new Map<string, TaskItem>();
      events.forEach((event) => {
        if (!event.task_id) return;
        const time = pickEventTime(event);
        const status = normalizeStatus(event.status);
        const info = pickTaskMessage(event.payload);
        const progressValue = normalizeProgress(event.payload?.progress);
        const stage = String(event.payload?.stage || "").trim();
        const heartbeatTime = String(event.payload?.heartbeat_time || "").trim();
        const executor = String(event.executor || "").trim();
        const item: TaskItem = {
          id: event.task_id,
          type: "restore",
          status,
          progress: progressValue ?? progressFromStatus(status),
          message: info.message,
          detail: info.detail,
          messageFull: info.messageFull,
          detailFull: info.detailFull,
          logTail: event.payload?.log_tail || "",
          file: event.payload?.backup_file || event.payload?.file || "",
          time,
          sortKey: time,
          stage,
          executor,
          heartbeatTime,
        };
        const current = map.get(event.task_id);
        if (!current || time >= current.sortKey) {
          map.set(event.task_id, item);
        }
        if (status === "running") {
          const runningCurrent = runningMap.get(event.task_id);
          if (!runningCurrent || time >= runningCurrent.sortKey) {
            runningMap.set(event.task_id, item);
          }
        }
      });
      const merged = Array.from(map.values()).map((task) => {
        const running = runningMap.get(task.id);
        if (!running) return task;
        const useFallback = task.status === "queued" || task.status === "canceling";
        const mergedTask = { ...task };
        if (useFallback) {
          if (!mergedTask.stage && running.stage) mergedTask.stage = running.stage;
          if (!mergedTask.logTail && running.logTail) mergedTask.logTail = running.logTail;
          if (!mergedTask.file && running.file) mergedTask.file = running.file;
          if (!mergedTask.executor && running.executor) mergedTask.executor = running.executor;
          if (!mergedTask.heartbeatTime && running.heartbeatTime) mergedTask.heartbeatTime = running.heartbeatTime;
          if (mergedTask.progress <= progressFromStatus(task.status) && running.progress > mergedTask.progress) {
            mergedTask.progress = running.progress;
          }
        }
        return mergedTask;
      });
      setTasks(merged.sort((a, b) => b.sortKey.localeCompare(a.sortKey)));
      setError("");
    } catch (err) {
      setError("任务数据加载失败");
    }
  };

  useEffect(() => {
    loadTasks();
    const timer = setInterval(loadTasks, 5000);
    return () => clearInterval(timer);
  }, [rangeDays]);

  const handleCancel = (task: TaskItem) => {
    const confirmed = window.confirm(`确认撤销任务 ${task.id} 吗？正在执行的任务将被停止并清理。`);
    if (!confirmed) return;
    toast.promise(
      api.post(`/api/tasks/${task.id}/cancel`, {
        message: `ui cancel ${task.id}`,
        reason: "ui cancel",
        cancel_by: "ui",
      }),
      {
        loading: "正在提交撤销请求...",
        success: "撤销请求已提交",
        error: "撤销请求失败",
      }
    );
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-3xl font-mono font-bold text-primary tracking-tight">任务监控</h1>
        <p className="text-muted-foreground mt-1">实时追踪后台作业执行进度，重点关注恢复演练任务。</p>
      </div>

      <div className="flex flex-col gap-3">
        <Tabs value={statusTab} onValueChange={setStatusTab} className="w-full">
          <TabsList className="w-full justify-start border-b rounded-none h-auto p-0 bg-transparent">
            <TabsTrigger value="all" className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary">
              全部 ({statusCounts.all})
            </TabsTrigger>
            <TabsTrigger value="queued" className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary">
              排队 ({statusCounts.queued || 0})
            </TabsTrigger>
            <TabsTrigger value="running" className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary">
              进行中 ({statusCounts.running || 0})
            </TabsTrigger>
            <TabsTrigger value="failed" className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary">
              失败 ({statusCounts.failed || 0})
            </TabsTrigger>
            <TabsTrigger value="completed" className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary">
              完成 ({statusCounts.completed || 0})
            </TabsTrigger>
            <TabsTrigger value="canceled" className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary">
              已取消 ({statusCounts.canceled || 0})
            </TabsTrigger>
            <TabsTrigger value="timeout" className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary">
              超时 ({statusCounts.timeout || 0})
            </TabsTrigger>
          </TabsList>
        </Tabs>
        <div className="flex items-center gap-2">
          <Select value={rangeDays} onValueChange={setRangeDays}>
            <SelectTrigger className="h-9 w-36">
              <SelectValue placeholder="时间范围" />
            </SelectTrigger>
            <SelectContent>
              {RANGE_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      <div className="grid gap-4">
        {visibleTasks.map((task) => (
          <Card
            key={task.id}
            id={`task-${task.id}`}
            className={`border-border bg-card overflow-hidden ${
              task.id === focusTaskId ? "ring-2 ring-primary/60" : ""
            }`}
          >
            <div className="p-6">
              <div className="flex justify-between items-start mb-4">
                <div className="flex items-center gap-3">
                  <div
                    className={`p-2 rounded-full ${
                      task.status === "running"
                        ? "bg-blue-500/10 text-blue-500"
                        : task.status === "completed"
                        ? "bg-green-500/10 text-green-500"
                        : task.status === "failed"
                        ? "bg-red-500/10 text-red-500"
                        : task.status === "timeout"
                        ? "bg-orange-500/10 text-orange-500"
                        : task.status === "canceled"
                        ? "bg-slate-500/10 text-slate-500"
                        : "bg-amber-500/10 text-amber-500"
                    }`}
                  >
                    {task.status === "running" ? (
                      <Loader2 className="h-5 w-5 animate-spin" />
                    ) : task.status === "completed" ? (
                      <CheckCircle2 className="h-5 w-5" />
                    ) : task.status === "failed" || task.status === "timeout" || task.status === "canceled" ? (
                      <XCircle className="h-5 w-5" />
                    ) : (
                      <Activity className="h-5 w-5" />
                    )}
                  </div>
                  <div>
                    <h3 className="font-medium text-lg flex items-center gap-2">
                      <span className="capitalize">恢复演练</span>
                      <span className="font-mono text-xs text-muted-foreground">#{String(task.id).toUpperCase()}</span>
                    </h3>
                    <p className="text-muted-foreground text-sm">{task.message || "-"}</p>
                    {task.file && (
                      <p className="text-muted-foreground text-xs font-mono break-all">{task.file}</p>
                    )}
                    {task.detail && (
                      <p className="text-muted-foreground text-xs font-mono break-all">{task.detail}</p>
                    )}
                    {(task.status === "failed" || task.status === "completed" || task.status === "timeout" || task.status === "canceled") && task.detailFull && (
                      <button
                        className="mt-2 text-xs text-primary hover:underline"
                        onClick={() =>
                          setExpanded((prev) => ({
                            ...prev,
                            [task.id]: !prev[task.id],
                          }))
                        }
                      >
                        {expanded[task.id] ? "收起详情" : "查看详情"}
                      </button>
                    )}
                    {expanded[task.id] && (task.detailFull || task.messageFull) && (
                      <div className="mt-2 rounded-md border border-border bg-muted/40 p-3 text-xs font-mono whitespace-pre-wrap break-words">
                        {task.detailFull || task.messageFull}
                      </div>
                    )}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Badge
                    variant="outline"
                    className={`capitalize ${getStatusColor(
                      task.status === "completed"
                        ? "success"
                        : task.status === "queued"
                        ? "warning"
                        : task.status === "canceling"
                        ? "cancel_requested"
                        : task.status
                    )}`}
                  >
                    {statusLabel(task.status)}
                  </Badge>
                  {(task.status === "queued" || task.status === "running" || task.status === "canceling") && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={task.status === "canceling"}
                      onClick={() => handleCancel(task)}
                    >
                      撤销
                    </Button>
                  )}
                </div>
              </div>

              <div className="space-y-2">
                <div className="flex justify-between text-xs text-muted-foreground">
                  <span>进度</span>
                  <span>{task.progress}%</span>
                </div>
                <Progress
                  value={task.progress}
                  className={`h-2 ${task.status === "failed" ? "[&>div]:bg-destructive" : "[&>div]:bg-primary"}`}
                />
                {task.stage && (
                  <div className="text-xs text-muted-foreground">阶段：{task.stage}</div>
                )}
                {task.executor && (
                  <div className="text-xs text-muted-foreground">执行器：{task.executor}</div>
                )}
                {task.heartbeatTime && (
                  <div className="text-xs text-muted-foreground">最后心跳：{task.heartbeatTime}</div>
                )}
              </div>
            </div>
            {(task.status === "running" || task.status === "canceling") && (
              <div className="bg-primary/5 px-6 py-2 border-t border-primary/10 text-xs text-primary font-mono">
                {task.logTail ? (
                  <pre className="whitespace-pre-wrap break-words">{task.logTail}</pre>
                ) : (
                  <div className="flex items-center gap-2">
                    <Activity className="h-3 w-3 animate-pulse" />
                    处理中...
                  </div>
                )}
              </div>
            )}
          </Card>
        ))}
        {error && <div className="text-xs text-destructive">{error}</div>}
      </div>
    </div>
  );
}
