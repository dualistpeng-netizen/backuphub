import { Sidebar, SidebarContent, SidebarHeader, SidebarMenu, SidebarMenuItem, SidebarMenuButton, SidebarProvider, SidebarRail, SidebarTrigger, SidebarFooter } from "@/components/ui/sidebar";
import { Link, useLocation } from "wouter";
import { LayoutDashboard, Database, FolderOpen, Activity, Settings, ShieldCheck, Server } from "lucide-react";
import { Separator } from "@/components/ui/separator";
import { Badge } from "@/components/ui/badge";

const navItems = [
  { title: "仪表盘", icon: LayoutDashboard, href: "/" },
  { title: "备份管理", icon: Database, href: "/backups" },
  { title: "数据资产", icon: FolderOpen, href: "/assets" },
  { title: "任务监控", icon: Activity, href: "/tasks" },
  { title: "系统配置", icon: Settings, href: "/settings" },
];

export function AppLayout({ children }: { children: React.ReactNode }) {
  const [location] = useLocation();

  return (
    <SidebarProvider>
      <div className="flex min-h-screen w-full bg-background text-foreground">
        <Sidebar className="border-r border-border bg-sidebar" collapsible="icon">
          <SidebarHeader className="h-16 flex items-center justify-center border-b border-sidebar-border px-4 transition-all group-data-[collapsible=icon]:px-0">
             <div className="flex items-center gap-2 font-semibold text-lg text-sidebar-foreground group-data-[collapsible=icon]:hidden">
                <ShieldCheck className="h-5 w-5 text-primary" />
                <span className="tracking-tight">数据库备份中心</span>
             </div>
             <ShieldCheck className="h-6 w-6 text-primary hidden group-data-[collapsible=icon]:block" />
          </SidebarHeader>
          <SidebarContent className="px-2 py-4">
            <SidebarMenu>
              {navItems.map((item) => (
                <SidebarMenuItem key={item.href}>
                  <SidebarMenuButton 
                    asChild 
                    isActive={location === item.href}
                    tooltip={item.title}
                    className="data-[active=true]:bg-primary/10 data-[active=true]:text-primary data-[active=true]:font-medium hover:bg-muted transition-all duration-200"
                  >
                    <Link href={item.href}>
                        <item.icon className="h-4 w-4" />
                        <span>{item.title}</span>
                    </Link>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarContent>
          <SidebarFooter className="p-4 border-t border-sidebar-border">
             <div className="flex items-center gap-3 group-data-[collapsible=icon]:justify-center">
                <div className="h-8 w-8 rounded-full bg-primary/10 flex items-center justify-center text-primary font-bold shrink-0 text-xs">
                    AD
                </div>
                <div className="flex flex-col overflow-hidden group-data-[collapsible=icon]:hidden">
                    <span className="font-medium text-sm truncate text-sidebar-foreground">系统管理员</span>
                    <span className="text-xs text-muted-foreground truncate">在线</span>
                </div>
             </div>
          </SidebarFooter>
          <SidebarRail />
        </Sidebar>
        
        <main className="flex-1 flex flex-col min-h-screen overflow-hidden relative">
            {/* Top Header */}
            <header className="h-16 border-b border-border flex items-center px-6 justify-between bg-card sticky top-0 z-20">
                <div className="flex items-center gap-4">
                    <SidebarTrigger />
                    <Separator orientation="vertical" className="h-6" />
                    <div className="flex items-center gap-2 text-sm text-muted-foreground">
                        <Server className="h-4 w-4" />
                        <span className="font-medium text-foreground">生产环境 (PROD)</span>
                        <Badge variant="secondary" className="ml-2 text-[10px] px-1.5 h-5 bg-green-100 text-green-700 hover:bg-green-100 border-0">运行中</Badge>
                    </div>
                </div>
                
                <div className="flex items-center gap-4" />
            </header>

            {/* Content Area */}
            <div className="flex-1 p-8 overflow-auto scroll-smooth bg-background">
                <div className="max-w-[1400px] mx-auto w-full space-y-8 animate-in fade-in duration-300">
                    {children}
                </div>
            </div>
        </main>
      </div>
    </SidebarProvider>
  );
}
