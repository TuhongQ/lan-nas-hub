# LAN NAS Hub · 工程架构与运维交接文档（HANDOFF）

> 本文档面向项目维护者及后续协作的 AI Agent（Antigravity / Codex / Cursor 等），用于快速接手架构设计、部署方式、运行环境约定与后续扩展方向。  
> **安全约定**：本文档严禁包含任何明文密码、SSH 口令、API Token、Fernet 密钥或 Cookie。

---

## 1. 项目定位与总体架构

**LAN NAS Hub** 是一套运行在 **飞牛 fnOS Docker（Host 网络模式）** 上的轻量级局域网存储与个人数字资产总控中枢：

- **后端框架**：Python 3.12 + FastAPI + Uvicorn + SQLite（WAL 模式 + FTS5 全文索引）
- **原生 MCP 服务**：基于官方 `mcp >= 2.0.0` SDK（`MCPServer` + Streamable HTTP `stateless_http=True, json_response=True`），挂载于 `/mcp`，对外暴露 **28 个工具**
- **前端控制台**：零外部 CDN 依赖的原生 ES Module SPA（Dark/Light 双主题、响应式布局，桌面侧边栏 + 移动端底部导航）
- **配套桌面桥接**：`bridge/win_drive_bridge.py` 提供 Windows 多磁盘 WebDAV 桥接服务，使 fnOS 可将 PC 本机所有固定/移动盘符作为统一节点纳管
- **联邦对接仓库**：与 [TuhongQ/Workspace-OS](https://github.com/TuhongQ/Workspace-OS)（`macos/scripts/python/hub_sync.py`）通过 `schema_version: "2.0"` 协议双向衔接

---

## 2. 目录结构与核心模块

```text
lan-nas-hub/
├── app/
│   ├── config.py                 # 路径、端口(8765)、DATA_DIR、FNOS_MOUNT_ROOT(/mnt/fnos) 等环境配置
│   ├── db.py                     # 线程安全 SQLite 封装、Schema 初始化、节点/同步/审计/记忆/MCP客户端/分布式工作区表
│   ├── main.py                   # FastAPI 入口、lifespan（自动注册 fnOS 卷、健康监控、定时同步）、路由与 /mcp 挂载
│   ├── mcp_server.py             # 28 个 MCP 工具定义 + McpBearerAuthApp（Bearer 鉴权 + 被动客户端活跃追踪）
│   ├── models.py                 # Pydantic v2 请求校验模型
│   ├── security.py               # Fernet 加密、safe_join_root/normalize_rel_path 防穿越、PIN/Session/Bearer 校验
│   ├── routers/
│   │   ├── system.py             # 系统信息、PIN 登录锁、AI 一键接入脚本 (.ps1/.sh)、MCP 客户端监控与自检、审计/回收站、局域网扫描
│   │   ├── nodes.py              # 存储节点 CRUD、连通性测试、SMB 共享枚举、AI 权限策略修改
│   │   ├── files.py              # 目录浏览、多文件上传、Range 206 流式下载、文本读写、跨节点传输、搜索、查重、空间分析
│   │   ├── sync.py               # 备份/同步任务 CRUD 与手动触发、执行历史
│   │   ├── memory.py             # 跨端统一记忆与时间线 REST API、存储地图同步、rules-snippet 规则模板生成
│   │   ├── webdav_gateway.py     # /dav 聚合只读 WebDAV 网关 + /api/tv/* 电视媒体配置与智能目录识别
│   │   └── workspace.py          # /api/workspace/* 分布式 Workspace 联邦索引接收、Union Tree、搜索、对比、安全复制
│   └── services/
│       ├── storage_common.py     # 分类统计与隐藏规则辅助
│       ├── storage_local.py      # 本地/fnOS 挂载卷异步 IO
│       ├── storage_smb.py        # SMB3 签名 + SMB 2.0.2/2.1 Guest 回退、empty-share root 模式、smbclient 共享枚举
│       ├── storage_webdav.py     # WebDAV PROPFIND XML 解析、Basic/Digest 回退与流式传输
│       ├── storage.py            # 多协议统一门面与 AI 权限守卫（full / safe_trash / read_only / disabled）
│       ├── discovery.py          # 局域网网段探测与接口过滤（排除 docker0 / veth 等虚拟网卡）
│       ├── monitor.py            # 后台定时节点健康探活与指标采集
│       ├── sync_engine.py        # 增量/镜像同步引擎（支持本地 rsync 加速、Dry-Run、间隔/每日调度）
│       ├── memory.py             # FTS5 + CJK LIKE 混合检索、存储拓扑同步到置顶记忆
│       ├── tv_webdav.py          # TV WebDAV 配置管理、媒体后缀/MIME 映射、系统文件过滤、轻量活跃记录
│       └── workspace_hub.py      # 分布式 Workspace 索引入库、多端一致性分类、Diff、非覆盖安全复制
├── bridge/
│   ├── win_drive_bridge.py       # Windows 全固定盘 WebDAV 服务端（默认端口 18766，Basic Auth 存 bridge_auth.json）
│   └── bridge_auth.json          # 本机自动生成的桥接凭据（已由 .gitignore 排除，严禁入库）
├── static/
│   ├── index.html                # SPA 入口壳
│   ├── styles.css                # 主题与响应式样式
│   └── js/
│       ├── api.js                # fetch/XHR 封装与 PIN 401 自动弹窗钩子
│       ├── utils.js              # 转义、容量/时间格式化、Toast、Modal
│       ├── app.js                # 路由分发（总览/文件/工作区/电视/AI/记忆/同步/设备）、主题、局域网弹窗
│       └── views/                # 8 个功能视图模块（dashboard/files/workspace/tv/ai/memory/sync/nodes）
├── deploy/
│   └── deploy_fnos.ps1           # 打包上传至 fnOS 并重建容器的部署脚本
├── tests/                        # 5 个自动化测试套件（app / memory / bridge / tv_webdav / workspace_hub）
├── Dockerfile                    # python:3.12-slim-bookworm + rsync + iproute2 + smbclient
├── docker-compose.yml            # network_mode: host + /app/data 与 /mnt/fnos 持久化挂载
└── requirements.txt
```

---

## 3. 飞牛 fnOS 部署与更新指南

### 3.1 生产容器环境
- **架构与网络**：fnOS 主机使用 `network_mode: host` 直接监听 `0.0.0.0:8765`，使容器可以直接发现并访问同局域网及 ZeroTier 组网下的所有设备（小米 NAS、蒲公英、猫盘、群晖、Windows WebDAV 桥接）。
- **持久化目录**：
  - 数据库与密钥位于容器内 `/app/data`（对应宿主机卷映射，包含 `nas_hub.db` 与 `.secret.key`），**重建镜像时切勿删除 `data/` 目录**。
  - fnOS 宿主机存储卷挂载到 `/mnt/fnos/*`（如 `Samsung_T7`、`vol1_home`），容器启动时通过 `db.auto_register_fnos_volumes()` 自动识别。

### 3.2 日常更新流程
1. 修改源码并在本地跑通全量 `pytest`。
2. 使用部署脚本或 `tar` + SSH 将更新后的 `app/`、`static/` 等同步到 fnOS 容器工作目录。
3. 在 fnOS 目录执行：
   ```bash
   docker compose up -d --build
   ```
4. 验证 `GET /api/system/info`、`POST /api/system/mcp-health`、`OPTIONS /dav` 与 Web 控制台正常。

---

## 4. Windows 本机多磁盘桥接（`bridge/win_drive_bridge.py`）

为了让飞牛 fnOS 能够随时管理 Windows 台式机上的全部磁盘（含热插拔后的固定外接盘如移动 SSD）：
- **运行方式**：通过 `pythonw.exe -m bridge.win_drive_bridge` 后台无窗口运行，监听 `0.0.0.0:18766`（避免与常见远程控制软件占用 `8765/8766` 端口冲突）。
- **开机自启**：Windows 计划任务名称通常设为 `LAN-NAS-Hub-WinDriveBridge`，随用户登录自启。
- **凭据存储**：首次启动在 `bridge/bridge_auth.json` 自动生成随机 Basic Auth 账号密码（已通过 `.gitignore` 忽略）。
- **防火墙安全建议**：Windows 入站防火墙规则应仅放行目标飞牛 fnOS 局域网 IP 访问 TCP `18766` 端口。
- **动态磁盘识别**：通过 `kernel32.GetLogicalDrives()` + `GetDriveTypeW()` 实时列举 `DRIVE_FIXED` 磁盘，插拔移动 SSD 后在前端刷新根目录即可看见新增盘符。

---

## 5. 各核心子系统设计要点

### 5.1 AI MCP 服务与多端接入
- **认证**：`McpBearerAuthApp` 同时支持 `Authorization: Bearer <token>` 与 `?token=<token>` 查询参数（适配仅支持 URL 参数的 MCP 客户端）。
- **Starlette 路径兼容**：同时注册 `Route("/mcp", ...)` 与 `app.mount("/mcp", ...)`，彻底消除 `POST /mcp` 的 `307` 重定向问题。
- **客户端状态追踪**：在不干扰 JSON-RPC 流的情况下缓冲并解析 `initialize`、`tools/list`、`tools/call`，按 `(client_ip, client_name)` 记录活跃时间（15 分钟内为 `active`，24 小时内为 `idle`）。
- **一键接入脚本**：`/api/system/setup-script.ps1` 与 `/api/system/setup-script.sh`（需带 Token 访问）自动为其他电脑配置 Antigravity 与 Codex；**PowerShell `.ps1` 输出刻意保持纯 ASCII 文案**，防止中文系统 PowerShell 5.1 按 GBK 解析 UTF-8 引号报错。

### 5.2 聚合只读电视 WebDAV (`/dav`)
- 暴露统一入口 `http://<飞牛IP>:8765/dav`，只允许 `OPTIONS / PROPFIND / GET / HEAD`，写操作一律返回 `405`。
- 针对同名节点自动去重后缀（如 `节点名 (2)`），确保 WebDAV XML 中 `<D:href>` 唯一。
- 支持系统垃圾文件隐藏（`._*`、`.DS_Store`、`$RECYCLE.BIN`、`#recycle`）、纯媒体后缀过滤与多设备顶层媒体目录智能识别。

### 5.3 分布式 Workspace 联邦索引中心
- 与 `Workspace-OS` 的 `hub_sync.py` 共享 `schema_version: "2.0"` 索引格式。
- **双接入源**：既支持绑定在线挂载节点直接扫描（支持跨设备安全复制与补齐），也支持由离线的笔记本/MacBook 通过 `POST /api/workspace/push-index`（gzip 压缩）推送本地索引缓存。
- **安全复制铁律**：`POST /api/workspace/sync-file` 默认 `allow_overwrite=False`，若目标设备已存在同名文件则返回 HTTP `409`，必须经前端勾选确认才允许覆盖。

---

## 6. 本地开发与测试说明

### 运行测试
```powershell
cd C:\path\to\lan-nas-hub
.\.venv\Scripts\pytest.exe -v tests/test_memory.py tests/test_bridge.py tests/test_app.py tests/test_tv_webdav.py tests/test_workspace_hub.py
```

### 关键开发注意事项
1. **`mcp >= 2.0.0` `StreamableHTTPSessionManager` 生命周期限制**：SDK 允许 `session_manager.run()` 在同一进程生命周期内仅进入一次。因此编写多文件 `TestClient(app)` 测试时，全测试进程中**只能有一处使用 `with TestClient(app) as client:`**，其余测试直接使用 `client = TestClient(app)` 或直接调用 `mcp_server` 异步方法。
2. **PowerShell 5.1 兼容性**：Windows 终端默认仍为 PowerShell 5.1，不使用 `&&`/`||` 链式语法；多行 Python 校验脚本建议通过管道传入解释器 stdin。
3. **SMB 协议兼容性**：修改 `app/services/storage_smb.py` 时，需保留列表循环中优先读取 `entry.smb_info` 的逻辑（避免 AppleDouble `._*` 触发单独 `stat()` 报错），以及针对旧 NAS 设备的 SMB `2.0.2 / 2.1.0` Guest 回退路径。

---

## 7. 后续迭代建议
- **节点去重整理**：若设备列表曾重复添加同一台群晖节点，建议在「设备与发现」保留一条并同步绑定至「分布式工作区」。
- **Workspace V2 增强**：结合 `Workspace-OS` 已有逻辑，后续可将 `00_Inbox` 预演归档、Obsidian (`02_Knowledge`) 全文并入 `memory_search`、以及 3-2-1 定期恢复演练纳入飞牛后台调度。
- **移动端适配**：随着 `Workspace-OS` 的 Android（v0.5.5）/ iPad 端升级规划落地，可直接消费 `/api/workspace/*` 接口实现原生移动端跨设备定位。
