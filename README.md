# LAN NAS Hub · 局域网存储与 AI (MCP) 文件中枢

部署在 **飞牛 fnOS (Docker)** 上的轻量级局域网存储统一管理面板 + 原生 **MCP (Model Context Protocol)** 服务 + **电视聚合 WebDAV (`/dav`)** + **分布式 Workspace 联邦索引中心**，让浏览器、电视播放器、多台电脑及 AI 助手（Antigravity、Codex、Cursor、Claude、Cherry Studio 等）共同管理你局域网中的所有 NAS 与磁盘存储。

> 开发交接与运维详情请查看 [HANDOFF.md](HANDOFF.md)。

---

## 核心功能

- **AI 原生 MCP 服务 (`/mcp`)**：内置 **28 个工具**：
  - **18 个文件与路径工具**：一次性拉取全网存储路径 (`get_all_storage_paths`)、目录浏览、跨设备搜索、文本读写、创建目录、移动/重命名、跨设备复制、批量整理（支持 Dry-Run 预演）、空间占用分析、SHA-256 重复文件查找、触发同步任务与审计日志查看。
  - **6 个跨端统一记忆工具**：上下文加载、中文/FTS5 全文检索、长期记忆保存/删除、跨设备与跨 AI 操作时间线。
  - **4 个分布式 Workspace 工具**：`workspace_list_members`、`workspace_locate`、`workspace_browse`、`workspace_diff`。
- **已接入 AI 客户端状态监控与自检（「🤖 AI / MCP 中心」）**：被动追踪每次已认证 MCP 请求的客户端名称/版本、来源 IP 与网络区段（局域网 / ZeroTier）、设备名、最近动作与活跃状态灯（15 分钟内绿灯 / 24 小时内黄灯），支持一键自检 MCP 服务健康状态。
- **跨端统一记忆中枢（「🧠 统一记忆」）**：内置 SQLite FTS5 + 中文混合检索，让不同设备与不同 AI 共享长期记忆与操作动态，并自动同步全网存储节点路径清单。
- **统一文件管理（「📁 统一文件管理」）**：支持飞牛 fnOS 本地挂载卷 + 局域网 SMB（含无固定共享名 root 模式、SMB 2.0.2/2.1 guest 回退与签名兼容）+ WebDAV（含 Windows 多盘桥接）统一浏览、拖拽上传、HTTP Range 206 视频/音频播放、图片/PDF/代码在线预览编辑、跨设备复制/移动与回收站一键还原。
- **📺 电视 / 播放器聚合 WebDAV (`/dav`)（「📺 电视 / 媒体」）**：为 Kodi、Infuse、VidHub、当贝播放器、网易爆米花、VLC 提供单一只读 WebDAV 地址 `http://<飞牛IP>:8765/dav`，支持 `PROPFIND`、RFC 7233 `Range 206` 拖动播放、智能媒体目录识别、系统垃圾文件过滤与可选 Basic 认证。
- **🗂️ 分布式 Workspace 联邦索引中心（「🗂️ 分布式工作区」）**：与 [TuhongQ/Workspace-OS](https://github.com/TuhongQ/Workspace-OS) 的 `hub_sync.py` 对接，支持在线节点直扫 + 离线设备 gzip 索引推送（`POST /api/workspace/push-index`），以 Union Tree 合并同构根目录（`00_Inbox` ～ `99_Archive`），高亮多端一致 / 版本差异 / 单副本文件，并支持安全非覆盖复制。
- **Windows 本机多磁盘 WebDAV 桥接（`bridge/win_drive_bridge.py`）**：将 Windows 主机全部固定磁盘（含动态插入移动盘）通过轻量级 WebDAV（默认端口 `18766`）暴露给飞牛挂载管理。

---

## 飞牛 fnOS 部署方式

### 方式一：使用部署脚本一键部署（推荐）
在 Windows PowerShell 中执行（需要飞牛开启 SSH）：
```powershell
.\deploy\deploy_fnos.ps1 -HostIp 192.168.x.x -User your_fnos_user
```

### 方式二：在飞牛 fnOS Docker Compose 手动部署
1. 将本项目上传到飞牛目录（如 `/vol1/1000/docker/lan-nas-hub`）。
2. 根据你的飞牛存储路径修改 `docker-compose.yml` 中的 `volumes`（默认挂载 `/vol1:/mnt/fnos/vol1`）。
3. 执行：
   ```bash
   docker compose up -d --build
   ```
4. 浏览器打开 `http://<飞牛IP>:8765`。容器启动时会自动识别 `/mnt/fnos/` 下挂载的飞牛存储卷并注册节点。

---

## 其他电脑一键接入（Windows / macOS / Linux）

1. 打开 Web 控制台 → **「🤖 AI / MCP 中心」**，在 **「⚡ 其他电脑一键接入命令」** 选择连接地址：
   - **家里同局域网电脑**：选择局域网 IP（如 `192.168.x.x`）。
   - **外出 / 公司电脑**：先加入同一个 ZeroTier 或蒲公英组网，然后选择对应组网 IP。
2. 复制并运行一键命令：
   - **Windows PowerShell**：`irm "http://<飞牛IP>:8765/api/system/setup-script.ps1?token=<TOKEN>" | iex`
   - **macOS / Linux 终端**：`curl -fsSL "http://<飞牛IP>:8765/api/system/setup-script.sh?token=<TOKEN>" | bash`
3. 脚本会自动备份原配置（`.bak`），写入 Antigravity（`~/.gemini/config/mcp_config.json` + `GEMINI.md`）与 Codex（`~/.codex/config.toml` + `AGENTS.md`）。

---

## 本地测试

```powershell
.\.venv\Scripts\pytest.exe -v tests/test_memory.py tests/test_bridge.py tests/test_app.py tests/test_tv_webdav.py tests/test_workspace_hub.py
```

---

## 安全说明

- 所有第三方 NAS（SMB/WebDAV）与 TV WebDAV 密码均使用 `cryptography.fernet` 加密存储，密钥保存在 `data/.secret.key`（POSIX 下自动设为 `0600`），接口永不回传明文密码。
- MCP 接口强制校验 `Authorization: Bearer <token>`（可在 Web 端随时重置）。
- `/dav` 电视 WebDAV 网关强制只读（拦截 `PUT / DELETE / MKCOL`），防止播放器误删文件。
- 可在 Web 右上角「🔒 访问锁」开启 4 位以上 PIN 码登录保护。
