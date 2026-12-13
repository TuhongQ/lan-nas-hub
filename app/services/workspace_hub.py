"""Distributed Workspace federated index ingestion, Union Tree, diff, search, and safe copy."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app import config, db, security
from app.services import storage

WORKSPACE_LAYOUT: dict[str, list[str]] = {
    "00_Inbox": ["Downloads", "WeChat", "Email", "AirDrop", "Mobile", "ToSort", "Quarantine"],
    "01_Projects": [
        "Work", "Work/Active", "Work/Paused", "Work/Completed",
        "Personal", "Personal/Active", "Personal/Paused", "Personal/Completed",
    ],
    "02_Knowledge": ["Programming", "AI", "Automation", "Video", "NAS", "Devices", "Workflows", "Notes"],
    "03_Assets": ["Video", "Images", "Audio", "Fonts", "Icons", "Templates", "Stock", "Brand"],
    "04_AI": ["Prompts", "Workflows", "Agents", "Models", "Datasets", "Generated", "Conversations", "Evaluations"],
    "05_Media": ["YouTube", "Bilibili", "Douyin", "Xiaohongshu", "Courses", "ProductDemo", "Internal"],
    "06_Release": ["Apps", "Installers", "Documents", "Videos", "Packages", "Checksums"],
    "07_Admin": ["Contracts", "Finance", "Licenses", "Devices", "Accounts", "Certificates", "Private"],
    "08_Indexes": ["ProjectIndex", "AssetIndex", "ReleaseIndex", "DeviceIndex", "ArchiveIndex"],
    "09_Templates": ["Project", "Document", "Media", "AI", "README"],
    "99_Archive": ["Projects", "Assets", "Releases", "Legacy", "ByYear"],
}

SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".venv",
    ".vs",
    "#recycle",
    "@eadir",
    "$recycle.bin",
    ".spotlight-v100",
    ".fseventsd",
    ".trashes",
    config.TRASH_DIR_NAME.lower(),
}
SKIP_FILES = {".ds_store", "thumbs.db", "desktop.ini"}
DEFAULT_EXCLUDED_TOP_DIRS = {"08_indexes", "09_system"}


def make_member_id(device_name: str, workspace_root: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", device_name.lower()).strip("-")[:24] or "device"
    digest = hashlib.sha1(f"{device_name.lower()}|{workspace_root.lower()}".encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}"


def _parent_of(rel_path: str) -> str:
    return rel_path.rsplit("/", 1)[0] if "/" in rel_path else ""


def _parse_mtime_ts(iso_str: str, fallback: float = 0.0) -> float:
    if not iso_str:
        return fallback
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return fallback


def _ts_to_iso(ts: float) -> str:
    if not ts or ts <= 0:
        return ""
    try:
        return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return ""


def _classify_file_replicas(replicas: list[dict[str, Any]]) -> tuple[str, str]:
    if not replicas:
        return "single", ""
    latest_rep = max(
        replicas,
        key=lambda r: (float(r.get("mtime_ts") or 0.0), int(r.get("size") or 0)),
    )
    latest_id = str(latest_rep.get("member_id") or "")
    if len(replicas) == 1:
        return "single", latest_id

    hashes = [str(r.get("sha256") or "").strip() for r in replicas]
    if all(hashes):
        same = len(set(hashes)) == 1
        return ("synced" if same else "diff"), latest_id

    sizes = {int(r.get("size") or 0) for r in replicas}
    if len(sizes) != 1:
        return "diff", latest_id

    mtimes = [float(r.get("mtime_ts") or 0.0) for r in replicas]
    if all(m == 0.0 for m in mtimes) or (max(mtimes) - min(mtimes) <= 5.0):
        return "synced", latest_id
    return "diff", latest_id


def _ensure_ancestor_dirs(
    dir_rows: dict[str, tuple[Any, ...]],
    member_id: str,
    rel_path: str,
    modified_time: str = "",
) -> None:
    cur = _parent_of(rel_path)
    while cur:
        if cur not in dir_rows:
            name = cur.rsplit("/", 1)[-1]
            cat = cur.split("/", 1)[0]
            dir_rows[cur] = (
                member_id,
                cur,
                _parent_of(cur),
                name,
                1,
                cat,
                "",
                0,
                0.0,
                modified_time,
                "",
                "",
                "",
                "",
                "archived" if "99_Archive" in cur.split("/") else "active",
            )
        cur = _parent_of(cur)


def ingest_pushed_index(
    payload: dict[str, Any],
    *,
    override_source_type: Optional[str] = None,
    override_node_id: Optional[str] = None,
    override_sub_path: Optional[str] = None,
) -> dict[str, Any]:
    device_name = (str(payload.get("device_name") or "").strip() or "Unknown-Device")[:80]
    workspace_root = str(payload.get("workspace_root") or "").strip()[:300]
    raw_member_id = str(payload.get("member_id") or "").strip()[:80]
    member_id = re.sub(r"[^A-Za-z0-9._-]", "-", raw_member_id).strip("-") if raw_member_id else ""
    if not member_id:
        member_id = make_member_id(device_name, workspace_root or device_name)

    platform_name = str(payload.get("platform") or "").strip()[:40]
    ws_version = str(payload.get("workspace_version") or "2.0.0").strip()[:40]
    now = db.utc_now_iso()

    dir_rows: dict[str, tuple[Any, ...]] = {}
    file_rows: dict[str, tuple[Any, ...]] = {}
    categories_summary: dict[str, dict[str, int]] = {}
    total_bytes = 0

    for d in payload.get("directories") or []:
        if not isinstance(d, dict):
            continue
        try:
            rel = security.normalize_rel_path(str(d.get("path") or ""))
        except ValueError:
            continue
        if not rel:
            continue
        name = str(d.get("name") or "").strip() or rel.rsplit("/", 1)[-1]
        cat = str(d.get("category") or "").strip() or rel.split("/", 1)[0]
        mtime_str = str(d.get("modified_time") or "")
        mtime_ts = _parse_mtime_ts(mtime_str)
        dir_rows[rel] = (
            member_id,
            rel,
            _parent_of(rel),
            name,
            1,
            cat,
            "",
            0,
            mtime_ts,
            mtime_str,
            "",
            "",
            "",
            "",
            "archived" if "99_Archive" in rel.split("/") else "active",
        )
        _ensure_ancestor_dirs(dir_rows, member_id, rel, modified_time=mtime_str)

    for f in payload.get("files") or []:
        if not isinstance(f, dict):
            continue
        try:
            rel = security.normalize_rel_path(str(f.get("path") or ""))
        except ValueError:
            continue
        if not rel:
            continue
        name = str(f.get("name") or "").strip() or rel.rsplit("/", 1)[-1]
        cat = str(f.get("category") or "").strip() or (rel.split("/", 1)[0] if "/" in rel else "(root)")
        ext = str(f.get("extension") or Path(name).suffix).lower()
        size = max(0, int(f.get("size") or 0))
        mtime_str = str(f.get("modified_time") or "")
        raw_ts = f.get("mtime_ts")
        mtime_ts = float(raw_ts) if raw_ts is not None else _parse_mtime_ts(mtime_str)
        if not mtime_str and mtime_ts > 0:
            mtime_str = _ts_to_iso(mtime_ts)
        project = str(f.get("project") or "")
        version = str(f.get("version") or "")
        status_str = str(f.get("status") or "")
        sha = str(f.get("sha256") or "")
        archive_state = str(f.get("archive_state") or ("archived" if "99_Archive" in rel.split("/") else "active"))

        total_bytes += size
        bucket = categories_summary.setdefault(cat, {"files": 0, "bytes": 0})
        bucket["files"] += 1
        bucket["bytes"] += size

        file_rows[rel] = (
            member_id,
            rel,
            _parent_of(rel),
            name,
            0,
            cat,
            ext,
            size,
            mtime_ts,
            mtime_str,
            project,
            version,
            status_str,
            sha,
            archive_state,
        )
        _ensure_ancestor_dirs(dir_rows, member_id, rel, modified_time=mtime_str)

    all_rows = list(dir_rows.values()) + list(file_rows.values())
    total_dirs = len(dir_rows)
    total_files = len(file_rows)

    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT created_at, source_type, node_id, sub_path FROM workspace_members WHERE member_id = ?",
            (member_id,),
        ).fetchone()
        created_at = existing["created_at"] if existing else now
        source_type = override_source_type or (existing["source_type"] if existing else "push")
        node_id = override_node_id if override_node_id is not None else (existing["node_id"] if existing else "")
        sub_path = override_sub_path if override_sub_path is not None else (existing["sub_path"] if existing else "")

        conn.execute(
            """
            INSERT INTO workspace_members (
                member_id, device_name, source_type, node_id, sub_path,
                platform, workspace_root, workspace_version,
                total_dirs, total_files, total_bytes, categories_summary,
                last_indexed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(member_id) DO UPDATE SET
                device_name = excluded.device_name,
                source_type = excluded.source_type,
                node_id = excluded.node_id,
                sub_path = excluded.sub_path,
                platform = excluded.platform,
                workspace_root = excluded.workspace_root,
                workspace_version = excluded.workspace_version,
                total_dirs = excluded.total_dirs,
                total_files = excluded.total_files,
                total_bytes = excluded.total_bytes,
                categories_summary = excluded.categories_summary,
                last_indexed_at = excluded.last_indexed_at,
                updated_at = excluded.updated_at
            """,
            (
                member_id,
                device_name,
                source_type,
                node_id,
                sub_path,
                platform_name,
                workspace_root,
                ws_version,
                total_dirs,
                total_files,
                total_bytes,
                json.dumps(categories_summary, ensure_ascii=False),
                now,
                created_at,
                now,
            ),
        )
        conn.execute("DELETE FROM workspace_entries WHERE member_id = ?", (member_id,))
        if all_rows:
            conn.executemany(
                """
                INSERT OR REPLACE INTO workspace_entries (
                    member_id, rel_path, parent_path, name, is_dir, category, extension,
                    size, mtime_ts, modified_time, project, version, status, sha256, archive_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                all_rows,
            )

    return {
        "ok": True,
        "member_id": member_id,
        "device_name": device_name,
        "indexed_dirs": total_dirs,
        "indexed_files": total_files,
        "total_bytes": total_bytes,
        "last_indexed_at": now,
    }


def _serialize_member(row: dict[str, Any], node_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    d = dict(row)
    try:
        d["categories_summary"] = json.loads(d.get("categories_summary") or "{}")
    except Exception:
        d["categories_summary"] = {}
    nid = d.get("node_id") or ""
    node = node_map.get(nid)
    d["node_name"] = node["name"] if node else ""
    d["node_status"] = node["status"] if node else ("push" if d.get("source_type") == "push" else "missing")
    d["can_direct_sync"] = bool(node is not None and node.get("ai_access") != "disabled")
    return d


def list_members() -> list[dict[str, Any]]:
    node_map = {n["id"]: n for n in db.list_nodes()}
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM workspace_members ORDER BY last_indexed_at DESC").fetchall()
    return [_serialize_member(dict(r), node_map) for r in rows]


def get_member(member_id: str) -> Optional[dict[str, Any]]:
    node_map = {n["id"]: n for n in db.list_nodes()}
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM workspace_members WHERE member_id = ?", (member_id,)).fetchone()
    return _serialize_member(dict(row), node_map) if row else None


def delete_member(member_id: str) -> bool:
    with db.get_conn() as conn:
        cur = conn.execute("DELETE FROM workspace_members WHERE member_id = ?", (member_id,))
        return cur.rowcount > 0


def register_node_member(
    node_id: str,
    sub_path: str = "",
    device_name: str = "",
    member_id: str = "",
) -> dict[str, Any]:
    node = storage.get_node_or_raise(node_id)
    norm_sub = security.normalize_rel_path(sub_path)
    dev_name = (device_name or "").strip() or node["name"]
    ws_root = f"{node['name']}:{norm_sub or '/'}"
    mid = re.sub(r"[^A-Za-z0-9._-]", "-", member_id.strip()).strip("-") if member_id.strip() else ""
    if not mid:
        mid = make_member_id(dev_name, f"{node_id}:{norm_sub}")

    now = db.utc_now_iso()
    with db.get_conn() as conn:
        existing = conn.execute("SELECT created_at FROM workspace_members WHERE member_id = ?", (mid,)).fetchone()
        created_at = existing["created_at"] if existing else now
        conn.execute(
            """
            INSERT INTO workspace_members (
                member_id, device_name, source_type, node_id, sub_path,
                platform, workspace_root, workspace_version,
                total_dirs, total_files, total_bytes, categories_summary,
                last_indexed_at, created_at, updated_at
            ) VALUES (?, ?, 'node', ?, ?, ?, ?, '2.0.0', 0, 0, 0, '{}', ?, ?, ?)
            ON CONFLICT(member_id) DO UPDATE SET
                device_name = excluded.device_name,
                source_type = 'node',
                node_id = excluded.node_id,
                sub_path = excluded.sub_path,
                platform = excluded.platform,
                workspace_root = excluded.workspace_root,
                updated_at = excluded.updated_at
            """,
            (mid, dev_name, node_id, norm_sub, node["protocol"].upper(), ws_root, now, created_at, now),
        )
    return get_member(mid)  # type: ignore[return-value]


async def init_node_workspace_skeleton(node_id: str, sub_path: str = "") -> dict[str, Any]:
    node = storage.get_node_or_raise(node_id)
    norm_sub = security.normalize_rel_path(sub_path)
    created: list[str] = []

    async def _mk(rel: str) -> None:
        full_rel = f"{norm_sub}/{rel}".strip("/") if norm_sub else rel
        await storage.create_dir(node_id, full_rel)
        created.append(rel)

    for top, children in WORKSPACE_LAYOUT.items():
        await _mk(top)
        for child in children:
            await _mk(f"{top}/{child}")

    return {
        "ok": True,
        "node_id": node_id,
        "node_name": node["name"],
        "sub_path": norm_sub,
        "created_count": len(created),
    }


async def scan_node_member(
    member_id: str,
    *,
    max_depth: int = 8,
    max_files: int = 20000,
    timeout_sec: float = 45.0,
) -> dict[str, Any]:
    member = get_member(member_id)
    if not member:
        raise KeyError(f"工作区成员不存在: {member_id}")
    node_id = member.get("node_id") or ""
    if not node_id:
        raise ValueError("该成员属于远程推送型工作区，请在对应设备运行 hub-push 更新索引")

    node = storage.get_node_or_raise(node_id)
    base_sub = security.normalize_rel_path(member.get("sub_path") or "")

    directories: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    truncated = False
    deadline = time.monotonic() + timeout_sec
    queue: deque[tuple[str, int]] = deque([("", 0)])

    while queue:
        if time.monotonic() >= deadline or len(files) >= max_files:
            truncated = True
            break
        cur_rel, depth = queue.popleft()
        node_rel = f"{base_sub}/{cur_rel}".strip("/") if (base_sub and cur_rel) else (base_sub or cur_rel)
        try:
            items = await asyncio.wait_for(storage.list_dir(node_id, node_rel), timeout=10.0)
        except Exception:
            continue

        for entry in items:
            name = str(entry.get("name") or "")
            low = name.lower()
            if not name or name.startswith("._"):
                continue
            rel = f"{cur_rel}/{name}" if cur_rel else name
            top = rel.split("/", 1)[0].lower()
            if top in DEFAULT_EXCLUDED_TOP_DIRS:
                continue

            is_dir = bool(entry.get("is_dir"))
            if is_dir:
                if low in SKIP_DIRS:
                    continue
                mtime_ts = float(entry.get("mtime") or 0.0)
                directories.append(
                    {
                        "path": rel,
                        "name": name,
                        "category": rel.split("/", 1)[0],
                        "modified_time": _ts_to_iso(mtime_ts),
                    }
                )
                if depth < max_depth:
                    queue.append((rel, depth + 1))
            else:
                if low in SKIP_FILES:
                    continue
                mtime_ts = float(entry.get("mtime") or 0.0)
                files.append(
                    {
                        "path": rel,
                        "name": name,
                        "extension": Path(name).suffix.lower(),
                        "size": int(entry.get("size") or 0),
                        "mtime_ts": mtime_ts,
                        "modified_time": _ts_to_iso(mtime_ts),
                        "project": "",
                        "category": rel.split("/", 1)[0] if "/" in rel else "(root)",
                        "version": "",
                        "status": "",
                        "sha256": "",
                        "archive_state": "archived" if "99_Archive" in rel.split("/") else "active",
                    }
                )
                if len(files) >= max_files:
                    truncated = True
                    break

    res = ingest_pushed_index(
        {
            "schema_version": "2.0",
            "member_id": member["member_id"],
            "device_name": member["device_name"],
            "platform": node["protocol"].upper(),
            "workspace_root": f"{node['name']}:{base_sub or '/'}",
            "workspace_version": "2.0.0",
            "directories": directories,
            "files": files,
        },
        override_source_type="node",
        override_node_id=node_id,
        override_sub_path=base_sub,
    )
    res["truncated"] = truncated
    return res


def _build_breadcrumbs(norm_parent: str) -> list[dict[str, str]]:
    crumbs = [{"name": "Workspace 根目录", "path": ""}]
    if not norm_parent:
        return crumbs
    acc = ""
    for seg in norm_parent.split("/"):
        acc = f"{acc}/{seg}" if acc else seg
        crumbs.append({"name": seg, "path": acc})
    return crumbs


def get_union_tree(
    parent_path: str = "",
    member_id: str = "",
    filter_mode: str = "all",
) -> dict[str, Any]:
    norm_parent = security.normalize_rel_path(parent_path)
    members = list_members()
    member_map = {m["member_id"]: m for m in members}

    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM workspace_entries WHERE parent_path = ?",
            (norm_parent,),
        ).fetchall()

    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for r in rows:
        d = dict(r)
        key = (d["rel_path"], int(d["is_dir"]))
        grouped.setdefault(key, []).append(d)

    items: list[dict[str, Any]] = []
    counts = {"total": 0, "dirs": 0, "files": 0, "single": 0, "synced": 0, "diff": 0}

    for (rel_path, is_dir), reps in grouped.items():
        if member_id and not any(r["member_id"] == member_id for r in reps):
            continue

        replicas: list[dict[str, Any]] = []
        for r in reps:
            m = member_map.get(r["member_id"])
            if not m:
                continue
            replicas.append(
                {
                    "member_id": r["member_id"],
                    "device_name": m["device_name"],
                    "source_type": m["source_type"],
                    "can_direct_sync": m["can_direct_sync"],
                    "size": int(r["size"] or 0),
                    "mtime_ts": float(r["mtime_ts"] or 0.0),
                    "modified_time": r["modified_time"] or "",
                    "sha256": r["sha256"] or "",
                }
            )
        replicas.sort(key=lambda x: x["device_name"].lower())
        if not replicas:
            continue

        name = reps[0]["name"]
        cat = reps[0]["category"]
        if is_dir:
            sync_state = "multi" if len(replicas) > 1 else "single"
            latest_id = replicas[0]["member_id"]
            max_size = 0
            latest_mtime = max((r["modified_time"] for r in replicas), default="")
        else:
            sync_state, latest_id = _classify_file_replicas(replicas)
            max_size = max(r["size"] for r in replicas)
            latest_mtime = next((r["modified_time"] for r in replicas if r["member_id"] == latest_id), "")

        counts["total"] += 1
        if is_dir:
            counts["dirs"] += 1
        else:
            counts["files"] += 1
            if sync_state in counts:
                counts[sync_state] += 1

        if filter_mode == "single" and len(replicas) != 1:
            continue
        if filter_mode == "diff" and (is_dir or sync_state != "diff"):
            continue

        items.append(
            {
                "name": name,
                "path": rel_path,
                "is_dir": bool(is_dir),
                "category": cat,
                "sync_state": sync_state,
                "replica_count": len(replicas),
                "latest_member_id": latest_id,
                "size": max_size,
                "modified_time": latest_mtime,
                "replicas": replicas,
            }
        )

    items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    return {
        "parent_path": norm_parent,
        "breadcrumbs": _build_breadcrumbs(norm_parent),
        "members": members,
        "items": items,
        "counts": counts,
    }


def search_workspace(
    query: str = "",
    member_id: str = "",
    category: str = "",
    filter_mode: str = "all",
    limit: int = 80,
) -> dict[str, Any]:
    members = list_members()
    member_map = {m["member_id"]: m for m in members}
    q_clean = query.strip()

    sql = "SELECT DISTINCT rel_path FROM workspace_entries WHERE is_dir = 0"
    params: list[Any] = []
    if q_clean:
        like_q = f"%{q_clean}%"
        sql += " AND (rel_path LIKE ? COLLATE NOCASE OR name LIKE ? COLLATE NOCASE OR project LIKE ? COLLATE NOCASE)"
        params.extend([like_q, like_q, like_q])
    if category.strip():
        sql += " AND category = ?"
        params.append(category.strip())
    if member_id.strip():
        sql += " AND member_id = ?"
        params.append(member_id.strip())
    sql += " ORDER BY mtime_ts DESC, rel_path ASC LIMIT ?"
    params.append(max(1, min(int(limit) * 3, 1000)))

    with db.get_conn() as conn:
        matched_paths = [r["rel_path"] for r in conn.execute(sql, params).fetchall()]
        if not matched_paths:
            return {"count": 0, "items": [], "results": []}
        placeholders = ",".join("?" for _ in matched_paths)
        rep_rows = conn.execute(
            f"SELECT * FROM workspace_entries WHERE is_dir = 0 AND rel_path IN ({placeholders})",
            matched_paths,
        ).fetchall()

    by_path: dict[str, list[dict[str, Any]]] = {}
    for r in rep_rows:
        by_path.setdefault(r["rel_path"], []).append(dict(r))

    items: list[dict[str, Any]] = []
    flat_results: list[dict[str, Any]] = []

    for rel_path in matched_paths:
        reps = by_path.get(rel_path) or []
        replicas: list[dict[str, Any]] = []
        for r in reps:
            m = member_map.get(r["member_id"])
            if not m:
                continue
            replicas.append(
                {
                    "member_id": r["member_id"],
                    "device_name": m["device_name"],
                    "source_type": m["source_type"],
                    "can_direct_sync": m["can_direct_sync"],
                    "size": int(r["size"] or 0),
                    "mtime_ts": float(r["mtime_ts"] or 0.0),
                    "modified_time": r["modified_time"] or "",
                    "sha256": r["sha256"] or "",
                }
            )
        if not replicas:
            continue
        sync_state, latest_id = _classify_file_replicas(replicas)
        if filter_mode == "single" and len(replicas) != 1:
            continue
        if filter_mode == "diff" and sync_state != "diff":
            continue

        sample = reps[0]
        item = {
            "path": rel_path,
            "name": sample["name"],
            "category": sample["category"],
            "project": sample["project"],
            "sync_state": sync_state,
            "replica_count": len(replicas),
            "latest_member_id": latest_id,
            "size": max(r["size"] for r in replicas),
            "modified_time": next((r["modified_time"] for r in replicas if r["member_id"] == latest_id), ""),
            "replicas": sorted(replicas, key=lambda x: x["device_name"].lower()),
        }
        items.append(item)

        for rep in item["replicas"]:
            if member_id.strip() and rep["member_id"] != member_id.strip():
                continue
            flat_results.append(
                {
                    "member_id": rep["member_id"],
                    "device_name": rep["device_name"],
                    "path": rel_path,
                    "name": sample["name"],
                    "category": sample["category"],
                    "size": rep["size"],
                    "modified_time": rep["modified_time"],
                    "sync_state": sync_state,
                    "replica_count": len(replicas),
                }
            )

        if len(items) >= limit:
            break

    return {
        "count": len(items),
        "items": items,
        "results": flat_results[: max(limit, 50)],
    }


def diff_workspace(
    left_member_id: str = "",
    right_member_id: str = "",
    category: str = "",
    limit: int = 150,
) -> dict[str, Any]:
    members = list_members()
    member_map = {m["member_id"]: m for m in members}
    cap = max(1, min(int(limit), 500))

    if left_member_id and right_member_id:
        with db.get_conn() as conn:
            sql = "SELECT * FROM workspace_entries WHERE is_dir = 0 AND member_id IN (?, ?)"
            params: list[Any] = [left_member_id, right_member_id]
            if category.strip():
                sql += " AND category = ?"
                params.append(category.strip())
            rows = conn.execute(sql, params).fetchall()

        left_map: dict[str, dict[str, Any]] = {}
        right_map: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            if d["member_id"] == left_member_id:
                left_map[d["rel_path"]] = d
            elif d["member_id"] == right_member_id:
                right_map[d["rel_path"]] = d

        all_paths = sorted(set(left_map) | set(right_map))
        left_only: list[dict[str, Any]] = []
        right_only: list[dict[str, Any]] = []
        diff_items: list[dict[str, Any]] = []
        synced_count = 0

        for p in all_paths:
            l_row = left_map.get(p)
            r_row = right_map.get(p)
            if l_row and not r_row:
                if len(left_only) < cap:
                    left_only.append({"path": p, "name": l_row["name"], "size": l_row["size"], "modified_time": l_row["modified_time"]})
            elif r_row and not l_row:
                if len(right_only) < cap:
                    right_only.append({"path": p, "name": r_row["name"], "size": r_row["size"], "modified_time": r_row["modified_time"]})
            elif l_row and r_row:
                state, latest = _classify_file_replicas([l_row, r_row])
                if state == "synced":
                    synced_count += 1
                elif len(diff_items) < cap:
                    diff_items.append(
                        {
                            "path": p,
                            "name": l_row["name"],
                            "latest_member_id": latest,
                            "left": {"size": l_row["size"], "modified_time": l_row["modified_time"]},
                            "right": {"size": r_row["size"], "modified_time": r_row["modified_time"]},
                        }
                    )

        return {
            "mode": "pair",
            "left": member_map.get(left_member_id),
            "right": member_map.get(right_member_id),
            "counts": {
                "left_only": sum(1 for p in all_paths if p in left_map and p not in right_map),
                "right_only": sum(1 for p in all_paths if p in right_map and p not in left_map),
                "diff": sum(
                    1
                    for p in all_paths
                    if p in left_map and p in right_map and _classify_file_replicas([left_map[p], right_map[p]])[0] == "diff"
                ),
                "synced": synced_count,
            },
            "left_only": left_only,
            "right_only": right_only,
            "diff": diff_items,
        }

    # Global summary across all registered members
    with db.get_conn() as conn:
        sql = "SELECT * FROM workspace_entries WHERE is_dir = 0"
        params = []
        if category.strip():
            sql += " AND category = ?"
            params.append(category.strip())
        rows = conn.execute(sql, params).fetchall()

    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        grouped.setdefault(r["rel_path"], []).append(dict(r))

    single_items: list[dict[str, Any]] = []
    diff_items_global: list[dict[str, Any]] = []
    single_count = 0
    diff_count = 0
    synced_count = 0

    for rel_path, reps in sorted(grouped.items()):
        state, latest = _classify_file_replicas(reps)
        rep_summary = [
            {
                "member_id": r["member_id"],
                "device_name": (member_map.get(r["member_id"]) or {}).get("device_name", r["member_id"]),
                "size": int(r["size"] or 0),
                "modified_time": r["modified_time"] or "",
            }
            for r in reps
        ]
        if state == "single":
            single_count += 1
            if len(single_items) < cap:
                single_items.append({"path": rel_path, "name": reps[0]["name"], "replicas": rep_summary})
        elif state == "diff":
            diff_count += 1
            if len(diff_items_global) < cap:
                diff_items_global.append(
                    {"path": rel_path, "name": reps[0]["name"], "latest_member_id": latest, "replicas": rep_summary}
                )
        else:
            synced_count += 1

    return {
        "mode": "global",
        "member_count": len(members),
        "counts": {
            "total_unique_files": len(grouped),
            "single": single_count,
            "diff": diff_count,
            "synced": synced_count,
        },
        "diff": diff_items_global,
        "single": single_items,
    }


async def safe_copy_between_members(
    rel_path: str,
    source_member_id: str,
    target_member_id: str,
    *,
    allow_overwrite: bool = False,
) -> dict[str, Any]:
    norm_rel = security.normalize_rel_path(rel_path)
    if not norm_rel:
        raise ValueError("文件路径不能为空")
    if source_member_id == target_member_id:
        raise ValueError("源设备与目标设备不能相同")

    src = get_member(source_member_id)
    dst = get_member(target_member_id)
    if not src:
        raise KeyError(f"源工作区成员不存在: {source_member_id}")
    if not dst:
        raise KeyError(f"目标工作区成员不存在: {target_member_id}")
    if not src.get("node_id") or not dst.get("node_id"):
        raise ValueError("仅支持已绑定在线存储节点的工作区成员之间直接复制")

    src_sub = security.normalize_rel_path(src.get("sub_path") or "")
    dst_sub = security.normalize_rel_path(dst.get("sub_path") or "")
    src_full = f"{src_sub}/{norm_rel}".strip("/") if src_sub else norm_rel
    dst_full = f"{dst_sub}/{norm_rel}".strip("/") if dst_sub else norm_rel

    if not allow_overwrite:
        exists = False
        try:
            await storage.stat_item(dst["node_id"], dst_full)
            exists = True
        except FileNotFoundError:
            exists = False
        if exists:
            raise FileExistsError(f"目标设备「{dst['device_name']}」已存在同名文件：{norm_rel}（默认禁止覆盖）")

    item = await storage.transfer_path(src["node_id"], src_full, dst["node_id"], dst_full, operation="copy")

    # Immediately update target member's index entries so Union Tree reflects the copy right away
    now_iso = db.utc_now_iso()
    mtime_ts = float(item.get("mtime") or time.time())
    mod_iso = _ts_to_iso(mtime_ts) or now_iso
    size = int(item.get("size") or 0)
    cat = norm_rel.split("/", 1)[0] if "/" in norm_rel else "(root)"
    name = norm_rel.rsplit("/", 1)[-1]
    dir_rows: dict[str, tuple[Any, ...]] = {}
    _ensure_ancestor_dirs(dir_rows, target_member_id, norm_rel, modified_time=mod_iso)

    with db.get_conn() as conn:
        for drow in dir_rows.values():
            conn.execute(
                """
                INSERT OR IGNORE INTO workspace_entries (
                    member_id, rel_path, parent_path, name, is_dir, category, extension,
                    size, mtime_ts, modified_time, project, version, status, sha256, archive_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                drow,
            )
        conn.execute(
            """
            INSERT OR REPLACE INTO workspace_entries (
                member_id, rel_path, parent_path, name, is_dir, category, extension,
                size, mtime_ts, modified_time, project, version, status, sha256, archive_state
            ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, '', '', '', '', ?)
            """,
            (
                target_member_id,
                norm_rel,
                _parent_of(norm_rel),
                name,
                cat,
                Path(name).suffix.lower(),
                size,
                mtime_ts,
                mod_iso,
                "archived" if "99_Archive" in norm_rel.split("/") else "active",
            ),
        )
        counts_row = conn.execute(
            """
            SELECT
                SUM(CASE WHEN is_dir = 1 THEN 1 ELSE 0 END) AS dirs,
                SUM(CASE WHEN is_dir = 0 THEN 1 ELSE 0 END) AS files,
                SUM(CASE WHEN is_dir = 0 THEN size ELSE 0 END) AS bytes
            FROM workspace_entries WHERE member_id = ?
            """,
            (target_member_id,),
        ).fetchone()
        conn.execute(
            """
            UPDATE workspace_members SET
                total_dirs = ?, total_files = ?, total_bytes = ?, updated_at = ?
            WHERE member_id = ?
            """,
            (
                int(counts_row["dirs"] or 0),
                int(counts_row["files"] or 0),
                int(counts_row["bytes"] or 0),
                now_iso,
                target_member_id,
            ),
        )

    db.record_audit_log(
        tool_name="workspace_sync_file",
        node_id=dst["node_id"],
        node_name=dst["device_name"],
        source_path=f"{src['device_name']}:{norm_rel}",
        target_path=f"{dst['device_name']}:{norm_rel}",
        status="success",
        details=f"allow_overwrite={allow_overwrite}, size={size}",
        actor="web",
    )
    return {
        "ok": True,
        "rel_path": norm_rel,
        "source_device": src["device_name"],
        "target_device": dst["device_name"],
        "size": size,
    }
