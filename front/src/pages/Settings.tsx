import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Plus, Trash2, Save, Server, Layers } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/lib/api";

type StorageNodeConfig = {
  id?: number;
  name?: string;
  base_url?: string;
  executor?: string;
  access_host?: string;
  access_port?: number | string;
};
type NodeConfig = {
  name?: string;
  env?: string;
  owner?: string;
  backup_id?: string;
  storage_node_id?: number | string;
};
type GroupConfig = { name?: string; nodes?: NodeConfig[] };
type AppConfig = { groups?: GroupConfig[]; storage_nodes?: StorageNodeConfig[]; dashboard?: Record<string, unknown> };

export default function Settings() {
  const [config, setConfig] = useState<AppConfig>({ groups: [] });
  const [activeTab, setActiveTab] = useState("endpoints");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    const loadConfig = async () => {
      try {
        const res = await api.get("/api/config");
        if (!active) return;
        const data = (res.data || {}) as AppConfig;
        data.groups = Array.isArray(data.groups) ? data.groups : [];
        data.storage_nodes = Array.isArray(data.storage_nodes) ? data.storage_nodes : [];
        setConfig(data);
      } catch (err) {
        toast.error("配置加载失败");
      } finally {
        if (active) setLoading(false);
      }
    };
    loadConfig();
    return () => {
      active = false;
    };
  }, []);

  const handleSave = async () => {
    try {
      await api.post("/api/save", config);
      toast.success("配置已成功保存", {
        description: "端点映射表已更新。",
      });
    } catch (err) {
      toast.error("保存失败，请检查后端服务");
    }
  };

  const groups = config.groups || [];
  const storageNodes = config.storage_nodes || [];

  const addGroup = () => {
    setConfig({
      ...config,
      groups: [...groups, { name: "新业务组", nodes: [] }],
    });
  };

  const removeGroup = (idx: number) => {
    const newGroups = [...groups];
    newGroups.splice(idx, 1);
    setConfig({ ...config, groups: newGroups });
  };

  const updateGroupName = (idx: number, name: string) => {
    const newGroups = [...groups];
    newGroups[idx].name = name;
    setConfig({ ...config, groups: newGroups });
  };

  const addNode = (groupIdx: number) => {
    const newGroups = [...groups];
    const nodes = newGroups[groupIdx].nodes || [];
    nodes.push({ name: "新节点", backup_id: "" });
    newGroups[groupIdx].nodes = nodes;
    setConfig({ ...config, groups: newGroups });
  };

  const removeNode = (groupIdx: number, nodeIdx: number) => {
    const newGroups = [...groups];
    const nodes = newGroups[groupIdx].nodes || [];
    nodes.splice(nodeIdx, 1);
    newGroups[groupIdx].nodes = nodes;
    setConfig({ ...config, groups: newGroups });
  };

  const updateNode = (groupIdx: number, nodeIdx: number, field: keyof NodeConfig, value: string) => {
    const newGroups = [...groups];
    const nodes = newGroups[groupIdx].nodes || [];
    nodes[nodeIdx] = { ...nodes[nodeIdx], [field]: value };
    newGroups[groupIdx].nodes = nodes;
    setConfig({ ...config, groups: newGroups });
  };

  const addStorageNode = () => {
    setConfig({
      ...config,
      storage_nodes: [
        ...storageNodes,
        {
          name: "新存储节点",
          base_url: "http://",
          executor: "",
          access_host: "",
          access_port: "",
          id: undefined,
        },
      ],
    });
  };

  const removeStorageNode = (idx: number) => {
    const next = [...storageNodes];
    next.splice(idx, 1);
    setConfig({ ...config, storage_nodes: next });
  };

  const updateStorageNode = (idx: number, field: keyof StorageNodeConfig, value: string) => {
    const next = [...storageNodes];
    next[idx] = { ...next[idx], [field]: value };
    setConfig({ ...config, storage_nodes: next });
  };

  return (
    <div className="space-y-6">
      <div className="flex justify-between items-center">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">系统设置</h1>
          <p className="text-muted-foreground text-sm mt-1">管理服务端点映射与全局配置。</p>
        </div>
        <Button onClick={handleSave} className="bg-primary text-primary-foreground" disabled={loading}>
          <Save className="mr-2 h-4 w-4" /> 保存更改
        </Button>
      </div>

      <Tabs value={activeTab} onValueChange={setActiveTab} className="w-full">
        <TabsList className="w-full justify-start border-b rounded-none h-auto p-0 bg-transparent">
          <TabsTrigger
            value="endpoints"
            className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary data-[state=active]:bg-transparent px-6 py-2"
          >
            端点映射
          </TabsTrigger>
          <TabsTrigger
            value="storage"
            className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary data-[state=active]:bg-transparent px-6 py-2"
          >
            存储节点
          </TabsTrigger>
          <TabsTrigger
            value="advanced"
            className="rounded-none border-b-2 border-transparent data-[state=active]:border-primary data-[state=active]:bg-transparent px-6 py-2"
          >
            JSON 编辑器
          </TabsTrigger>
        </TabsList>

        <TabsContent value="endpoints" className="mt-6 space-y-6">
          {groups.map((group, gIdx) => (
            <Card key={gIdx} className="border shadow-sm">
              <CardHeader className="pb-3 bg-muted/20 border-b flex flex-row items-center justify-between">
                <div className="flex items-center gap-2 flex-1">
                  <Layers className="h-4 w-4 text-muted-foreground" />
                  <Input
                    value={group.name || ""}
                    onChange={(e) => updateGroupName(gIdx, e.target.value)}
                    className="w-[200px] h-8 font-medium bg-transparent border-transparent hover:border-input focus:border-input"
                  />
                </div>
                <Button variant="ghost" size="icon" onClick={() => removeGroup(gIdx)} className="text-muted-foreground hover:text-destructive">
                  <Trash2 className="h-4 w-4" />
                </Button>
              </CardHeader>
              <CardContent className="p-4 space-y-3">
                {(group.nodes || []).map((node, nIdx) => (
                  <div key={nIdx} className="flex gap-3 items-center">
                    <div className="w-8 flex justify-center text-muted-foreground">
                      <Server className="h-4 w-4" />
                    </div>
                    <div className="flex-1 space-y-3">
                      <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                        <div className="space-y-1">
                          <Label className="text-[10px] uppercase text-muted-foreground">节点名称</Label>
                          <Input value={node.name || ""} onChange={(e) => updateNode(gIdx, nIdx, "name", e.target.value)} className="h-8" />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-[10px] uppercase text-muted-foreground">备份ID</Label>
                          <Input
                            value={node.backup_id || ""}
                            onChange={(e) => updateNode(gIdx, nIdx, "backup_id", e.target.value)}
                            className="h-8 font-mono text-xs"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-[10px] uppercase text-muted-foreground">环境</Label>
                          <Input
                            value={node.env || ""}
                            onChange={(e) => updateNode(gIdx, nIdx, "env", e.target.value)}
                            className="h-8"
                            placeholder="prod/test/dev"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-[10px] uppercase text-muted-foreground">存储节点</Label>
                          <NativeSelect
                            value={node.storage_node_id ? String(node.storage_node_id) : ""}
                            onChange={(e) => updateNode(gIdx, nIdx, "storage_node_id", e.target.value)}
                            className="h-8"
                          >
                            <NativeSelectOption value="">未选择</NativeSelectOption>
                            {storageNodes.map((storage) => (
                              <NativeSelectOption key={storage.id || storage.name} value={String(storage.id || "")}>
                                {storage.name || storage.base_url}
                              </NativeSelectOption>
                            ))}
                          </NativeSelect>
                        </div>
                      </div>
                    </div>
                    <Button variant="ghost" size="icon" onClick={() => removeNode(gIdx, nIdx)} className="mt-5 h-8 w-8">
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                ))}
                <Button variant="outline" size="sm" onClick={() => addNode(gIdx)} className="w-full mt-2 border-dashed">
                  <Plus className="mr-2 h-3 w-3" /> 添加节点
                </Button>
              </CardContent>
            </Card>
          ))}

          <Button onClick={addGroup} className="w-full h-12 border-dashed border-2 bg-transparent text-muted-foreground hover:bg-muted/10 hover:text-primary">
            <Plus className="mr-2 h-4 w-4" /> 添加业务组
          </Button>
        </TabsContent>

        <TabsContent value="storage" className="mt-6 space-y-6">
          <Card className="border shadow-sm">
            <CardHeader className="pb-3 bg-muted/20 border-b">
              <CardTitle className="text-base">存储节点</CardTitle>
              <CardDescription>配置 Nginx/base_url、executor 与访问地址，实例映射在节点列表中填写。</CardDescription>
            </CardHeader>
            <CardContent className="p-4 space-y-3">
              {storageNodes.map((node, idx) => (
                <div key={idx} className="flex gap-3 items-center">
                  <div className="grid grid-cols-1 md:grid-cols-5 gap-3 flex-1">
                    <div className="space-y-1">
                      <Label className="text-[10px] uppercase text-muted-foreground">节点名称</Label>
                      <Input
                        value={node.name || ""}
                        onChange={(e) => updateStorageNode(idx, "name", e.target.value)}
                        className="h-8"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[10px] uppercase text-muted-foreground">Base URL</Label>
                      <Input
                        value={node.base_url || ""}
                        onChange={(e) => updateStorageNode(idx, "base_url", e.target.value)}
                        className="h-8 font-mono text-xs"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[10px] uppercase text-muted-foreground">Executor</Label>
                      <Input
                        value={node.executor || ""}
                        onChange={(e) => updateStorageNode(idx, "executor", e.target.value)}
                        className="h-8 font-mono text-xs"
                        placeholder="backup-host-1"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[10px] uppercase text-muted-foreground">访问主机</Label>
                      <Input
                        value={node.access_host || ""}
                        onChange={(e) => updateStorageNode(idx, "access_host", e.target.value)}
                        className="h-8 font-mono text-xs"
                        placeholder="10.0.0.1"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[10px] uppercase text-muted-foreground">访问端口</Label>
                      <Input
                        value={node.access_port || ""}
                        onChange={(e) => updateStorageNode(idx, "access_port", e.target.value)}
                        className="h-8 font-mono text-xs"
                        placeholder="3306"
                      />
                    </div>
                  </div>
                  <Button variant="ghost" size="icon" onClick={() => removeStorageNode(idx)} className="mt-5 h-8 w-8">
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </div>
              ))}
              <Button variant="outline" size="sm" onClick={addStorageNode} className="w-full mt-2 border-dashed">
                <Plus className="mr-2 h-3 w-3" /> 添加存储节点
              </Button>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="advanced" className="mt-6">
          <Card>
            <CardHeader>
              <CardTitle>源配置</CardTitle>
              <CardDescription>直接编辑 JSON 配置对象。</CardDescription>
            </CardHeader>
            <CardContent>
              <Textarea
                className="font-mono text-xs h-[500px]"
                value={JSON.stringify(config, null, 2)}
                onChange={(e) => {
                  try {
                    setConfig(JSON.parse(e.target.value));
                  } catch (err) {
                    // ignore parse error while typing
                  }
                }}
              />
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
