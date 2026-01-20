import path from "path";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [
    react({
      babel: {
        plugins: [
          // Inject data-source attribute for AI agent source location
          "./scripts/babel-plugin-jsx-source-location.cjs",
        ],
      },
    }),
    tailwindcss(),
  ],

  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },

  // 相对路径，方便 Nginx / file / 子路径部署
  base: "./",

  // ⭐⭐⭐ 关键：Vite Dev Server 局域网访问配置
  server: {
    host: "0.0.0.0", // 监听所有网卡（局域网可访问）
    port: 5173,      // 默认端口，明确写出更直观
    strictPort: true // 端口被占用就报错，避免“假启动”
  },

  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});