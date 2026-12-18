"""Native MCP Server (Streamable HTTP) exposing LAN NAS management tools with Bearer auth & audit logs."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from app import db, security
from app.services import ipad_control, memory, storage, sync_engine, workspace_hub

mcp_server = MCPServer(
    name="lan-nas-hub",
    instructions=(
        "管理飞牛 fnOS / 局域网 NAS / 本机磁盘以及跨端统一记忆中枢（Cross-AI Memory Hub）的 AI 工具集。"
        "开启新工作或回答历史记录相关问题前，优先调用 memory_get_context 或 memory_search 查询共享记忆与跨端操作动态；"
        "完成重要开发、配置或部署任务后，调用 memory_log_activity（必要时调用 memory_save）记录下来，严禁写入明文密码或 Token。"
        "操作文件前请先调用 list_storage_nodes 查看可用存储节点及权限策略（ai_access）；"
        "批量整理文件建议先使用 batch_move_files(..., dry_run=True) 预演再执行。"
    ),
)


def _check_and_audit_node(
    tool_name: str,
    node_id: str,
    action: Literal["read", "write", "delete"],
    source_path: str = "",
    target_path: str = "",
) -> dict[str, Any]:
    node = storage.get_node_or_raise(node_id)
    try:
        storage.check_ai_permission(node, action)
        return node
    except PermissionError as exc:
        db.record_audit_log(
            tool_name=tool_name,
            node_id=node["id"],
            node_name=node["name"],
            source_path=source_path,
            target_path=target_path,
            status="denied",
            details=str(exc),
            actor="mcp",
        )
        raise


def _audit_ok(
    tool_name: str,
    node: dict[str, Any] | None = None,
    source_path: str = "",
    target_path: str = "",
    details: str = "",
) -> None:
    db.record_audit_log(
        tool_name=tool_name,
        node_id=node["id"] if node else "",
        node_name=node["name"] if node else "",
        source_path=source_path,
        target_path=target_path,
        status="success",
        details=details,
        actor="mcp",
    )


def _audit_err(
    tool_name: str,
    exc: Exception,
    node: dict[str, Any] | None = None,
    source_path: str = "",
    target_path: str = "",
) -> None:
    if isinstance(exc, PermissionError):
        return  # already recorded as denied
    db.record_audit_log(
        tool_name=tool_name,
        node_id=node["id"] if node else "",
        node_name=node["name"] if node else "",
        source_path=source_path,
        target_path=target_path,
        status="error",
        details=str(exc)[:300],
        actor="mcp",
    )


@mcp_server.tool()
async def list_storage_nodes() -> dict[str, Any]:
    """列出所有已配置的存储节点（飞牛 fnOS 卷、SMB、WebDAV）及其在线状态、容量与 AI 权限级别。"""
    nodes = [n for n in db.list_nodes() if n.get("ai_access") != "disabled"]
    return {"nodes": nodes, "count": len(nodes)}


@mcp_server.tool()
async def get_all_storage_paths(include_top_folders: bool = True) -> dict[str, Any]:
    """一次性获取所有可访问存储节点的 node_id、协议、容量、状态以及顶层目录/共享/盘符列表，方便 AI 直接定位并操作全网文件。"""
    catalog = await memory.collect_storage_catalog(include_top_folders=include_top_folders)
    return {"count": len(catalog), "nodes": catalog}


@mcp_server.tool()
async def get_storage_overview() -> dict[str, Any]:
    """获取局域网存储汇总容量、在线节点数和最近同步任务状态。"""
    nodes = db.list_nodes()
    total = sum(n.get("total_bytes") or 0 for n in nodes)
    used = sum(n.get("used_bytes") or 0 for n in nodes)
    free = sum(n.get("free_bytes") or 0 for n in nodes)
    online = sum(1 for n in nodes if n.get("status") == "online")
    return {
        "node_count": len(nodes),
        "online_count": online,
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "recent_sync_runs": db.list_sync_runs(limit=5),
    }


@mcp_server.tool()
async def list_directory(
    node_id: str,
    path: str = "",
    sort_by: Literal["name", "size", "mtime"] = "name",
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """浏览指定存储节点下的目录内容。path 留空表示根目录。"""
    node = _check_and_audit_node("list_directory", node_id, "read", source_path=path)
    items = await storage.list_dir(node_id, path)
    if sort_by == "size":
        items.sort(key=lambda x: (not x["is_dir"], -x["size"], x["name"].lower()))
    elif sort_by == "mtime":
        items.sort(key=lambda x: (not x["is_dir"], -x["mtime"], x["name"].lower()))
    sliced = items[max(0, offset) : max(0, offset) + max(1, min(limit, 500))]
    return {"node_id": node_id, "node_name": node["name"], "path": path, "total": len(items), "items": sliced}


@mcp_server.tool()
async def get_file_info(node_id: str, path: str) -> dict[str, Any]:
    """获取指定文件或文件夹的详细元数据（大小、修改时间、MIME 类型）。"""
    node = _check_and_audit_node("get_file_info", node_id, "read", source_path=path)
    info = await storage.stat_item(node_id, path)
    return {"node_id": node_id, "node_name": node["name"], "item": info}


@mcp_server.tool()
async def search_files(
    query: str = "",
    node_id: str = "",
    ext: str = "",
    min_size_mb: float = 0.0,
    max_results: int = 100,
) -> dict[str, Any]:
    """跨设备或单节点按关键字、扩展名、最小体积搜索文件。"""
    if node_id:
        _check_and_audit_node("search_files", node_id, "read", source_path=query)
    hits = await storage.search_files(
        query=query,
        node_id=node_id,
        ext=ext,
        min_size_bytes=int(max(0.0, min_size_mb) * 1024 * 1024),
        max_results=max(1, min(max_results, 300)),
        for_ai=True,
    )
    return {"count": len(hits), "results": hits}


@mcp_server.tool()
async def read_file_text(
    node_id: str,
    path: str,
    start_line: int = 1,
    end_line: int = 300,
) -> dict[str, Any]:
    """读取文本/代码/配置文件内容，支持按行号范围切片读取。"""
    _check_and_audit_node("read_file_text", node_id, "read", source_path=path)
    data = await storage.read_text(node_id, path)
    lines = data["content"].splitlines()
    s = max(1, start_line)
    e = max(s, end_line)
    selected = "\n".join(lines[s - 1 : e])
    return {
        "node_id": node_id,
        "path": path,
        "total_lines": len(lines),
        "start_line": s,
        "end_line": min(e, len(lines)),
        "truncated": data["truncated"],
        "content": selected,
    }


@mcp_server.tool()
async def write_file_text(
    node_id: str,
    path: str,
    content: str,
    append: bool = False,
) -> dict[str, Any]:
    """创建、覆盖或追加写入文本文件（UTF-8）。自动创建不存在的父目录。"""
    node = None
    try:
        node = _check_and_audit_node("write_file_text", node_id, "write", target_path=path)
        item = await storage.write_text(node_id, path, content, append=append)
        _audit_ok("write_file_text", node, target_path=path, details=f"append={append}, size={item['size']}")
        return {"ok": True, "item": item}
    except Exception as exc:
        _audit_err("write_file_text", exc, node, target_path=path)
        raise


@mcp_server.tool()
async def create_directory(node_id: str, path: str) -> dict[str, Any]:
    """在指定存储节点中创建目录（自动递归创建父目录）。"""
    node = None
    try:
        node = _check_and_audit_node("create_directory", node_id, "write", target_path=path)
        item = await storage.create_dir(node_id, path)
        _audit_ok("create_directory", node, target_path=path)
        return {"ok": True, "item": item}
    except Exception as exc:
        _audit_err("create_directory", exc, node, target_path=path)
        raise


@mcp_server.tool()
async def move_or_rename(
    source_node_id: str,
    source_path: str,
    target_path: str,
    target_node_id: str = "",
) -> dict[str, Any]:
    """移动或重命名文件/文件夹；支持同一节点内移动，也支持跨不同 NAS 节点移动。"""
    dst_node_id = target_node_id or source_node_id
    src_node = None
    try:
        src_action: Literal["read", "write", "delete"] = "delete" if dst_node_id != source_node_id else "write"
        src_node = _check_and_audit_node(
            "move_or_rename", source_node_id, src_action, source_path=source_path, target_path=target_path
        )
        if dst_node_id != source_node_id:
            _check_and_audit_node(
                "move_or_rename", dst_node_id, "write", source_path=source_path, target_path=target_path
            )
        item = await storage.transfer_path(source_node_id, source_path, dst_node_id, target_path, operation="move")
        _audit_ok(
            "move_or_rename",
            src_node,
            source_path=source_path,
            target_path=f"{dst_node_id}:{target_path}" if dst_node_id != source_node_id else target_path,
        )
        return {"ok": True, "item": item}
    except Exception as exc:
        _audit_err("move_or_rename", exc, src_node, source_path=source_path, target_path=target_path)
        raise


@mcp_server.tool()
async def copy_path(
    source_node_id: str,
    source_path: str,
    target_path: str,
    target_node_id: str = "",
) -> dict[str, Any]:
    """复制文件或文件夹（支持同节点或跨不同存储节点复制）。"""
    dst_node_id = target_node_id or source_node_id
    dst_node = None
    try:
        _check_and_audit_node("copy_path", source_node_id, "read", source_path=source_path, target_path=target_path)
        dst_node = _check_and_audit_node(
            "copy_path", dst_node_id, "write", source_path=source_path, target_path=target_path
        )
        item = await storage.transfer_path(source_node_id, source_path, dst_node_id, target_path, operation="copy")
        _audit_ok("copy_path", dst_node, source_path=f"{source_node_id}:{source_path}", target_path=target_path)
        return {"ok": True, "item": item}
    except Exception as exc:
        _audit_err("copy_path", exc, dst_node, source_path=source_path, target_path=target_path)
        raise


@mcp_server.tool()
async def delete_path(node_id: str, path: str, use_trash: bool = False) -> dict[str, Any]:
    """删除文件或文件夹。当节点策略为 safe_trash 或 use_trash=True 时会移入可还原回收站。"""
    node = None
    try:
        node = _check_and_audit_node("delete_path", node_id, "delete", source_path=path)
        force_trash = storage.check_ai_permission(node, "delete")
        soft = bool(use_trash or force_trash)
        res = await storage.delete_item(node_id, path, soft_trash=soft, deleted_by="mcp")
        _audit_ok("delete_path", node, source_path=path, details=f"soft_trash={soft}, size={res.get('size')}")
        return {"ok": True, **res}
    except Exception as exc:
        _audit_err("delete_path", exc, node, source_path=path)
        raise


@mcp_server.tool()
async def batch_move_files(
    node_id: str,
    operations: list[dict[str, str]],
    dry_run: bool = True,
) -> dict[str, Any]:
    """批量移动/整理多个文件。operations 为 [{"source_path": "...", "target_path": "..."}] 列表。默认 dry_run=True 先预演验证。"""
    node = None
    try:
        action: Literal["read", "write"] = "read" if dry_run else "write"
        node = _check_and_audit_node("batch_move_files", node_id, action)
        res = await storage.batch_move(node_id, operations, dry_run=dry_run)
        _audit_ok(
            "batch_move_files",
            node,
            details=f"dry_run={dry_run}, total={res['total']}, succeeded={res['succeeded']}, failed={res['failed']}",
        )
        return res
    except Exception as exc:
        _audit_err("batch_move_files", exc, node)
        raise


@mcp_server.tool()
async def analyze_storage_space(node_id: str, path: str = "", top_n: int = 30) -> dict[str, Any]:
    """分析指定节点目录的空间占用情况：返回各文件类型占比以及体积最大的 Top-N 文件列表。"""
    _check_and_audit_node("analyze_storage_space", node_id, "read", source_path=path)
    return await storage.analyze_space(node_id, rel_path=path, top_n=max(1, min(top_n, 100)))


@mcp_server.tool()
async def find_duplicate_files(
    node_id: str,
    path: str = "",
    min_size_kb: int = 100,
    max_groups: int = 50,
) -> dict[str, Any]:
    """基于文件大小与 SHA-256 哈希查找重复文件，返回每组重复文件列表及可释放空间大小。"""
    _check_and_audit_node("find_duplicate_files", node_id, "read", source_path=path)
    return await storage.find_duplicates(
        node_id,
        rel_path=path,
        min_size_bytes=max(1, min_size_kb) * 1024,
        max_groups=max(1, min(max_groups, 100)),
    )


@mcp_server.tool()
async def list_sync_jobs() -> dict[str, Any]:
    """列出所有已配置的备份与同步任务及其最近执行摘要。"""
    jobs = db.list_sync_jobs()
    for j in jobs:
        j["is_running"] = sync_engine.is_job_running(j["id"])
    return {"jobs": jobs}


@mcp_server.tool()
async def trigger_sync_job(job_id: str, dry_run: bool = False) -> dict[str, Any]:
    """手动触发一个已配置的备份或同步任务（支持 dry_run=True 预演）。"""
    try:
        run = sync_engine.start_sync_job(job_id, dry_run=dry_run)
        _audit_ok("trigger_sync_job", source_path=job_id, details=f"dry_run={dry_run}, run_id={run['id']}")
        return {"ok": True, "run": run}
    except Exception as exc:
        _audit_err("trigger_sync_job", exc, source_path=job_id)
        raise


@mcp_server.tool()
async def get_ai_audit_logs(limit: int = 50) -> dict[str, Any]:
    """查看最近的 AI 文件操作审计日志。"""
    return {"logs": db.list_audit_logs(limit=max(1, min(limit, 200)))}


# ── Unified Cross-AI / Cross-Device Memory Tools ────────────────────────────

@mcp_server.tool()
async def memory_get_context(
    query: str = "",
    limit_memories: int = 15,
    limit_activities: int = 15,
) -> dict[str, Any]:
    """获取跨端统一记忆上下文：返回置顶长期记忆、相关记忆、最近跨设备/跨 AI 操作动态和汇总统计。"""
    return memory.get_context(
        query=query,
        limit_memories=max(1, min(limit_memories, 50)),
        limit_activities=max(1, min(limit_activities, 50)),
    )


@mcp_server.tool()
async def memory_search(
    query: str = "",
    kind: Literal["all", "memory", "activity"] = "all",
    source_ai: str = "",
    device_name: str = "",
    category: str = "",
    project_name: str = "",
    limit: int = 30,
) -> dict[str, Any]:
    """全文检索共享记忆库与跨端操作动态（支持中英文关键字及 AI 工具、设备、项目、分类过滤）。"""
    items = memory.search_all(
        query=query,
        kind=kind,
        source_ai=source_ai,
        device_name=device_name,
        category=category,
        project_name=project_name,
        limit=max(1, min(limit, 100)),
    )
    return {"count": len(items), "items": items}


@mcp_server.tool()
async def memory_save(
    title: str,
    content: str,
    category: Literal["profile", "project", "device", "decision", "note", "todo"] = "note",
    tags: list[str] | None = None,
    source_ai: str = "unknown",
    device_name: str = "",
    project_name: str = "",
    pinned: bool = False,
    importance: int = 3,
    memory_id: str = "",
) -> dict[str, Any]:
    """保存或更新一条跨端长期记忆（按 memory_id 或同标题+分类自动去重更新）。严禁写入密码/Token。"""
    item = memory.save_memory(
        title=title,
        content=content,
        category=category,
        tags=tags or [],
        source_ai=source_ai,
        device_name=device_name,
        project_name=project_name,
        pinned=pinned,
        importance=importance,
        memory_id=memory_id,
    )
    _audit_ok("memory_save", source_path=item["id"], target_path=title, details=f"{source_ai}@{device_name}")
    return {"ok": True, "item": item}


@mcp_server.tool()
async def memory_delete(memory_id: str) -> dict[str, Any]:
    """删除指定 ID 的长期记忆条目。"""
    ok = memory.delete_memory(memory_id)
    if not ok:
        raise KeyError(f"记忆条目不存在: {memory_id}")
    _audit_ok("memory_delete", source_path=memory_id)
    return {"ok": True, "deleted_id": memory_id}


@mcp_server.tool()
async def memory_log_activity(
    title: str,
    summary: str,
    source_ai: str = "unknown",
    device_name: str = "",
    project_name: str = "",
    workspace_path: str = "",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """记录一条跨 AI / 跨设备操作动态到统一时间线（用于任务完成后同步给其他 AI 工具查看）。"""
    item = memory.log_activity(
        title=title,
        summary=summary,
        source_ai=source_ai,
        device_name=device_name,
        project_name=project_name,
        workspace_path=workspace_path,
        tags=tags or [],
    )
    _audit_ok("memory_log_activity", source_path=item["id"], target_path=title, details=f"{source_ai}@{device_name}")
    return {"ok": True, "item": item}


@mcp_server.tool()
async def memory_get_timeline(
    days: int = 14,
    source_ai: str = "",
    device_name: str = "",
    project_name: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    """按时间倒序查看最近 N 天在各设备、各 AI 工具（Codex/Antigravity/Cursor 等）上的操作历史时间线。"""
    items = memory.list_activities(
        source_ai=source_ai,
        device_name=device_name,
        project_name=project_name,
        days=max(0, days),
        limit=max(1, min(limit, 200)),
    )
    return {"count": len(items), "items": items}


# ── Distributed Workspace Federation Tools ──────────────────────────────────

@mcp_server.tool()
async def workspace_list_members() -> dict[str, Any]:
    """列出所有已接入分布式 Workspace 联邦索引中心的设备及其文件统计与最后更新时间。"""
    members = workspace_hub.list_members()
    return {"count": len(members), "members": members}


@mcp_server.tool()
async def workspace_locate(
    query: str = "",
    member_id: str = "",
    category: str = "",
    filter_mode: Literal["all", "single", "diff"] = "all",
    limit: int = 50,
) -> dict[str, Any]:
    """跨所有分布式 Workspace 设备定位文件：返回命中文件位于哪几台设备、大小、最新时间与差异状态。"""
    return workspace_hub.search_workspace(
        query=query,
        member_id=member_id,
        category=category,
        filter_mode=filter_mode,
        limit=max(1, min(limit, 200)),
    )


@mcp_server.tool()
async def workspace_browse(
    path: str = "",
    member_id: str = "",
    filter_mode: Literal["all", "single", "diff"] = "all",
) -> dict[str, Any]:
    """浏览分布式 Workspace 统一合并目录树（Union Tree），查看同构目录下各设备的并集与副本归属。"""
    return workspace_hub.get_union_tree(parent_path=path, member_id=member_id, filter_mode=filter_mode)


@mcp_server.tool()
async def workspace_diff(
    left_member_id: str = "",
    right_member_id: str = "",
    category: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    """对比两个分布式 Workspace 设备间的差异，或留空获取全网单副本未备份及版本差异文件总览。"""
    return workspace_hub.diff_workspace(
        left_member_id=left_member_id,
        right_member_id=right_member_id,
        category=category,
        limit=max(1, min(limit, 300)),
    )



@mcp_server.tool()
async def ipad_status() -> dict[str, Any]:
    """查询 M1 iPad Pro（PickatekiiPad）算力节点的实时 IP、电量/温度/健康度、磁盘空间与 4 大常驻服务状态。"""
    return await ipad_control.ipad_status()


@mcp_server.tool()
async def ipad_set_ip(ip: str, port: int = 22) -> dict[str, Any]:
    """手动更新飞牛 device-map.json 中记录的 iPad IP 与 SSH 端口（并同步刷新 4 个服务地址）。"""
    return ipad_control.ipad_set_ip(ip=ip, port=port)


@mcp_server.tool()
async def ipad_exec(command: str, as_root: bool = False, timeout: int = 30) -> dict[str, Any]:
    """通过飞牛专用免密 SSH 通道在 M1 iPad Pro 上远程执行 Shell 命令（自动读取 device-map.json 最新 IP，支持 ffmpeg/tmux/python3 等工具链）。"""
    return await ipad_control.ipad_exec(command=command, as_root=as_root, timeout=timeout)


@mcp_server.tool()
async def ipad_service(service: str, action: str = "status", log_lines: int = 40) -> dict[str, Any]:
    """管理 M1 iPad Pro 常驻服务（service: llama/whisper/picoclaw/health/chargelimiter；action: status/start/stop/restart/logs）。"""
    return await ipad_control.ipad_service(service=service, action=action, log_lines=log_lines)


@mcp_server.tool()
async def ipad_chat(prompt: str, system: str = "", max_tokens: int = 512) -> dict[str, Any]:
    """直接调用 M1 iPad Pro 本地免费的 Qwen3.5-9B Max（Metal GPU）生成回复。"""
    return await ipad_control.ipad_chat(prompt=prompt, system=system, max_tokens=max_tokens)


# Build the Streamable HTTP ASGI app once at import time so mcp_server.session_manager is initialized
from app import publish_mcp
publish_mcp.register(mcp_server, _check_and_audit_node, _audit_ok)

mcp_http_app = mcp_server.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


class McpBearerAuthApp:
    """ASGI middleware enforcing Bearer token authentication and passive MCP client tracking."""

    _MAX_TRACK_BODY = 2 * 1024 * 1024

    def __init__(self, inner_app: Any) -> None:
        self.inner_app = inner_app

    @staticmethod
    def _extract_client_ip(scope: dict[str, Any], headers: dict[str, str]) -> str:
        xff = headers.get("x-forwarded-for", "").strip()
        if xff:
            first = xff.split(",", 1)[0].strip()
            if first:
                return first
        xri = headers.get("x-real-ip", "").strip()
        if xri:
            return xri
        client = scope.get("client")
        if client and isinstance(client, (list, tuple)) and client[0]:
            return str(client[0])
        return "unknown"

    @staticmethod
    def _record_jsonrpc_activity(body: bytes, client_ip: str, user_agent: str) -> None:
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            return
        items = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
        for item in items:
            if not isinstance(item, dict):
                continue
            method = str(item.get("method") or "").strip()
            if not method:
                continue
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
            client_name = ""
            client_version = ""
            tool_name = ""
            source_ai = ""
            device_name = ""
            if method == "initialize":
                ci = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
                client_name = str(ci.get("name") or "")
                client_version = str(ci.get("version") or "")
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                source_ai = str(args.get("source_ai") or "")
                device_name = str(args.get("device_name") or "")
            try:
                db.record_mcp_client_activity(
                    client_ip=client_ip,
                    client_name=client_name,
                    client_version=client_version,
                    source_ai=source_ai,
                    device_name=device_name,
                    user_agent=user_agent,
                    method=method,
                    tool_name=tool_name,
                )
            except Exception:
                return

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            provided: str | None = None
            auth = headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                provided = auth[7:].strip()
            else:
                qs = urllib.parse.parse_qs(scope.get("query_string", b"").decode("utf-8", errors="ignore"))
                if "token" in qs and qs["token"]:
                    provided = qs["token"][0].strip()

            expected = db.get_setting("mcp_api_token") or ""
            if not security.verify_bearer_token(provided, expected):
                body = json.dumps({"detail": "Unauthorized: invalid or missing MCP Bearer token"}).encode("utf-8")
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json; charset=utf-8"),
                            (b"content-length", str(len(body)).encode("ascii")),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return

            if scope.get("path", "") in ("", "/mcp", "/mcp/"):
                scope = {**scope, "path": "/"}

            if scope.get("method", "").upper() == "POST":
                chunks: list[bytes] = []
                total_len = 0
                more_body = True
                while more_body and total_len <= self._MAX_TRACK_BODY:
                    msg = await receive()
                    if msg.get("type") != "http.request":
                        break
                    chunk = msg.get("body", b"")
                    if chunk:
                        chunks.append(chunk)
                        total_len += len(chunk)
                    more_body = bool(msg.get("more_body", False))

                full_body = b"".join(chunks)
                if not more_body and full_body:
                    client_ip = self._extract_client_ip(scope, headers)
                    self._record_jsonrpc_activity(full_body, client_ip, headers.get("user-agent", ""))

                sent_buffered = False

                async def replay_receive() -> dict[str, Any]:
                    nonlocal sent_buffered
                    if not sent_buffered:
                        sent_buffered = True
                        return {"type": "http.request", "body": full_body, "more_body": more_body}
                    return await receive()

                receive = replay_receive

        await self.inner_app(scope, receive, send)
