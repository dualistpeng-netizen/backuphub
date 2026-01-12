import { nanoid } from "nanoid";

export type BackupItem = {
    backup_id: string;
    env: string;
    type: "backup" | "verify" | "restore";
    time: string;
    status: "success" | "failed" | "running" | "warning";
    size?: string;
    message?: string;
    file?: string;
    mysql_version?: string;
    download_url?: string;
};

export type DashboardStats = {
    total_storage: string;
    backup_success_rate: number;
    active_alerts: number;
    today_backups: number;
};

export type BusinessGroup = {
    name: string;
    status: "healthy" | "warning" | "critical";
    nodes: {
        name: string;
        last_backup: string;
        status: "success" | "failed" | "warning";
        storage_usage: string;
    }[];
};

export const MOCK_STATS: DashboardStats = {
    total_storage: "14.2 TB",
    backup_success_rate: 99.2,
    active_alerts: 1,
    today_backups: 128
};

export const MOCK_GROUPS: BusinessGroup[] = [
    {
        name: "支付中心",
        status: "healthy",
        nodes: [
            { name: "pay-db-01", last_backup: "10 分钟前", status: "success", storage_usage: "45%" },
            { name: "pay-db-02", last_backup: "12 分钟前", status: "success", storage_usage: "42%" },
            { name: "pay-settle-01", last_backup: "1 小时前", status: "success", storage_usage: "60%" }
        ]
    },
    {
        name: "用户中心",
        status: "warning",
        nodes: [
            { name: "user-auth-01", last_backup: "5 分钟前", status: "success", storage_usage: "78%" },
            { name: "user-profile-db", last_backup: "昨天", status: "warning", storage_usage: "30%" }
        ]
    },
    {
        name: "物流系统",
        status: "healthy",
        nodes: [
            { name: "logistics-core", last_backup: "2 小时前", status: "success", storage_usage: "55%" },
            { name: "logistics-track", last_backup: "2 小时前", status: "success", storage_usage: "52%" }
        ]
    },
    {
        name: "遗留系统",
        status: "critical",
        nodes: [
            { name: "erp-v1-db", last_backup: "3 天前", status: "failed", storage_usage: "92%" }
        ]
    }
];

export const MOCK_BACKUPS: BackupItem[] = [
    { backup_id: "bk_20240520_01", env: "PROD", type: "backup", time: "10 分钟前", status: "success", size: "450 GB", mysql_version: "8.0.32", file: "prod_full_20240520.tar.gz" },
    { backup_id: "bk_20240519_01", env: "PROD", type: "backup", time: "昨天", status: "success", size: "448 GB", mysql_version: "8.0.32", file: "prod_full_20240519.tar.gz" },
    { backup_id: "bk_20240519_inc", env: "PROD", type: "backup", time: "昨天", status: "warning", size: "12 GB", message: "上传速度缓慢", file: "prod_inc_20240519.tar.gz" },
    { backup_id: "drill_20240515", env: "DR", type: "restore", time: "5 天前", status: "success", message: "演练成功完成" },
    { backup_id: "bk_20240514_01", env: "STAGE", type: "backup", time: "6 天前", status: "failed", size: "0 B", message: "连接超时" },
];

export const MOCK_ASSETS = [
    { name: "2024-05", is_dir: true, size: "-", date: "2024-05-01" },
    { name: "2024-04", is_dir: true, size: "-", date: "2024-04-01" },
    { name: "prod_dump_latest.sql", is_dir: false, size: "45 GB", date: "2024-05-20" },
    { name: "system_logs.tar.gz", is_dir: false, size: "1.2 GB", date: "2024-05-20" },
];

export const MOCK_TASKS = [
    { id: "t_1", type: "verify", status: "running", progress: 45, message: "正在校验 bk_20240520_01 数据完整性..." },
    { id: "t_2", type: "backup", status: "completed", progress: 100, message: "每日增量备份已完成" },
    { id: "t_3", type: "restore", status: "failed", progress: 80, message: "目标服务器磁盘空间不足" },
];

export function getStatusColor(status: string) {
    switch (status) {
        case "success": return "text-green-600 bg-green-50 border-green-200";
        case "failed": return "text-red-600 bg-red-50 border-red-200";
        case "warning": return "text-amber-600 bg-amber-50 border-amber-200";
        case "running": return "text-blue-600 bg-blue-50 border-blue-200";
        case "canceled": return "text-slate-600 bg-slate-50 border-slate-200";
        case "cancel_requested": return "text-amber-600 bg-amber-50 border-amber-200";
        case "timeout": return "text-orange-600 bg-orange-50 border-orange-200";
        default: return "text-muted-foreground bg-muted border-border";
    }
}
