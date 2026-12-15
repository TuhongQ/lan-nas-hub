"""System snapshot & off-site disaster recovery service.

Creates consistent online SQLite backups (`sqlite3.Connection.backup`),
bundles `nas_hub.db` + `.secret.key` + `manifest.json` (with SHA-256 hashes),
supports off-site push with retention rotation, validation, and atomic restore.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import socket
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from cryptography.fernet import Fernet

from app import config, db, security
from app.services import storage

SNAPSHOT_SETTING_KEY = "snapshot_backup_config"
SNAPSHOT_PREFIX = "lan-nas-hub-snapshot-"
MAX_SNAPSHOT_BYTES = 512 * 1024 * 1024

DEFAULT_SNAPSHOT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "target_node_id": "",
    "target_path": "LAN-NAS-Hub-Snapshots",
    "schedule_type": "daily",
    "schedule_value": "03:30",
    "keep_count": 30,
    "include_secret_key": True,
    "last_run_at": None,
    "last_status": None,
    "last_filename": "",
    "last_size": 0,
    "last_summary": "",
    "last_error": "",
}

_snapshot_push_running = False


def get_snapshot_config() -> dict[str, Any]:
    raw = db.get_setting(SNAPSHOT_SETTING_KEY)
    cfg = dict(DEFAULT_SNAPSHOT_CONFIG)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for key in DEFAULT_SNAPSHOT_CONFIG:
                    if key in parsed and parsed[key] is not None:
                        cfg[key] = parsed[key]
        except json.JSONDecodeError:
            pass
    return cfg


def save_snapshot_config(patch: dict[str, Any]) -> dict[str, Any]:
    cfg = get_snapshot_config()

    if "enabled" in patch and patch["enabled"] is not None:
        cfg["enabled"] = bool(patch["enabled"])
    if "target_node_id" in patch and patch["target_node_id"] is not None:
        cfg["target_node_id"] = str(patch["target_node_id"]).strip()
    if "target_path" in patch and patch["target_path"] is not None:
        norm = security.normalize_rel_path(str(patch["target_path"]))
        cfg["target_path"] = norm or "LAN-NAS-Hub-Snapshots"
    if "include_secret_key" in patch and patch["include_secret_key"] is not None:
        cfg["include_secret_key"] = bool(patch["include_secret_key"])
    if "keep_count" in patch and patch["keep_count"] is not None:
        cfg["keep_count"] = max(1, min(int(patch["keep_count"]), 365))

    if "schedule_type" in patch and patch["schedule_type"] is not None:
        stype = str(patch["schedule_type"]).strip()
        if stype not in ("manual", "interval", "daily"):
            raise ValueError(f"不支持的调度类型: {stype}")
        cfg["schedule_type"] = stype

    if "schedule_value" in patch and patch["schedule_value"] is not None:
        cfg["schedule_value"] = str(patch["schedule_value"]).strip()

    stype = cfg["schedule_type"]
    sval = (cfg.get("schedule_value") or "").strip()
    if stype == "daily":
        if not sval:
            sval = "03:30"
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", sval)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError("每天定时格式必须为 HH:MM（例如 03:30）")
        cfg["schedule_value"] = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
    elif stype == "interval":
        if not sval:
            sval = "1440"
        try:
            minutes = int(sval)
        except ValueError as exc:
            raise ValueError("间隔分钟数必须是正整数") from exc
        if minutes < 1:
            raise ValueError("间隔分钟数必须大于等于 1")
        cfg["schedule_value"] = str(minutes)
    else:
        cfg["schedule_value"] = ""

    if cfg["enabled"] and not cfg["target_node_id"]:
        raise ValueError("启用异机自动容灾前，请先选择目标 NAS 节点")
    if cfg["target_node_id"]:
        storage.get_node_or_raise(cfg["target_node_id"])

    db.set_setting(SNAPSHOT_SETTING_KEY, json.dumps(cfg, ensure_ascii=False))
    return cfg


def _update_snapshot_runtime(**fields: Any) -> dict[str, Any]:
    cfg = get_snapshot_config()
    for k, v in fields.items():
        if k in DEFAULT_SNAPSHOT_CONFIG:
            cfg[k] = v
    db.set_setting(SNAPSHOT_SETTING_KEY, json.dumps(cfg, ensure_ascii=False))
    return cfg


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_snapshot_zip(include_secret_key: bool = True) -> tuple[bytes, str, dict[str, Any]]:
    """Build a consistent SQLite + optional .secret.key snapshot zip in memory."""
    db.init_db()
    if include_secret_key:
        security._ensure_fernet()

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_db = Path(tmp_dir) / "nas_hub.db"
        with db._DB_LOCK:
            src = sqlite3.connect(str(config.DB_PATH), timeout=15.0)
            dst = sqlite3.connect(str(tmp_db))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()

        db_bytes = tmp_db.read_bytes()
        stats: dict[str, int] = {}
        stat_conn = sqlite3.connect(str(tmp_db))
        try:
            stat_queries = (
                ("nodes", "nodes"),
                ("memories", "memories"),
                ("activities", "activity_events"),
                ("sync_jobs", "sync_jobs"),
                ("workspace_members", "workspace_members"),
            )
            for key_name, table in stat_queries:
                try:
                    row = stat_conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                    stats[key_name] = int(row[0]) if row else 0
                except sqlite3.Error:
                    stats[key_name] = 0
        finally:
            stat_conn.close()

    files_meta: dict[str, dict[str, Any]] = {
        "nas_hub.db": {
            "size": len(db_bytes),
            "sha256": _sha256_hex(db_bytes),
        }
    }

    key_bytes: Optional[bytes] = None
    if include_secret_key and config.KEY_PATH.exists():
        key_bytes = config.KEY_PATH.read_bytes()
        files_meta[".secret.key"] = {
            "size": len(key_bytes),
            "sha256": _sha256_hex(key_bytes),
        }

    manifest: dict[str, Any] = {
        "format": "lan-nas-hub-snapshot",
        "version": 1,
        "app_version": "1.0.0",
        "created_at": db.utc_now_iso(),
        "hostname": socket.gethostname(),
        "include_secret_key": bool(key_bytes is not None),
        "files": files_meta,
        "stats": stats,
    }

    now_local = datetime.now()
    ms = now_local.microsecond // 1000
    filename = f"{SNAPSHOT_PREFIX}{now_local.strftime('%Y%m%d-%H%M%S')}-{ms:03d}.zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("nas_hub.db", db_bytes)
        if key_bytes is not None:
            zf.writestr(".secret.key", key_bytes)

    return buf.getvalue(), filename, manifest


def validate_snapshot_zip(zip_bytes: bytes) -> tuple[dict[str, Any], bytes, Optional[bytes]]:
    """Validate snapshot zip structure, checksums, SQLite integrity, and Fernet key."""
    if not zip_bytes:
        raise ValueError("快照文件为空")
    if len(zip_bytes) > MAX_SNAPSHOT_BYTES:
        raise ValueError("快照文件超过 512 MB 上限")

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("无效的 ZIP 快照文件") from exc

    with zf:
        names = zf.namelist()
        for name in names:
            if name.startswith("/") or "\\" in name or ".." in Path(name).parts:
                raise ValueError(f"快照包含非法路径条目: {name}")

        if "manifest.json" not in names or "nas_hub.db" not in names:
            raise ValueError("快照缺少必需的 manifest.json 或 nas_hub.db")

        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"无法解析 manifest.json: {exc}") from exc

        if not isinstance(manifest, dict) or manifest.get("format") != "lan-nas-hub-snapshot":
            raise ValueError("非法的快照格式标识")

        files_meta = manifest.get("files") or {}
        db_bytes = zf.read("nas_hub.db")
        expected_db_sha = (files_meta.get("nas_hub.db") or {}).get("sha256")
        if not expected_db_sha or _sha256_hex(db_bytes) != expected_db_sha:
            raise ValueError("nas_hub.db SHA-256 校验失败，快照可能已损坏或被篡改")

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_db = Path(tmp_dir) / "verify.db"
            tmp_db.write_bytes(db_bytes)
            conn = sqlite3.connect(str(tmp_db))
            try:
                chk = conn.execute("PRAGMA integrity_check;").fetchone()
                if not chk or str(chk[0]).lower() != "ok":
                    raise ValueError(f"SQLite 完整性校验失败: {chk[0] if chk else 'unknown'}")
                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "nodes" not in tables or "settings" not in tables:
                    raise ValueError("快照数据库缺少核心表 (nodes/settings)")
            except sqlite3.Error as exc:
                raise ValueError(f"快照数据库损坏: {exc}") from exc
            finally:
                conn.close()

        key_bytes: Optional[bytes] = None
        if ".secret.key" in names:
            key_bytes = zf.read(".secret.key")
            expected_key_sha = (files_meta.get(".secret.key") or {}).get("sha256")
            if expected_key_sha and _sha256_hex(key_bytes) != expected_key_sha:
                raise ValueError(".secret.key SHA-256 校验失败")
            try:
                Fernet(key_bytes.strip())
            except Exception as exc:
                raise ValueError(f".secret.key 格式无效: {exc}") from exc

        return manifest, db_bytes, key_bytes


def restore_snapshot_zip(zip_bytes: bytes, restore_secret_key: bool = True) -> dict[str, Any]:
    """Verify snapshot, take a pre-restore safety backup, and atomically replace DB/key."""
    manifest, db_bytes, key_bytes = validate_snapshot_zip(zip_bytes)

    pre_backup_name = ""
    if config.DB_PATH.exists():
        pre_dir = config.DATA_DIR / "pre_restore_backups"
        pre_dir.mkdir(parents=True, exist_ok=True)
        try:
            pre_bytes, pre_name, _ = build_snapshot_zip(include_secret_key=True)
            pre_backup_name = f"pre-restore-{pre_name}"
            (pre_dir / pre_backup_name).write_bytes(pre_bytes)
            old_backups = sorted(pre_dir.glob("pre-restore-*.zip"), key=lambda p: p.name, reverse=True)
            for stale in old_backups[3:]:
                stale.unlink(missing_ok=True)
        except Exception:
            pre_backup_name = ""

    with db._DB_LOCK:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp_db = config.DB_PATH.with_name(f"{config.DB_PATH.name}.restore_tmp")
        tmp_db.write_bytes(db_bytes)
        os.replace(tmp_db, config.DB_PATH)
        for suffix in ("-wal", "-shm"):
            wal_path = Path(f"{config.DB_PATH}{suffix}")
            if wal_path.exists():
                wal_path.unlink(missing_ok=True)

        applied_key = False
        if restore_secret_key and key_bytes is not None:
            tmp_key = config.KEY_PATH.with_name(f"{config.KEY_PATH.name}.restore_tmp")
            tmp_key.write_bytes(key_bytes)
            os.replace(tmp_key, config.KEY_PATH)
            if os.name == "posix":
                try:
                    os.chmod(config.KEY_PATH, 0o600)
                except OSError:
                    pass
            applied_key = True

    db.init_db()
    db.record_audit_log(
        actor="web",
        tool_name="system_snapshot_restore",
        status="success",
        details=f"restored_at={manifest.get('created_at', '')}, secret_key={applied_key}",
    )
    return {
        "ok": True,
        "manifest": manifest,
        "restored_secret_key": applied_key,
        "pre_restore_backup": pre_backup_name,
    }


async def _bytes_async_iter(data: bytes, chunk_size: int = 512 * 1024) -> AsyncIterator[bytes]:
    for i in range(0, len(data), chunk_size):
        yield data[i : i + chunk_size]


async def list_remote_snapshots(
    node_id: Optional[str] = None,
    target_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    cfg = get_snapshot_config()
    nid = (node_id if node_id is not None else cfg.get("target_node_id") or "").strip()
    if not nid:
        return []
    rel_dir = security.normalize_rel_path(
        target_path if target_path is not None else cfg.get("target_path", "LAN-NAS-Hub-Snapshots")
    ) or "LAN-NAS-Hub-Snapshots"

    storage.get_node_or_raise(nid)
    try:
        items = await storage.list_dir(nid, rel_dir)
    except FileNotFoundError:
        return []

    snaps = [
        item
        for item in items
        if not item.get("is_dir")
        and str(item.get("name", "")).startswith(SNAPSHOT_PREFIX)
        and str(item.get("name", "")).endswith(".zip")
    ]
    snaps.sort(key=lambda x: str(x.get("name", "")), reverse=True)
    return snaps


async def push_snapshot_to_node(
    node_id: Optional[str] = None,
    target_path: Optional[str] = None,
    keep_count: Optional[int] = None,
    include_secret_key: Optional[bool] = None,
    trigger: str = "manual",
) -> dict[str, Any]:
    global _snapshot_push_running
    if _snapshot_push_running:
        raise RuntimeError("系统快照正在备份中，请稍候")

    _snapshot_push_running = True
    try:
        cfg = get_snapshot_config()
        nid = (node_id if node_id is not None else cfg.get("target_node_id") or "").strip()
        if not nid:
            raise ValueError("请先指定异机快照备份的目标 NAS 节点")
        node = storage.get_node_or_raise(nid)

        rel_dir = security.normalize_rel_path(
            target_path if target_path is not None else cfg.get("target_path", "LAN-NAS-Hub-Snapshots")
        ) or "LAN-NAS-Hub-Snapshots"
        use_keep = max(1, min(int(keep_count if keep_count is not None else cfg.get("keep_count", 30)), 365))
        use_key = bool(cfg.get("include_secret_key", True) if include_secret_key is None else include_secret_key)

        zip_bytes, filename, manifest = await asyncio.to_thread(
            build_snapshot_zip, include_secret_key=use_key
        )
        remote_path = f"{rel_dir}/{filename}"

        await storage.create_dir(nid, rel_dir)
        await storage.write_stream(nid, remote_path, _bytes_async_iter(zip_bytes))

        rotated_deleted = 0
        try:
            existing = await list_remote_snapshots(node_id=nid, target_path=rel_dir)
            for stale in existing[use_keep:]:
                try:
                    await storage.delete_item(nid, stale["path"], soft_trash=False, deleted_by="snapshot")
                    rotated_deleted += 1
                except Exception:
                    pass
        except Exception:
            pass

        summary = (
            f"[{trigger}] 已备份至 {node['name']}/{remote_path} "
            f"({len(zip_bytes)} B，保留上限 {use_keep} 份，清理旧快照 {rotated_deleted} 份)"
        )
        _update_snapshot_runtime(
            last_run_at=db.utc_now_iso(),
            last_status="success",
            last_filename=filename,
            last_size=len(zip_bytes),
            last_summary=summary,
            last_error="",
        )
        db.record_audit_log(
            actor=trigger,
            tool_name="system_snapshot_push",
            node_id=nid,
            node_name=node["name"],
            target_path=remote_path,
            status="success",
            details=summary,
        )
        return {
            "ok": True,
            "filename": filename,
            "remote_path": remote_path,
            "node_id": nid,
            "node_name": node["name"],
            "size": len(zip_bytes),
            "rotated_deleted": rotated_deleted,
            "manifest": manifest,
        }
    except Exception as exc:
        _update_snapshot_runtime(
            last_run_at=db.utc_now_iso(),
            last_status="failed",
            last_error=str(exc),
            last_summary=f"[{trigger}] 快照备份失败: {exc}",
        )
        raise
    finally:
        _snapshot_push_running = False


async def restore_from_remote_snapshot(
    node_id: str,
    rel_path: str,
    restore_secret_key: bool = True,
) -> dict[str, Any]:
    storage.get_node_or_raise(node_id)
    buf = bytearray()
    async for chunk in storage.read_stream(node_id, rel_path):
        buf.extend(chunk)
        if len(buf) > MAX_SNAPSHOT_BYTES:
            raise ValueError("远程快照文件超过 512 MB 上限")
    return await asyncio.to_thread(
        restore_snapshot_zip, bytes(buf), restore_secret_key=restore_secret_key
    )


def is_snapshot_due(cfg: dict[str, Any], now_utc: datetime, now_local: datetime) -> bool:
    if _snapshot_push_running:
        return False
    if not cfg.get("enabled") or not (cfg.get("target_node_id") or "").strip():
        return False
    stype = cfg.get("schedule_type", "daily")
    sval = (cfg.get("schedule_value") or "").strip()
    last_iso = cfg.get("last_run_at")

    if stype == "interval":
        try:
            minutes = max(1, int(sval or "1440"))
        except ValueError:
            return False
        if not last_iso:
            return True
        last_dt = datetime.fromisoformat(last_iso)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        return (now_utc - last_dt) >= timedelta(minutes=minutes)

    if stype == "daily":
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", sval or "03:30")
        if not m:
            return False
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 23 or mm > 59:
            return False
        scheduled_today = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now_local < scheduled_today:
            return False
        if not last_iso:
            return True
        last_dt = datetime.fromisoformat(last_iso)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        return last_dt.astimezone(now_local.tzinfo) < scheduled_today

    return False


async def run_scheduled_snapshot() -> None:
    if _snapshot_push_running:
        return
    try:
        await push_snapshot_to_node(trigger="scheduler")
    except Exception:
        pass
