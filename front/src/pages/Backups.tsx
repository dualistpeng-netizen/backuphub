import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { ButtonGroup } from "@/components/ui/button-group";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Download, Search, Database, FileArchive, ShieldCheck, RotateCcw } from "lucide-react";
import { toast } from "sonner";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { getStatusColor } from "@/lib/mock-data";

type BackupSummary = {
  backup_id: string;
  env?: string;
  mysql_version?: string;
  latest_backup?: {
    status?: string;
    event_time?: string;
    file?: string;
    size?: number;
  };
  latest_file?: {
    file_name?: string;
    size_bytes?: number;
    download_url?: string;
  };
};

type BackupRow = {
  backup_id: string;
  biz_line: string;
  instance_name: string;
  env: string;
  type: "backup";
  time: string;
  status: "success" | "failed" | "running" | "warning";
  size?: string;
  file?: string;
  download_url?: string;
};

type ConfigNode = {
  name?: string;
  backup_id?: string;
  env?: string;
};

type ConfigGroup = {
  name?: string;
  nodes?: ConfigNode[];
};

function formatBytes(size?: number) {
  if (!size || size <= 0) return "-";
  const gb = size / (1024 ** 3);
  if (gb >= 1) return `${gb.toFixed(2)} GB`;
  const mb = size / (1024 ** 2);
  return `${mb.toFixed(2)} MB`;
}

function normalizeStatus(value?: string): BackupRow["status"] {
  const status = String(value || "").toLowerCase();
  if (["success", "ok", "completed", "done"].includes(status)) return "success";
  if (["failed", "error"].includes(status)) return "failed";
  if (["running"].includes(status)) return "running";
  if (["queued", "pending"].includes(status)) return "warning";
  return "warning";
}

export default function Backups() {
  const [rows, setRows] = useState<BackupRow[]>([]);
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  const [envFilter, setEnvFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [groupOrder, setGroupOrder] = useState<string[]>([]);

  const filteredRows = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    if (!keyword) return rows;
    return rows.filter((row) => {
      return (
        row.backup_id.toLowerCase().includes(keyword) ||
        row.instance_name.toLowerCase().includes(keyword) ||
        row.biz_line.toLowerCase().includes(keyword) ||
        (row.file || "").toLowerCase().includes(keyword) ||
        row.env.toLowerCase().includes(keyword)
      );
    });
  }, [rows, search]);

  const visibleRows = useMemo(() => {
    return filteredRows.filter((row) => {
      if (envFilter !== "all" && row.env !== envFilter) return false;
      if (statusFilter !== "all" && row.status !== statusFilter) return false;
      return true;
    });
  }, [filteredRows, envFilter, statusFilter]);

  const groupedRows = useMemo(() => {
    const map = new Map<string, BackupRow[]>();
    groupOrder.forEach((name) => map.set(name, []));
    visibleRows.forEach((row) => {
      const key = row.biz_line || "未分配业务线";
      if (!map.has(key)) {
        map.set(key, []);
      }
      map.get(key)?.push(row);
    });
    return Array.from(map.entries()).filter(([, items]) => items.length > 0);
  }, [visibleRows, groupOrder]);

  const envOptions = useMemo(() => {
    const values = new Set<string>();
    rows.forEach((row) => {
      if (row.env) {
        values.add(row.env);
      }
    });
    return Array.from(values.values());
  }, [rows]);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const [backupRes, configRes] = await Promise.all([
          api.get("/api/backups", { params: { limit: 500 } }),
          api.get("/api/config"),
        ]);
        if (!active) return;
        const items = (backupRes.data?.items || []) as BackupSummary[];
        const groups = (configRes.data?.groups || []) as ConfigGroup[];
        const order: string[] = [];
        const nodeMap = new Map<string, { bizLine: string; instance: string; env?: string }>();
        groups.forEach((group) => {
          const name = String(group?.name || "").trim();
          if (!name) return;
          order.push(name);
          const nodes = Array.isArray(group?.nodes) ? group.nodes : [];
          nodes.forEach((node) => {
            const backupId = String(node?.backup_id || "").trim();
            if (!backupId) return;
            nodeMap.set(backupId, {
              bizLine: name,
              instance: String(node?.name || backupId),
              env: String(node?.env || "").trim(),
            });
          });
        });
        const mapped = items
          .map((item) => {
            if (!item.backup_id) return null;
            const backup = item.latest_backup || {};
            const file = item.latest_file || {};
            const mapping = nodeMap.get(item.backup_id);
            const bizLine = mapping?.bizLine || "未分配业务线";
            const instance = mapping?.instance || item.backup_id;
            const envValue = mapping?.env || item.env || "-";
            return {
              backup_id: item.backup_id,
              biz_line: bizLine,
              instance_name: instance,
              env: envValue,
              type: "backup",
              time: backup.event_time || "-",
              status: normalizeStatus(backup.status),
              size: formatBytes(backup.size || file.size_bytes),
              file: backup.file || file.file_name,
              download_url: file.download_url,
            } as BackupRow;
          })
          .filter(Boolean) as BackupRow[];
        setRows(mapped);
        setGroupOrder(order);
      } catch (err) {
        if (!active) return;
        setError("备份数据加载失败");
      }
    };
    load();
    return () => {
      active = false;
    };
  }, []);

  const handleDownload = (row: BackupRow) => {
    if (!row.download_url) {
      toast.error("暂无可用下载链接");
      return;
    }
    window.location.href = row.download_url;
  };

  const handleVerify = (id: string) => {
    toast.promise(
      api.post("/api/tasks/verify", {
        backup_id: id,
        message: `ui verify ${id}`,
      }),
      {
        loading: `正在创建校验任务 (目标: ${id})...`,
        success: "校验任务已提交",
        error: "校验任务创建失败",
      }
    );
  };

  const handleRestore = (id: string) => {
    const confirmed = window.confirm(`确定要还原 ${id} 吗？该操作将覆盖目标实例数据。`);
    if (!confirmed) return;
    toast.promise(
      api.post("/api/tasks/restore", {
        backup_id: id,
        mode: "overwrite",
        message: `ui restore overwrite ${id}`,
      }),
      {
        loading: `正在创建还原任务 (目标: ${id})...`,
        success: "还原任务已提交",
        error: "还原任务创建失败",
      }
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
        <div>
          <h1 className="text-3xl font-mono font-bold text-primary tracking-tight">备份归档</h1>
          <p className="text-muted-foreground mt-1">管理全网数据快照，支持按需回滚与合规性下载。</p>
        </div>
      </div>

      <Card className="border-border bg-card">
        <CardHeader className="pb-3">
          <div className="flex flex-col md:flex-row justify-between gap-4">
            <CardTitle className="text-lg flex items-center gap-2">
              <FileArchive className="h-5 w-5 text-primary" />
              归档列表 ({visibleRows.length})
            </CardTitle>
            <div className="flex items-center gap-2">
              <div className="relative w-64">
                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  placeholder="搜索归档..."
                  className="pl-9 h-9 bg-background/50 border-border"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </div>
              <Select value={envFilter} onValueChange={setEnvFilter}>
                <SelectTrigger className="h-9 w-32">
                  <SelectValue placeholder="环境" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部环境</SelectItem>
                  {envOptions.map((env) => (
                    <SelectItem key={env} value={env}>
                      {env}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Select value={statusFilter} onValueChange={setStatusFilter}>
                <SelectTrigger className="h-9 w-32">
                  <SelectValue placeholder="状态" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部状态</SelectItem>
                  <SelectItem value="success">成功</SelectItem>
                  <SelectItem value="failed">失败</SelectItem>
                  <SelectItem value="running">进行中</SelectItem>
                  <SelectItem value="warning">排队中</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <div className="space-y-6">
            {groupedRows.map(([groupName, items]) => (
              <div key={groupName} className="space-y-3">
                <div className="flex items-center gap-2 text-sm font-medium">
                  <span className="text-primary">{groupName}</span>
                  <Badge variant="secondary" className="text-[10px]">
                    {items.length} 项
                  </Badge>
                </div>
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent border-border">
                      <TableHead>实例 / 备份ID</TableHead>
                      <TableHead>环境</TableHead>
                      <TableHead>类型</TableHead>
                      <TableHead>大小</TableHead>
                      <TableHead>完成时间</TableHead>
                      <TableHead>状态</TableHead>
                      <TableHead className="text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((backup) => (
                      <TableRow key={backup.backup_id} className="group hover:bg-muted/30 border-border">
                        <TableCell className="font-mono text-xs font-medium text-foreground">
                          <div className="flex flex-col">
                            <span className="font-sans text-sm">{backup.instance_name}</span>
                            <span className="text-[10px] text-muted-foreground">{backup.backup_id}</span>
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge variant="secondary" className="font-mono text-[10px] bg-secondary/50 text-secondary-foreground">
                            {backup.env}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-2">
                            <Database className="h-3 w-3" />
                            <span className="capitalize text-sm">备份</span>
                          </div>
                        </TableCell>
                        <TableCell className="font-mono text-sm">{backup.size || "-"}</TableCell>
                        <TableCell className="text-muted-foreground text-sm">{backup.time}</TableCell>
                        <TableCell>
                          <Badge variant="outline" className={`text-[10px] h-5 px-2 capitalize ${getStatusColor(backup.status)}`}>
                            {backup.status === "success"
                              ? "成功"
                              : backup.status === "failed"
                              ? "失败"
                              : backup.status === "warning"
                              ? "排队"
                              : "进行中"}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right">
                          <div className="flex justify-end opacity-80 group-hover:opacity-100 transition-opacity">
                            <ButtonGroup>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => handleDownload(backup)}
                                disabled={!backup.download_url}
                              >
                                <Download className="h-3 w-3" /> 下载
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => handleVerify(backup.backup_id)}
                              >
                                <ShieldCheck className="h-3 w-3" /> 校验
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                className="text-destructive hover:text-destructive hover:bg-destructive/10"
                                onClick={() => handleRestore(backup.backup_id)}
                              >
                                <RotateCcw className="h-3 w-3" /> 还原
                              </Button>
                            </ButtonGroup>
                          </div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ))}
          </div>
          {error && <div className="text-xs text-destructive mt-3">{error}</div>}
        </CardContent>
      </Card>
    </div>
  );
}
