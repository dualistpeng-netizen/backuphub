import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Folder, FileText, Download, FolderOpen, Package, ChevronRight, Home } from "lucide-react";
import { Breadcrumb, BreadcrumbItem, BreadcrumbLink, BreadcrumbList, BreadcrumbSeparator } from "@/components/ui/breadcrumb";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Checkbox } from "@/components/ui/checkbox";
import { api, buildApiUrl } from "@/lib/api";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type AssetEntry = {
  name: string;
  is_dir: boolean;
  size?: string;
  date?: string;
};

type NodeOption = {
  label: string;
  url: string;
};

type AppConfig = {
  groups?: { name?: string; nodes?: { name?: string; url?: string }[] }[];
};

function normalizeUrl(url: string) {
  return url.endsWith("/") ? url : `${url}/`;
}

export default function Assets() {
  const [currentPath, setCurrentPath] = useState<string[]>([]);
  const [selectedFiles, setSelectedFiles] = useState<string[]>([]);
  const [nodes, setNodes] = useState<NodeOption[]>([]);
  const [nodeUrl, setNodeUrl] = useState<string | undefined>(undefined);
  const [entries, setEntries] = useState<AssetEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const currentPathStr = useMemo(() => currentPath.join("/"), [currentPath]);
  const apiPath = currentPathStr ? `/${currentPathStr}/` : "/";
  const selectableNames = useMemo(
    () => entries.filter((entry) => !entry.is_dir).map((entry) => entry.name),
    [entries]
  );
  const selectedInView = useMemo(
    () => selectedFiles.filter((name) => selectableNames.includes(name)),
    [selectedFiles, selectableNames]
  );
  const allSelected = selectableNames.length > 0 && selectedInView.length === selectableNames.length;
  const someSelected = selectedInView.length > 0 && selectedInView.length < selectableNames.length;

  const handleNavigate = (folderName: string) => {
    setCurrentPath([...currentPath, folderName]);
    setSelectedFiles([]);
  };

  const handleUp = () => {
    setCurrentPath(currentPath.slice(0, -1));
    setSelectedFiles([]);
  };

  const toggleSelect = (name: string) => {
    if (selectedFiles.includes(name)) {
      setSelectedFiles(selectedFiles.filter((f) => f !== name));
    } else {
      setSelectedFiles([...selectedFiles, name]);
    }
  };

  const toggleSelectAll = (checked: boolean | "indeterminate") => {
    if (checked) {
      setSelectedFiles(selectableNames);
    } else {
      setSelectedFiles([]);
    }
  };

  const buildFileUrl = (name: string) => {
    if (!nodeUrl) return "";
    const base = normalizeUrl(nodeUrl);
    const rel = currentPathStr ? `${currentPathStr.replace(/\/+$/, "")}/` : "";
    return `${base}${rel}${name}`;
  };

  const loadConfig = async () => {
    try {
      const res = await api.get("/api/config");
      const data = (res.data || {}) as AppConfig;
      const options: NodeOption[] = [];
      (data.groups || []).forEach((group) => {
        (group.nodes || []).forEach((node) => {
          if (!node.url) return;
          const label = `${group.name || "未命名分组"} / ${node.name || node.url}`;
          options.push({ label, url: node.url });
        });
      });
      setNodes(options);
      setNodeUrl((current) => {
        if (current && options.some((option) => option.url === current)) {
          return current;
        }
        return options[0]?.url;
      });
    } catch (err) {
      setError("配置加载失败");
    }
  };

  const loadEntries = async () => {
    if (!nodeUrl) return;
    setLoading(true);
    setError("");
    try {
      const res = await api.get("/api/list", {
        params: { url: nodeUrl, path: apiPath },
      });
      setEntries((res.data?.entries || []) as AssetEntry[]);
    } catch (err) {
      setError("目录加载失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadConfig();
  }, []);

  useEffect(() => {
    loadEntries();
  }, [nodeUrl, apiPath]);

  const handleBatchZip = async () => {
    if (selectedFiles.length === 0) return;
    const urls = selectedFiles.map((name) => buildFileUrl(name)).filter(Boolean);
    if (urls.length === 0) {
      toast.error("未选择有效文件");
      return;
    }
    try {
      const res = await api.post("/api/batch_zip_task", { urls });
      const taskId = res.data?.taskId;
      if (!taskId) {
        toast.error("打包任务创建失败");
        return;
      }
      toast.info(`打包任务已创建: ${taskId}`);
      const poll = setInterval(async () => {
        try {
          const statusRes = await api.get(`/api/zip_status/${taskId}`);
          const status = statusRes.data?.status;
          if (status === "completed") {
            clearInterval(poll);
            const file = statusRes.data?.file;
            if (file) {
              window.location.href = buildApiUrl(`/downloads/${file}`);
            }
            setSelectedFiles([]);
            toast.success("打包完成");
          } else if (status === "failed") {
            clearInterval(poll);
            toast.error("打包失败");
          }
        } catch (pollErr) {
          clearInterval(poll);
          toast.error("打包状态查询失败");
        }
      }, 2000);
    } catch (err) {
      toast.error("打包任务创建失败");
    }
  };

  const handleDownload = (name: string) => {
    const url = buildFileUrl(name);
    if (!url) return;
    window.location.href = buildApiUrl(`/api/proxy_download?file_url=${encodeURIComponent(url)}`);
  };

  return (
    <div className="space-y-6 h-[calc(100vh-140px)] flex flex-col">
      <div className="flex justify-between items-center flex-wrap gap-3">
        <div>
          <h1 className="text-3xl font-mono font-bold text-primary tracking-tight">数据资产</h1>
          <p className="text-muted-foreground mt-1">浏览远程存储节点，支持批量打包下载与校验。</p>
        </div>
        <div className="flex items-center gap-3">
          <Select value={nodeUrl} onValueChange={(value) => setNodeUrl(value)}>
            <SelectTrigger className="min-w-[220px]">
              <SelectValue placeholder="选择节点" />
            </SelectTrigger>
            <SelectContent>
              {nodes.map((node) => (
                <SelectItem key={node.url} value={node.url}>
                  {node.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            onClick={handleBatchZip}
            disabled={selectedFiles.length === 0}
            className="bg-primary text-primary-foreground"
          >
            <Package className="mr-2 h-4 w-4" /> 批量打包下载 ({selectedFiles.length})
          </Button>
        </div>
      </div>

      <Card className="flex-1 border-border bg-card flex flex-col overflow-hidden">
        <CardHeader className="py-3 border-b border-border bg-muted/20">
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="icon" onClick={() => setCurrentPath([])} disabled={currentPath.length === 0}>
              <Home className="h-4 w-4" />
            </Button>
            <Breadcrumb>
              <BreadcrumbList>
                <BreadcrumbItem>
                  <BreadcrumbLink onClick={() => setCurrentPath([])} className="cursor-pointer hover:text-primary">
                    根目录
                  </BreadcrumbLink>
                </BreadcrumbItem>
                {currentPath.map((folder, index) => (
                  <div key={folder} className="flex items-center">
                    <BreadcrumbSeparator>
                      <ChevronRight className="h-3.5 w-3.5" />
                    </BreadcrumbSeparator>
                    <BreadcrumbItem>
                      <BreadcrumbLink
                        onClick={() => setCurrentPath(currentPath.slice(0, index + 1))}
                        className={`cursor-pointer ${index === currentPath.length - 1 ? "text-foreground font-medium" : "hover:text-primary"}`}
                      >
                        {folder}
                      </BreadcrumbLink>
                    </BreadcrumbItem>
                  </div>
                ))}
              </BreadcrumbList>
            </Breadcrumb>
          </div>
        </CardHeader>
        <CardContent className="p-0 flex-1 overflow-auto">
          <Table>
            <TableHeader>
              <TableRow className="bg-muted/10 hover:bg-muted/10">
                <TableHead className="w-[50px]">
                  <Checkbox
                    checked={allSelected ? true : someSelected ? "indeterminate" : false}
                    onCheckedChange={toggleSelectAll}
                    disabled={selectableNames.length === 0}
                    aria-label="全选"
                  />
                </TableHead>
                <TableHead>名称</TableHead>
                <TableHead className="w-[150px]">大小</TableHead>
                <TableHead className="w-[200px]">修改时间</TableHead>
                <TableHead className="w-[100px] text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {currentPath.length > 0 && (
                <TableRow className="hover:bg-muted/20 cursor-pointer" onClick={handleUp}>
                  <TableCell></TableCell>
                  <TableCell className="font-medium flex items-center gap-2 text-muted-foreground">
                    <FolderOpen className="h-4 w-4" /> ..
                  </TableCell>
                  <TableCell>-</TableCell>
                  <TableCell>-</TableCell>
                  <TableCell></TableCell>
                </TableRow>
              )}
              {entries.map((asset, i) => (
                <TableRow key={`${asset.name}-${i}`} className="hover:bg-muted/20 group">
                  <TableCell>
                    {!asset.is_dir && (
                      <Checkbox checked={selectedFiles.includes(asset.name)} onCheckedChange={() => toggleSelect(asset.name)} />
                    )}
                  </TableCell>
                  <TableCell>
                    <div
                      className="flex items-center gap-2 cursor-pointer select-none"
                      onClick={() => (asset.is_dir ? handleNavigate(asset.name) : toggleSelect(asset.name))}
                    >
                      {asset.is_dir ? (
                        <Folder className="h-4 w-4 text-primary fill-primary/20" />
                      ) : (
                        <FileText className="h-4 w-4 text-muted-foreground" />
                      )}
                      <span className={asset.is_dir ? "font-medium text-foreground" : "text-muted-foreground"}>
                        {asset.name}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell className="font-mono text-sm">{asset.size || "-"}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">{asset.date || "-"}</TableCell>
                  <TableCell className="text-right">
                    {!asset.is_dir && (
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8 opacity-0 group-hover:opacity-100 transition-opacity"
                        onClick={() => handleDownload(asset.name)}
                      >
                        <Download className="h-4 w-4" />
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {loading && <div className="text-xs text-muted-foreground p-4">正在加载目录...</div>}
          {error && <div className="text-xs text-destructive p-4">{error}</div>}
        </CardContent>
      </Card>
    </div>
  );
}
