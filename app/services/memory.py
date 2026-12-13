"""Unified Cross-AI / Cross-Device Memory Hub service with CJK-aware FTS5 search."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from app import db
from app.services import storage

_CJK_RE = re.compile(r"([\u4e00-\u9fff])")


def _cjk_index_text(text: str) -> str:
    """Preserve original words and also space-separate CJK characters for FTS5 matching."""
    raw = (text or "").strip()
    if not raw:
        return ""
    spaced = _CJK_RE.sub(r" \1 ", raw)
    spaced = re.sub(r"\s+", " ", spaced).strip()
    return f"{raw} {spaced}" if spaced != raw else raw


def _parse_tags(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            arr = json.loads(raw)
            if isinstance(arr, list):
                return [str(t).strip() for t in arr if str(t).strip()]
        except Exception:
            return [s.strip() for s in raw.split(",") if s.strip()]
    return []


def _serialize_memory(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _parse_tags(d.get("tags"))
    d["pinned"] = bool(d.get("pinned", 0))
    d["importance"] = int(d.get("importance") or 3)
    d["kind"] = "memory"
    return d


def _serialize_activity(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _parse_tags(d.get("tags"))
    d["kind"] = "activity"
    return d


def _upsert_fts(conn: sqlite3.Connection, kind: str, ref_id: str, title: str, body: str, meta: str) -> None:
    try:
        conn.execute("DELETE FROM memory_search_fts WHERE kind = ? AND ref_id = ?", (kind, ref_id))
        conn.execute(
            "INSERT INTO memory_search_fts(kind, ref_id, title, body, meta) VALUES (?, ?, ?, ?, ?)",
            (kind, ref_id, _cjk_index_text(title), _cjk_index_text(body), _cjk_index_text(meta)),
        )
    except sqlite3.OperationalError:
        pass


def _delete_fts(conn: sqlite3.Connection, kind: str, ref_id: str) -> None:
    try:
        conn.execute("DELETE FROM memory_search_fts WHERE kind = ? AND ref_id = ?", (kind, ref_id))
    except sqlite3.OperationalError:
        pass


def save_memory(
    title: str,
    content: str,
    category: str = "note",
    tags: Optional[list[str]] = None,
    source_ai: str = "web",
    device_name: str = "",
    project_name: str = "",
    pinned: bool = False,
    importance: int = 3,
    memory_id: str = "",
) -> dict[str, Any]:
    now = db.utc_now_iso()
    clean_title = title.strip()
    clean_content = content.strip()
    clean_tags = _parse_tags(tags or [])
    imp = max(1, min(5, int(importance or 3)))

    with db.get_conn() as conn:
        target_id = memory_id.strip()
        if not target_id:
            existing = conn.execute(
                "SELECT id FROM memories WHERE title = ? AND category = ? LIMIT 1",
                (clean_title, category),
            ).fetchone()
            if existing:
                target_id = existing["id"]

        if target_id:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (target_id,)).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE memories SET
                        title = ?, content = ?, category = ?, tags = ?,
                        source_ai = ?, device_name = ?, project_name = ?,
                        pinned = ?, importance = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        clean_title,
                        clean_content,
                        category,
                        json.dumps(clean_tags, ensure_ascii=False),
                        source_ai or row["source_ai"],
                        device_name or row["device_name"],
                        project_name or row["project_name"],
                        1 if pinned else 0,
                        imp,
                        now,
                        target_id,
                    ),
                )
                meta = f"{category} {' '.join(clean_tags)} {source_ai} {device_name} {project_name}"
                _upsert_fts(conn, "memory", target_id, clean_title, clean_content, meta)
                updated = conn.execute("SELECT * FROM memories WHERE id = ?", (target_id,)).fetchone()
                return _serialize_memory(updated)  # type: ignore[arg-type]

        new_id = target_id or str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO memories (
                id, title, content, category, tags, source_ai, device_name, project_name,
                pinned, importance, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id,
                clean_title,
                clean_content,
                category,
                json.dumps(clean_tags, ensure_ascii=False),
                source_ai or "web",
                device_name or "",
                project_name or "",
                1 if pinned else 0,
                imp,
                now,
                now,
            ),
        )
        meta = f"{category} {' '.join(clean_tags)} {source_ai} {device_name} {project_name}"
        _upsert_fts(conn, "memory", new_id, clean_title, clean_content, meta)
        created = conn.execute("SELECT * FROM memories WHERE id = ?", (new_id,)).fetchone()
        return _serialize_memory(created)  # type: ignore[arg-type]


def update_memory(memory_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if not row:
            return None
        cur = _serialize_memory(row)
        title = (data.get("title") if data.get("title") is not None else cur["title"]).strip()
        content = (data.get("content") if data.get("content") is not None else cur["content"]).strip()
        category = data.get("category") if data.get("category") is not None else cur["category"]
        tags = _parse_tags(data["tags"]) if data.get("tags") is not None else cur["tags"]
        source_ai = data.get("source_ai") if data.get("source_ai") is not None else cur["source_ai"]
        device_name = data.get("device_name") if data.get("device_name") is not None else cur["device_name"]
        project_name = data.get("project_name") if data.get("project_name") is not None else cur["project_name"]
        pinned = bool(data["pinned"]) if data.get("pinned") is not None else cur["pinned"]
        importance = max(1, min(5, int(data["importance"]))) if data.get("importance") is not None else cur["importance"]
        now = db.utc_now_iso()

        conn.execute(
            """
            UPDATE memories SET
                title = ?, content = ?, category = ?, tags = ?,
                source_ai = ?, device_name = ?, project_name = ?,
                pinned = ?, importance = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                title,
                content,
                category,
                json.dumps(tags, ensure_ascii=False),
                source_ai,
                device_name,
                project_name,
                1 if pinned else 0,
                importance,
                now,
                memory_id,
            ),
        )
        meta = f"{category} {' '.join(tags)} {source_ai} {device_name} {project_name}"
        _upsert_fts(conn, "memory", memory_id, title, content, meta)
        updated = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return _serialize_memory(updated)  # type: ignore[arg-type]


def delete_memory(memory_id: str) -> bool:
    with db.get_conn() as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        _delete_fts(conn, "memory", memory_id)
        return cur.rowcount > 0


def log_activity(
    title: str,
    summary: str,
    source_ai: str = "unknown",
    device_name: str = "",
    project_name: str = "",
    workspace_path: str = "",
    tags: Optional[list[str]] = None,
) -> dict[str, Any]:
    event_id = str(uuid.uuid4())
    now = db.utc_now_iso()
    clean_title = title.strip()
    clean_summary = summary.strip()
    clean_tags = _parse_tags(tags or [])
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO activity_events (
                id, title, summary, source_ai, device_name, project_name, workspace_path, tags, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                clean_title,
                clean_summary,
                source_ai or "unknown",
                device_name or "",
                project_name or "",
                workspace_path or "",
                json.dumps(clean_tags, ensure_ascii=False),
                now,
            ),
        )
        meta = f"{' '.join(clean_tags)} {source_ai} {device_name} {project_name} {workspace_path}"
        _upsert_fts(conn, "activity", event_id, clean_title, clean_summary, meta)
        row = conn.execute("SELECT * FROM activity_events WHERE id = ?", (event_id,)).fetchone()
        return _serialize_activity(row)  # type: ignore[arg-type]


def delete_activity(activity_id: str) -> bool:
    with db.get_conn() as conn:
        cur = conn.execute("DELETE FROM activity_events WHERE id = ?", (activity_id,))
        _delete_fts(conn, "activity", activity_id)
        return cur.rowcount > 0


def list_memories(
    query: str = "",
    category: str = "",
    source_ai: str = "",
    device_name: str = "",
    project_name: str = "",
    pinned_only: bool = False,
    limit: int = 100,
) -> list[dict[str, Any]]:
    if query.strip():
        return search_all(
            query=query,
            kind="memory",
            source_ai=source_ai,
            device_name=device_name,
            category=category,
            project_name=project_name,
            limit=limit,
        )
    clauses: list[str] = []
    params: list[Any] = []
    if category:
        clauses.append("category = ?")
        params.append(category)
    if source_ai:
        clauses.append("LOWER(source_ai) = LOWER(?)")
        params.append(source_ai)
    if device_name:
        clauses.append("LOWER(device_name) = LOWER(?)")
        params.append(device_name)
    if project_name:
        clauses.append("LOWER(project_name) = LOWER(?)")
        params.append(project_name)
    if pinned_only:
        clauses.append("pinned = 1")

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, min(limit, 500)))
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM memories {where} ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [_serialize_memory(r) for r in rows]


def list_activities(
    query: str = "",
    source_ai: str = "",
    device_name: str = "",
    project_name: str = "",
    days: int = 0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    if query.strip():
        return search_all(
            query=query,
            kind="activity",
            source_ai=source_ai,
            device_name=device_name,
            project_name=project_name,
            limit=limit,
        )
    clauses: list[str] = []
    params: list[Any] = []
    if source_ai:
        clauses.append("LOWER(source_ai) = LOWER(?)")
        params.append(source_ai)
    if device_name:
        clauses.append("LOWER(device_name) = LOWER(?)")
        params.append(device_name)
    if project_name:
        clauses.append("LOWER(project_name) = LOWER(?)")
        params.append(project_name)
    if days > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        clauses.append("created_at >= ?")
        params.append(cutoff)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, min(limit, 500)))
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM activity_events {where} ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [_serialize_activity(r) for r in rows]


def _build_fts_query(query: str) -> str:
    spaced = _CJK_RE.sub(r" \1 ", query)
    tokens = [re.sub(r'["\'*():^]', "", tok) for tok in spaced.split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"' for t in tokens[:10])


def search_all(
    query: str = "",
    kind: Literal["all", "memory", "activity"] = "all",
    source_ai: str = "",
    device_name: str = "",
    category: str = "",
    project_name: str = "",
    limit: int = 30,
) -> list[dict[str, Any]]:
    q = query.strip()
    if not q:
        results: list[dict[str, Any]] = []
        if kind in ("all", "memory"):
            results.extend(
                list_memories(
                    category=category,
                    source_ai=source_ai,
                    device_name=device_name,
                    project_name=project_name,
                    limit=limit,
                )
            )
        if kind in ("all", "activity") and not category:
            results.extend(
                list_activities(
                    source_ai=source_ai,
                    device_name=device_name,
                    project_name=project_name,
                    limit=limit,
                )
            )
        return results[:limit]

    terms = [t.lower() for t in re.split(r"\s+", q) if t]
    matched_ids: dict[tuple[str, str], float] = {}

    with db.get_conn() as conn:
        fts_expr = _build_fts_query(q)
        if fts_expr:
            try:
                fts_rows = conn.execute(
                    "SELECT kind, ref_id, bm25(memory_search_fts) AS rank FROM memory_search_fts WHERE memory_search_fts MATCH ? LIMIT 200",
                    (fts_expr,),
                ).fetchall()
                for fr in fts_rows:
                    if kind != "all" and fr["kind"] != kind:
                        continue
                    matched_ids[(fr["kind"], fr["ref_id"])] = float(-fr["rank"])
            except sqlite3.OperationalError:
                pass

        # LIKE fallback across memories & activities so substring matches always work
        if kind in ("all", "memory"):
            like_clauses = [
                "(LOWER(title) LIKE ? OR LOWER(content) LIKE ? OR LOWER(tags) LIKE ? OR LOWER(project_name) LIKE ?)"
                for _ in terms
            ]
            like_params: list[Any] = []
            for t in terms:
                pat = f"%{t}%"
                like_params.extend([pat, pat, pat, pat])
            for mr in conn.execute(
                f"SELECT id FROM memories WHERE {' AND '.join(like_clauses)} LIMIT 200", like_params
            ).fetchall():
                matched_ids.setdefault(("memory", mr["id"]), 0.5)

        if kind in ("all", "activity") and not category:
            like_clauses = [
                "(LOWER(title) LIKE ? OR LOWER(summary) LIKE ? OR LOWER(tags) LIKE ? OR LOWER(project_name) LIKE ?)"
                for _ in terms
            ]
            like_params = []
            for t in terms:
                pat = f"%{t}%"
                like_params.extend([pat, pat, pat, pat])
            for ar in conn.execute(
                f"SELECT id FROM activity_events WHERE {' AND '.join(like_clauses)} LIMIT 200", like_params
            ).fetchall():
                matched_ids.setdefault(("activity", ar["id"]), 0.4)

        items: list[tuple[float, dict[str, Any]]] = []
        mem_ids = [rid for (k, rid) in matched_ids if k == "memory"]
        act_ids = [rid for (k, rid) in matched_ids if k == "activity"]

        if mem_ids:
            placeholders = ",".join("?" for _ in mem_ids)
            for row in conn.execute(f"SELECT * FROM memories WHERE id IN ({placeholders})", mem_ids).fetchall():
                item = _serialize_memory(row)
                if category and item["category"] != category:
                    continue
                if source_ai and item["source_ai"].lower() != source_ai.lower():
                    continue
                if device_name and item["device_name"].lower() != device_name.lower():
                    continue
                if project_name and item["project_name"].lower() != project_name.lower():
                    continue
                score = matched_ids.get(("memory", item["id"]), 0.5)
                if q.lower() in item["title"].lower():
                    score += 3.0
                if item["pinned"]:
                    score += 2.0
                score += item["importance"] * 0.25
                items.append((score, item))

        if act_ids and not category:
            placeholders = ",".join("?" for _ in act_ids)
            for row in conn.execute(f"SELECT * FROM activity_events WHERE id IN ({placeholders})", act_ids).fetchall():
                item = _serialize_activity(row)
                if source_ai and item["source_ai"].lower() != source_ai.lower():
                    continue
                if device_name and item["device_name"].lower() != device_name.lower():
                    continue
                if project_name and item["project_name"].lower() != project_name.lower():
                    continue
                score = matched_ids.get(("activity", item["id"]), 0.4)
                if q.lower() in item["title"].lower():
                    score += 2.0
                items.append((score, item))

    items.sort(key=lambda pair: (pair[0], pair[1].get("updated_at") or pair[1].get("created_at", "")), reverse=True)
    return [it for _, it in items[: max(1, min(limit, 200))]]


def get_overview() -> dict[str, Any]:
    with db.get_conn() as conn:
        mem_count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        pinned_count = conn.execute("SELECT COUNT(*) FROM memories WHERE pinned = 1").fetchone()[0]
        act_count = conn.execute("SELECT COUNT(*) FROM activity_events").fetchone()[0]
        sources = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT source_ai FROM ("
                "SELECT source_ai FROM memories UNION SELECT source_ai FROM activity_events"
                ") WHERE source_ai != '' ORDER BY source_ai"
            ).fetchall()
        ]
        devices = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT device_name FROM ("
                "SELECT device_name FROM memories UNION SELECT device_name FROM activity_events"
                ") WHERE device_name != '' ORDER BY device_name"
            ).fetchall()
        ]
        projects = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT project_name FROM ("
                "SELECT project_name FROM memories UNION SELECT project_name FROM activity_events"
                ") WHERE project_name != '' ORDER BY project_name"
            ).fetchall()
        ]
    return {
        "memory_count": int(mem_count),
        "pinned_count": int(pinned_count),
        "activity_count": int(act_count),
        "sources": sources,
        "devices": devices,
        "projects": projects,
    }


def _summarize_nodes_sync() -> list[dict[str, Any]]:
    nodes = [n for n in db.list_nodes() if n.get("ai_access") != "disabled"]
    summary: list[dict[str, Any]] = []
    for n in nodes:
        location = (
            n.get("share_or_path") or "/"
            if n.get("protocol") == "local"
            else f"{n.get('host', '')}{':' + str(n['port']) if n.get('port') else ''}/{n.get('share_or_path', '')}".rstrip("/")
        )
        summary.append(
            {
                "node_id": n["id"],
                "name": n["name"],
                "protocol": n["protocol"],
                "nas_brand": n.get("nas_brand", "generic"),
                "location": location,
                "status": n.get("status", "unknown"),
                "ai_access": n.get("ai_access", "full"),
                "total_bytes": n.get("total_bytes"),
                "free_bytes": n.get("free_bytes"),
            }
        )
    return summary


async def collect_storage_catalog(include_top_folders: bool = False) -> list[dict[str, Any]]:
    """Collect all AI-accessible storage nodes, optionally probing top-level folders/drives."""
    catalog = _summarize_nodes_sync()
    if not include_top_folders or not catalog:
        return catalog

    async def _probe(entry: dict[str, Any]) -> None:
        try:
            items = await asyncio.wait_for(storage.list_dir(entry["node_id"], ""), timeout=5.0)
            entry["top_folders"] = [
                {
                    "name": it["name"],
                    "path": it["path"],
                    "is_dir": bool(it["is_dir"]),
                }
                for it in items[:40]
            ]
        except Exception as exc:
            entry["top_folders"] = []
            entry["probe_error"] = str(exc)[:120]

    await asyncio.gather(*(_probe(e) for e in catalog))
    return catalog


def _fmt_gb(val: Optional[int]) -> str:
    if not val:
        return "-"
    gb = val / (1024 ** 3)
    if gb >= 1024:
        return f"{gb / 1024:.2f} TB"
    return f"{gb:.1f} GB"


async def sync_storage_map_to_memory(include_top_folders: bool = True) -> dict[str, Any]:
    """Build and persist the live storage path inventory into pinned Unified Memory."""
    catalog = await collect_storage_catalog(include_top_folders=include_top_folders)
    lines: list[str] = [
        f"自动同步于 {db.utc_now_iso()}，当前共接入 {len(catalog)} 个可访问存储节点（直接传 `node_id` 给 `list_directory` / `search_files` / `read_file_text` 等 MCP 工具即可读写）：",
        "",
    ]
    for idx, n in enumerate(catalog, 1):
        cap = f"总 {_fmt_gb(n.get('total_bytes'))} / 余 {_fmt_gb(n.get('free_bytes'))}"
        lines.append(
            f"{idx}. **{n['name']}** | `node_id`: `{n['node_id']}` | 协议: `{n['protocol']}` | 地址: `{n['location']}` | AI权限: `{n['ai_access']}` | 状态: `{n['status']}` | 容量: {cap}"
        )
        top = n.get("top_folders") or []
        if top:
            sample = ", ".join(f"`{t['path']}`" if t["name"] != t["path"] else f"`{t['name']}`" for t in top[:20])
            lines.append(f"   - 顶层目录/盘符: {sample}")
        elif n.get("probe_error"):
            lines.append(f"   - 探测提示: {n['probe_error']}")

    item = save_memory(
        title="局域网全量存储节点与路径清单",
        content="\n".join(lines),
        category="device",
        tags=["storage-map", "auto-sync", "nas", "paths"],
        source_ai="system",
        device_name="fnOS",
        project_name="lan-nas-hub",
        pinned=True,
        importance=5,
    )
    return {"item": item, "catalog": catalog}


def get_context(query: str = "", limit_memories: int = 15, limit_activities: int = 15) -> dict[str, Any]:
    pinned = list_memories(pinned_only=True, limit=limit_memories)
    relevant = search_all(query=query, kind="memory", limit=limit_memories) if query.strip() else list_memories(limit=limit_memories)
    recent_activities = list_activities(limit=limit_activities)
    return {
        "overview": get_overview(),
        "storage_nodes": _summarize_nodes_sync(),
        "pinned_memories": pinned,
        "relevant_memories": relevant,
        "recent_activities": recent_activities,
    }


def generate_rules_markdown(
    source_ai_hint: str = "ai-client",
    device_name_hint: str = "MY-DEVICE",
    mcp_name: str = "lan-nas-hub",
    catalog: Optional[list[dict[str, Any]]] = None,
) -> str:
    nodes = catalog if catalog is not None else _summarize_nodes_sync()
    storage_rows: list[str] = []
    for n in nodes:
        top = n.get("top_folders") or []
        top_preview = ", ".join(f"`{t['path']}`" for t in top[:10]) if top else "调用 `list_directory` 查看"
        storage_rows.append(
            f"| {n['name']} | `{n['node_id']}` | `{n['protocol']}` (`{n['location']}`) | `{n['ai_access']}` | {top_preview} |"
        )
    storage_table = (
        "\n".join(
            [
                "| 存储节点 | `node_id` | 协议与地址 | AI 权限 | 顶层目录 / 盘符 |",
                "| :--- | :--- | :--- | :--- | :--- |",
                *storage_rows,
            ]
        )
        if storage_rows
        else "_暂无存储节点，请先调用 `get_all_storage_paths` 获取最新节点。_"
    )

    return f"""# 跨端统一记忆与全网存储中枢协作规则（MCP: `{mcp_name}`）

你已连接部署在飞牛 fnOS 上的跨端共享记忆与全网存储中枢（当前客户端：`source_ai="{source_ai_hint}"`，设备：`device_name="{device_name_hint}"`）。

## 1. 对话开始与查找历史时（先查再答）
- 当用户问“我之前干了什么 / 哪个设备上弄过 / 我有什么设备 / 继续之前的任务”，或开启新的实质性工作前，**先调用 `memory_get_context` 或 `memory_search` / `memory_get_timeline`** 检索共享记忆与跨端操作动态。

## 2. 直接连接与管理所有存储（无需向用户索要 IP 或密码）
- 你可直接通过 MCP 工具读写、搜索、整理、查重与同步以下全部局域网存储；若列表有新增设备，随时调用 **`get_all_storage_paths`** 或 **`list_storage_nodes`** 刷新最新 `node_id` 与顶层目录：

{storage_table}

- 常用存储工具：`get_all_storage_paths`、`list_directory`、`search_files`、`read_file_text`、`write_file_text`、`create_directory`、`move_or_rename`、`copy_path`、`batch_move_files`、`analyze_storage_space`、`find_duplicate_files`。

## 3. 完成重要任务后（自动记一笔）
- 完成代码开发、环境配置、系统排查、NAS 部署或重要决策后，**主动调用 `memory_log_activity`** 记录一条简明摘要（填写 `source_ai="{source_ai_hint}"`、`device_name="{device_name_hint}"`、`project_name` 与关键结果/路径），让其他 AI 和其他设备同步知晓。
- 若沉淀出长期有效的信息（用户偏好、固定设备拓扑、项目约定、待办），调用 **`memory_save`**（合理设置 `category` 与 `pinned`）。
- 仅闲聊或简单问答无需写入记忆，避免产生噪音。

## 4. 安全红线（严格遵守）
- **严禁将明文密码、SSH 密钥、API Token、Cookie 写入记忆或活动日志！** 如需记录凭据位置，仅记录路径或别名。
"""
