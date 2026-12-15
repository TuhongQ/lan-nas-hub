"""Thread-safe SQLite database access and schema management."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from app import config
from app.security import decrypt_secret, encrypt_secret

_DB_LOCK = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    with _DB_LOCK:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db() -> None:
    """Create tables if needed and initialize default security settings."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS nodes (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                protocol TEXT NOT NULL CHECK(protocol IN ('local', 'smb', 'webdav')),
                nas_brand TEXT NOT NULL DEFAULT 'generic',
                host TEXT NOT NULL DEFAULT '',
                port INTEGER NOT NULL DEFAULT 0,
                share_or_path TEXT NOT NULL DEFAULT '',
                use_https INTEGER NOT NULL DEFAULT 0,
                verify_ssl INTEGER NOT NULL DEFAULT 0,
                username TEXT NOT NULL DEFAULT '',
                password_enc TEXT NOT NULL DEFAULT '',
                ai_access TEXT NOT NULL DEFAULT 'full'
                    CHECK(ai_access IN ('full', 'safe_trash', 'read_only', 'disabled')),
                notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'unknown'
                    CHECK(status IN ('unknown', 'online', 'offline', 'error')),
                latency_ms REAL,
                total_bytes INTEGER,
                used_bytes INTEGER,
                free_bytes INTEGER,
                last_error TEXT NOT NULL DEFAULT '',
                last_checked_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS metrics_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id TEXT NOT NULL,
                online INTEGER NOT NULL DEFAULT 0,
                latency_ms REAL,
                total_bytes INTEGER,
                used_bytes INTEGER,
                free_bytes INTEGER,
                recorded_at TEXT NOT NULL,
                FOREIGN KEY (node_id) REFERENCES nodes(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_metrics_node_time
                ON metrics_history(node_id, recorded_at);

            CREATE TABLE IF NOT EXISTS sync_jobs (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                source_type TEXT NOT NULL CHECK(source_type IN ('local', 'node')),
                source_node_id TEXT,
                source_path TEXT NOT NULL DEFAULT '',
                target_type TEXT NOT NULL CHECK(target_type IN ('local', 'node')),
                target_node_id TEXT,
                target_path TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'incremental' CHECK(mode IN ('incremental', 'mirror')),
                schedule_type TEXT NOT NULL DEFAULT 'manual'
                    CHECK(schedule_type IN ('manual', 'interval', 'daily')),
                schedule_value TEXT NOT NULL DEFAULT '',
                exclude_patterns TEXT NOT NULL DEFAULT '[]',
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run_at TEXT,
                last_status TEXT,
                last_summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sync_runs (
                id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                dry_run INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'running'
                    CHECK(status IN ('running', 'success', 'failed', 'cancelled')),
                started_at TEXT NOT NULL,
                finished_at TEXT,
                files_copied INTEGER NOT NULL DEFAULT 0,
                files_deleted INTEGER NOT NULL DEFAULT 0,
                bytes_transferred INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL DEFAULT '',
                log_text TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (job_id) REFERENCES sync_jobs(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_sync_runs_job_time
                ON sync_runs(job_id, started_at);

            CREATE TABLE IF NOT EXISTS ai_audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL DEFAULT 'mcp',
                tool_name TEXT NOT NULL,
                node_id TEXT NOT NULL DEFAULT '',
                node_name TEXT NOT NULL DEFAULT '',
                source_path TEXT NOT NULL DEFAULT '',
                target_path TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'success'
                    CHECK(status IN ('success', 'error', 'denied')),
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_audit_time ON ai_audit_logs(created_at DESC);

            CREATE TABLE IF NOT EXISTS trash_items (
                id TEXT PRIMARY KEY,
                node_id TEXT NOT NULL,
                original_path TEXT NOT NULL,
                trash_path TEXT NOT NULL,
                is_dir INTEGER NOT NULL DEFAULT 0,
                size INTEGER NOT NULL DEFAULT 0,
                deleted_by TEXT NOT NULL DEFAULT 'web',
                deleted_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_trash_node ON trash_items(node_id, deleted_at DESC);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'note',
                tags TEXT NOT NULL DEFAULT '[]',
                source_ai TEXT NOT NULL DEFAULT 'web',
                device_name TEXT NOT NULL DEFAULT '',
                project_name TEXT NOT NULL DEFAULT '',
                pinned INTEGER NOT NULL DEFAULT 0,
                importance INTEGER NOT NULL DEFAULT 3,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_memories_rank
                ON memories(pinned DESC, importance DESC, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_memories_source
                ON memories(source_ai, device_name);

            CREATE TABLE IF NOT EXISTS activity_events (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                source_ai TEXT NOT NULL DEFAULT 'unknown',
                device_name TEXT NOT NULL DEFAULT '',
                project_name TEXT NOT NULL DEFAULT '',
                workspace_path TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_activity_time
                ON activity_events(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_activity_source
                ON activity_events(source_ai, device_name);

            CREATE TABLE IF NOT EXISTS mcp_clients (
                client_key TEXT PRIMARY KEY,
                client_name TEXT NOT NULL DEFAULT '',
                client_version TEXT NOT NULL DEFAULT '',
                client_ip TEXT NOT NULL DEFAULT '',
                network_zone TEXT NOT NULL DEFAULT '',
                device_name TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                last_method TEXT NOT NULL DEFAULT '',
                last_tool TEXT NOT NULL DEFAULT '',
                call_count INTEGER NOT NULL DEFAULT 0,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_mcp_clients_seen
                ON mcp_clients(last_seen_at DESC);

            CREATE TABLE IF NOT EXISTS workspace_members (
                member_id TEXT PRIMARY KEY,
                device_name TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'push' CHECK(source_type IN ('push', 'node')),
                node_id TEXT NOT NULL DEFAULT '',
                sub_path TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT '',
                workspace_root TEXT NOT NULL DEFAULT '',
                workspace_version TEXT NOT NULL DEFAULT '2.0.0',
                total_dirs INTEGER NOT NULL DEFAULT 0,
                total_files INTEGER NOT NULL DEFAULT 0,
                total_bytes INTEGER NOT NULL DEFAULT 0,
                categories_summary TEXT NOT NULL DEFAULT '{}',
                last_indexed_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ws_members_updated
                ON workspace_members(last_indexed_at DESC);

            CREATE TABLE IF NOT EXISTS workspace_entries (
                member_id TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                parent_path TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                is_dir INTEGER NOT NULL DEFAULT 0,
                category TEXT NOT NULL DEFAULT '',
                extension TEXT NOT NULL DEFAULT '',
                size INTEGER NOT NULL DEFAULT 0,
                mtime_ts REAL NOT NULL DEFAULT 0,
                modified_time TEXT NOT NULL DEFAULT '',
                project TEXT NOT NULL DEFAULT '',
                version TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '',
                sha256 TEXT NOT NULL DEFAULT '',
                archive_state TEXT NOT NULL DEFAULT 'active',
                PRIMARY KEY (member_id, rel_path),
                FOREIGN KEY (member_id) REFERENCES workspace_members(member_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_ws_entries_parent
                ON workspace_entries(parent_path, is_dir DESC, name);
            CREATE INDEX IF NOT EXISTS idx_ws_entries_rel
                ON workspace_entries(rel_path);
            CREATE INDEX IF NOT EXISTS idx_ws_entries_cat
                ON workspace_entries(category, member_id);
            """
        )
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_search_fts USING fts5(
                    kind UNINDEXED,
                    ref_id UNINDEXED,
                    title,
                    body,
                    meta,
                    tokenize='unicode61'
                );
                """
            )
        except sqlite3.OperationalError:
            pass

    # Ensure API token and session signing key exist
    env_token = os.getenv("NAS_HUB_API_TOKEN", "").strip()
    if env_token:
        set_setting("mcp_api_token", env_token)
    elif not get_setting("mcp_api_token"):
        set_setting("mcp_api_token", secrets.token_urlsafe(32))

    if not get_setting("session_signing_key"):
        set_setting("session_signing_key", secrets.token_urlsafe(32))


# ── Settings ────────────────────────────────────────────────────────────────

def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def delete_setting(key: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))


# ── Nodes ───────────────────────────────────────────────────────────────────

def serialize_node(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    pwd_enc = d.pop("password_enc", "") or ""
    d["has_password"] = bool(pwd_enc)
    d["use_https"] = bool(d.get("use_https", 0))
    d["verify_ssl"] = bool(d.get("verify_ssl", 0))
    return d


def list_nodes() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM nodes ORDER BY created_at ASC").fetchall()
        return [serialize_node(r) for r in rows]


def get_node(node_id: str) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        return serialize_node(row) if row else None


def get_node_with_secret(node_id: str) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        pwd_enc = d.pop("password_enc", "") or ""
        d["password"] = decrypt_secret(pwd_enc)
        d["has_password"] = bool(pwd_enc)
        d["use_https"] = bool(d.get("use_https", 0))
        d["verify_ssl"] = bool(d.get("verify_ssl", 0))
        return d


def create_node(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    node_id = data.get("id") or str(uuid.uuid4())
    password = data.get("password") or ""
    password_enc = encrypt_secret(password)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO nodes (
                id, name, protocol, nas_brand, host, port, share_or_path,
                use_https, verify_ssl, username, password_enc, ai_access, notes,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?, ?)
            """,
            (
                node_id,
                data["name"],
                data["protocol"],
                data.get("nas_brand", "generic"),
                data.get("host", ""),
                int(data.get("port") or 0),
                data.get("share_or_path", ""),
                1 if data.get("use_https") else 0,
                1 if data.get("verify_ssl") else 0,
                data.get("username", ""),
                password_enc,
                data.get("ai_access", "full"),
                data.get("notes", ""),
                now,
                now,
            ),
        )
    return get_node(node_id)  # type: ignore[return-value]


def update_node(node_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not existing:
            return None
        fields: list[str] = []
        values: list[Any] = []
        for col in ("name", "protocol", "nas_brand", "host", "share_or_path", "username", "ai_access", "notes"):
            if col in data and data[col] is not None:
                fields.append(f"{col} = ?")
                values.append(data[col])
        if "port" in data and data["port"] is not None:
            fields.append("port = ?")
            values.append(int(data["port"]))
        for bool_col in ("use_https", "verify_ssl"):
            if bool_col in data and data[bool_col] is not None:
                fields.append(f"{bool_col} = ?")
                values.append(1 if data[bool_col] else 0)
        if data.get("clear_password"):
            fields.append("password_enc = ?")
            values.append("")
        elif data.get("password"):
            fields.append("password_enc = ?")
            values.append(encrypt_secret(data["password"]))

        if not fields:
            return serialize_node(existing)

        fields.append("updated_at = ?")
        values.append(utc_now_iso())
        values.append(node_id)
        conn.execute(f"UPDATE nodes SET {', '.join(fields)} WHERE id = ?", values)
    return get_node(node_id)


def update_node_status(
    node_id: str,
    status: str,
    latency_ms: Optional[float],
    total_bytes: Optional[int],
    used_bytes: Optional[int],
    free_bytes: Optional[int],
    last_error: str = "",
) -> None:
    now = utc_now_iso()
    with get_conn() as conn:
        if status == "online" and total_bytes is None:
            prev = conn.execute(
                "SELECT total_bytes, used_bytes, free_bytes FROM nodes WHERE id = ?",
                (node_id,),
            ).fetchone()
            if prev is not None and prev["total_bytes"] is not None:
                total_bytes = prev["total_bytes"]
                used_bytes = prev["used_bytes"]
                free_bytes = prev["free_bytes"]
        conn.execute(
            """
            UPDATE nodes SET
                status = ?, latency_ms = ?, total_bytes = ?, used_bytes = ?, free_bytes = ?,
                last_error = ?, last_checked_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, latency_ms, total_bytes, used_bytes, free_bytes, last_error, now, now, node_id),
        )
        conn.execute(
            """
            INSERT INTO metrics_history (node_id, online, latency_ms, total_bytes, used_bytes, free_bytes, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (node_id, 1 if status == "online" else 0, latency_ms, total_bytes, used_bytes, free_bytes, now),
        )


def delete_node(node_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        return cur.rowcount > 0


def get_node_metrics(node_id: str, limit: int = 120) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM metrics_history WHERE node_id = ? ORDER BY id DESC LIMIT ?",
            (node_id, limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]


def prune_old_metrics(days: int = 30) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM metrics_history WHERE recorded_at < ?", (cutoff,))
        return cur.rowcount


def auto_register_fnos_volumes() -> list[dict[str, Any]]:
    """Auto-register mounted directories under FNOS_MOUNT_ROOT if not already configured."""
    mount_root = config.FNOS_MOUNT_ROOT
    if not mount_root.exists() or not mount_root.is_dir():
        return []
    existing = list_nodes()
    existing_paths = {
        os.path.normpath(n["share_or_path"])
        for n in existing
        if n["protocol"] == "local"
    }
    created: list[dict[str, Any]] = []
    for child in sorted(mount_root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        norm_child = os.path.normpath(str(child))
        if norm_child in existing_paths:
            continue
        node = create_node(
            {
                "name": f"飞牛存储 ({child.name})",
                "protocol": "local",
                "nas_brand": "fnos",
                "host": "localhost",
                "port": 0,
                "share_or_path": norm_child,
                "ai_access": "full",
                "notes": "容器挂载自动识别的飞牛 fnOS 存储卷",
            }
        )
        created.append(node)
    return created


# ── Sync Jobs & Runs ────────────────────────────────────────────────────────

def _serialize_sync_job(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["exclude_patterns"] = json.loads(d.get("exclude_patterns") or "[]")
    except Exception:
        d["exclude_patterns"] = []
    d["enabled"] = bool(d.get("enabled", 1))
    return d


def list_sync_jobs() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM sync_jobs ORDER BY created_at DESC").fetchall()
        return [_serialize_sync_job(r) for r in rows]


def get_sync_job(job_id: str) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM sync_jobs WHERE id = ?", (job_id,)).fetchone()
        return _serialize_sync_job(row) if row else None


def create_sync_job(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    job_id = data.get("id") or str(uuid.uuid4())
    excludes = json.dumps(data.get("exclude_patterns") or [], ensure_ascii=False)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sync_jobs (
                id, name, source_type, source_node_id, source_path,
                target_type, target_node_id, target_path, mode,
                schedule_type, schedule_value, exclude_patterns, enabled,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                data["name"],
                data["source_type"],
                data.get("source_node_id"),
                data.get("source_path", ""),
                data["target_type"],
                data.get("target_node_id"),
                data.get("target_path", ""),
                data.get("mode", "incremental"),
                data.get("schedule_type", "manual"),
                data.get("schedule_value", ""),
                excludes,
                1 if data.get("enabled", True) else 0,
                now,
                now,
            ),
        )
    return get_sync_job(job_id)  # type: ignore[return-value]


def update_sync_job(job_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM sync_jobs WHERE id = ?", (job_id,)).fetchone()
        if not existing:
            return None
        fields: list[str] = []
        values: list[Any] = []
        for col in (
            "name",
            "source_type",
            "source_node_id",
            "source_path",
            "target_type",
            "target_node_id",
            "target_path",
            "mode",
            "schedule_type",
            "schedule_value",
        ):
            if col in data and data[col] is not None:
                fields.append(f"{col} = ?")
                values.append(data[col])
        if "exclude_patterns" in data and data["exclude_patterns"] is not None:
            fields.append("exclude_patterns = ?")
            values.append(json.dumps(data["exclude_patterns"], ensure_ascii=False))
        if "enabled" in data and data["enabled"] is not None:
            fields.append("enabled = ?")
            values.append(1 if data["enabled"] else 0)
        if not fields:
            return _serialize_sync_job(existing)
        fields.append("updated_at = ?")
        values.append(utc_now_iso())
        values.append(job_id)
        conn.execute(f"UPDATE sync_jobs SET {', '.join(fields)} WHERE id = ?", values)
    return get_sync_job(job_id)


def delete_sync_job(job_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM sync_jobs WHERE id = ?", (job_id,))
        return cur.rowcount > 0


def create_sync_run(job_id: str, dry_run: bool) -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sync_runs (id, job_id, dry_run, status, started_at, summary, log_text)
            VALUES (?, ?, ?, 'running', ?, '正在执行...', '')
            """,
            (run_id, job_id, 1 if dry_run else 0, now),
        )
    return get_sync_run(run_id)  # type: ignore[return-value]


def finish_sync_run(
    run_id: str,
    job_id: str,
    status: str,
    files_copied: int,
    files_deleted: int,
    bytes_transferred: int,
    summary: str,
    log_text: str,
) -> None:
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE sync_runs SET
                status = ?, finished_at = ?, files_copied = ?, files_deleted = ?,
                bytes_transferred = ?, summary = ?, log_text = ?
            WHERE id = ?
            """,
            (status, now, files_copied, files_deleted, bytes_transferred, summary, log_text, run_id),
        )
        conn.execute(
            """
            UPDATE sync_jobs SET last_run_at = ?, last_status = ?, last_summary = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, status, summary, now, job_id),
        )


def list_sync_runs(job_id: Optional[str] = None, limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if job_id:
            rows = conn.execute(
                """
                SELECT r.*, j.name AS job_name
                FROM sync_runs r LEFT JOIN sync_jobs j ON r.job_id = j.id
                WHERE r.job_id = ?
                ORDER BY r.started_at DESC LIMIT ?
                """,
                (job_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT r.*, j.name AS job_name
                FROM sync_runs r LEFT JOIN sync_jobs j ON r.job_id = j.id
                ORDER BY r.started_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["dry_run"] = bool(d.get("dry_run", 0))
            result.append(d)
        return result


def get_sync_run(run_id: str) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT r.*, j.name AS job_name
            FROM sync_runs r LEFT JOIN sync_jobs j ON r.job_id = j.id
            WHERE r.id = ?
            """,
            (run_id,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["dry_run"] = bool(d.get("dry_run", 0))
        return d


# ── AI Audit Logs & Trash ───────────────────────────────────────────────────

def record_audit_log(
    tool_name: str,
    node_id: str = "",
    node_name: str = "",
    source_path: str = "",
    target_path: str = "",
    status: str = "success",
    details: str = "",
    actor: str = "mcp",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO ai_audit_logs (
                actor, tool_name, node_id, node_name, source_path, target_path, status, details, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (actor, tool_name, node_id, node_name, source_path, target_path, status, details, utc_now_iso()),
        )


def list_audit_logs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_audit_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def add_trash_item(
    node_id: str,
    original_path: str,
    trash_path: str,
    is_dir: bool,
    size: int,
    deleted_by: str = "web",
) -> dict[str, Any]:
    item_id = str(uuid.uuid4())
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO trash_items (id, node_id, original_path, trash_path, is_dir, size, deleted_by, deleted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (item_id, node_id, original_path, trash_path, 1 if is_dir else 0, int(size), deleted_by, now),
        )
    return get_trash_item(item_id)  # type: ignore[return-value]


def get_trash_item(item_id: str) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT t.*, n.name AS node_name
            FROM trash_items t LEFT JOIN nodes n ON t.node_id = n.id
            WHERE t.id = ?
            """,
            (item_id,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["is_dir"] = bool(d.get("is_dir", 0))
        return d


def list_trash_items(node_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if node_id:
            rows = conn.execute(
                """
                SELECT t.*, n.name AS node_name
                FROM trash_items t LEFT JOIN nodes n ON t.node_id = n.id
                WHERE t.node_id = ?
                ORDER BY t.deleted_at DESC LIMIT ?
                """,
                (node_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT t.*, n.name AS node_name
                FROM trash_items t LEFT JOIN nodes n ON t.node_id = n.id
                ORDER BY t.deleted_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        res = []
        for r in rows:
            d = dict(r)
            d["is_dir"] = bool(d.get("is_dir", 0))
            res.append(d)
        return res


def delete_trash_record(item_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM trash_items WHERE id = ?", (item_id,))
        return cur.rowcount > 0


# ── MCP Clients ─────────────────────────────────────────────────────────────

def normalize_client_ip(ip: str) -> str:
    clean = (ip or "").strip()
    if clean.startswith("::ffff:"):
        clean = clean[7:]
    return clean or "unknown"


def classify_network_zone(ip: str) -> str:
    norm = normalize_client_ip(ip).lower()
    if norm in ("127.0.0.1", "::1", "localhost", "testclient"):
        return "本机"
    if norm.startswith(("192.168.191.", "10.147.", "100.")):
        return "ZeroTier / 异地组网"
    if norm.startswith(("192.168.", "10.", "172.")):
        return "家庭局域网"
    return "外部网络"


def _infer_client_name_from_ua(user_agent: str) -> str:
    ua = (user_agent or "").strip()
    low = ua.lower()
    for token, label in (
        ("antigravity", "Antigravity"),
        ("codex", "Codex"),
        ("cursor", "Cursor"),
        ("claude", "Claude"),
        ("cherry", "Cherry Studio"),
        ("windsurf", "Windsurf"),
    ):
        if token in low:
            return label
    if ua:
        head = ua.split("/", 1)[0].strip()[:32]
        if head:
            return head
    return "MCP Client"


def _make_client_key(ip: str, name: str) -> str:
    raw = f"{ip}|{name.strip().lower()}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def record_mcp_client_activity(
    client_ip: str,
    client_name: str = "",
    client_version: str = "",
    source_ai: str = "",
    device_name: str = "",
    user_agent: str = "",
    method: str = "",
    tool_name: str = "",
) -> dict[str, Any]:
    ip = normalize_client_ip(client_ip)
    zone = classify_network_zone(ip)
    ua = (user_agent or "").strip()[:200]
    clean_name = (client_name or "").strip()[:80]
    clean_ver = (client_version or "").strip()[:40]
    clean_ai = (source_ai or "").strip()[:60]
    if clean_ai.lower() in ("", "unknown"):
        clean_ai = ""
    clean_dev = (device_name or "").strip()[:80]
    clean_method = (method or "").strip()[:60]
    clean_tool = (tool_name or "").strip()[:80]
    now = utc_now_iso()

    with get_conn() as conn:
        existing = None
        key = ""
        if clean_name:
            key = _make_client_key(ip, clean_name)
            existing = conn.execute("SELECT * FROM mcp_clients WHERE client_key = ?", (key,)).fetchone()
        else:
            if clean_ai:
                ip_rows = conn.execute(
                    "SELECT * FROM mcp_clients WHERE client_ip = ? ORDER BY last_seen_at DESC",
                    (ip,),
                ).fetchall()
                ai_key = _make_client_key(ip, clean_ai)
                for r in ip_rows:
                    if r["client_key"] == ai_key or clean_ai.lower() in (r["client_name"] or "").lower():
                        existing = r
                        break
            if existing is None and ua:
                existing = conn.execute(
                    "SELECT * FROM mcp_clients WHERE client_ip = ? AND user_agent = ? ORDER BY last_seen_at DESC LIMIT 1",
                    (ip, ua),
                ).fetchone()
            if existing is None:
                existing = conn.execute(
                    "SELECT * FROM mcp_clients WHERE client_ip = ? ORDER BY last_seen_at DESC LIMIT 1",
                    (ip,),
                ).fetchone()

            if existing is not None:
                key = existing["client_key"]
            else:
                display_name = clean_ai or _infer_client_name_from_ua(ua)
                key = _make_client_key(ip, display_name)

        if existing is not None:
            new_name = clean_name
            if not new_name and clean_ai and (existing["client_name"] or "") == "MCP Client":
                new_name = clean_ai
            conn.execute(
                """
                UPDATE mcp_clients SET
                    client_name = COALESCE(NULLIF(?, ''), client_name),
                    client_version = COALESCE(NULLIF(?, ''), client_version),
                    network_zone = ?,
                    device_name = COALESCE(NULLIF(?, ''), device_name),
                    user_agent = COALESCE(NULLIF(?, ''), user_agent),
                    last_method = COALESCE(NULLIF(?, ''), last_method),
                    last_tool = CASE WHEN ? != '' THEN ? ELSE last_tool END,
                    call_count = call_count + 1,
                    last_seen_at = ?
                WHERE client_key = ?
                """,
                (
                    new_name,
                    clean_ver,
                    zone,
                    clean_dev,
                    ua,
                    clean_method,
                    clean_tool,
                    clean_tool,
                    now,
                    key,
                ),
            )
        else:
            initial_name = clean_name or clean_ai or _infer_client_name_from_ua(ua)
            conn.execute(
                """
                INSERT INTO mcp_clients (
                    client_key, client_name, client_version, client_ip, network_zone,
                    device_name, user_agent, last_method, last_tool, call_count,
                    first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    key,
                    initial_name,
                    clean_ver,
                    ip,
                    zone,
                    clean_dev,
                    ua,
                    clean_method,
                    clean_tool,
                    now,
                    now,
                ),
            )

        row = conn.execute("SELECT * FROM mcp_clients WHERE client_key = ?", (key,)).fetchone()
        return dict(row)


def list_mcp_clients(limit: int = 50) -> list[dict[str, Any]]:
    now_dt = datetime.now(timezone.utc)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM mcp_clients ORDER BY last_seen_at DESC LIMIT ?",
            (limit,),
        ).fetchall()

    result: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        age_sec = 0
        try:
            seen_dt = datetime.fromisoformat(d.get("last_seen_at") or "")
            if seen_dt.tzinfo is None:
                seen_dt = seen_dt.replace(tzinfo=timezone.utc)
            age_sec = max(0, int((now_dt - seen_dt).total_seconds()))
        except Exception:
            age_sec = 0

        d["last_seen_ago_sec"] = age_sec
        if age_sec <= 15 * 60:
            d["activity_status"] = "active"
        elif age_sec <= 24 * 3600:
            d["activity_status"] = "idle"
        else:
            d["activity_status"] = "offline"
        result.append(d)
    return result


def delete_mcp_client(client_key: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM mcp_clients WHERE client_key = ?", (client_key,))
        return cur.rowcount > 0
