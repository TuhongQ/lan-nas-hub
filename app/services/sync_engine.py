"""Backup and sync engine supporting local rsync (Linux/fnOS) and cross-protocol async sync."""

from __future__ import annotations

import asyncio
import fnmatch
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from app import config, db
from app.security import normalize_rel_path, safe_join_root
from app.services import snapshot, storage

_running_jobs: dict[str, dict[str, Any]] = {}


def is_job_running(job_id: str) -> bool:
    return job_id in _running_jobs


def _matches_exclude(rel_path: str, name: str, patterns: list[str]) -> bool:
    if name == config.TRASH_DIR_NAME or rel_path.startswith(f"{config.TRASH_DIR_NAME}/"):
        return True
    for pat in patterns:
        p = pat.strip()
        if not p:
            continue
        if fnmatch.fnmatch(name, p) or fnmatch.fnmatch(rel_path, p):
            return True
    return False


def _resolve_endpoint(ep_type: str, node_id: Optional[str], ep_path: str) -> tuple[dict[str, Any], str]:
    if ep_type == "local":
        root_dir = Path(ep_path).resolve()
        return {"id": "__local__", "name": str(root_dir), "protocol": "local", "share_or_path": str(root_dir)}, ""
    if not node_id:
        raise ValueError("未指定存储节点")
    node = storage.get_node_or_raise(node_id)
    return node, normalize_rel_path(ep_path)


async def _walk_endpoint(
    node: dict[str, Any],
    base_rel: str,
    excludes: list[str],
    cancel_event: asyncio.Event,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Return ({rel_from_base: entry_dict}, {dir_rel_from_base})."""
    mod, arg = storage._backend(node)  # noqa: SLF001
    files: dict[str, dict[str, Any]] = {}
    dirs: set[str] = set()
    queue: list[str] = [base_rel]

    while queue:
        if cancel_event.is_set():
            break
        cur = queue.pop(0)
        try:
            entries = await mod.list_dir(arg, cur)
        except FileNotFoundError:
            if cur == base_rel:
                return files, dirs
            continue
        for item in entries:
            full_rel = item["path"]
            rel_sub = full_rel[len(base_rel) :].lstrip("/") if base_rel else full_rel
            if _matches_exclude(rel_sub, item["name"], excludes):
                continue
            if item["is_dir"]:
                dirs.add(rel_sub)
                queue.append(full_rel)
            else:
                files[rel_sub] = item
    return files, dirs


async def _run_rsync(
    src_dir: Path,
    dst_dir: Path,
    mirror: bool,
    dry_run: bool,
    excludes: list[str],
    state: dict[str, Any],
) -> tuple[str, int, int, int, str]:
    if not dry_run:
        dst_dir.mkdir(parents=True, exist_ok=True)
    args = ["rsync", "-a", "--stats", "--human-readable"]
    if mirror:
        args.append("--delete")
    if dry_run:
        args.append("--dry-run")
    args.extend(["--exclude", config.TRASH_DIR_NAME])
    for pat in excludes:
        p = pat.strip()
        if p:
            args.extend(["--exclude", p])
    args.append(str(src_dir).rstrip("/") + "/")
    args.append(str(dst_dir).rstrip("/") + "/")

    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    state["process"] = proc
    out_bytes, _ = await proc.communicate()
    output = out_bytes.decode("utf-8", errors="replace")

    if state["cancel_event"].is_set():
        return "cancelled", 0, 0, 0, output + "\n[任务已取消]"

    copied = 0
    deleted = 0
    transferred = 0
    m_copied = re.search(r"Number of regular files transferred:\s*([\d,]+)", output)
    if m_copied:
        copied = int(m_copied.group(1).replace(",", ""))
    m_del = re.search(r"Number of deleted files:\s*([\d,]+)", output)
    if m_del:
        deleted = int(m_del.group(1).replace(",", ""))
    m_bytes = re.search(r"Total transferred file size:\s*([\d,]+)", output)
    if m_bytes:
        transferred = int(m_bytes.group(1).replace(",", ""))

    status = "success" if proc.returncode == 0 else "failed"
    return status, copied, deleted, transferred, output


async def _execute_job_async(job: dict[str, Any], run_id: str, dry_run: bool) -> None:
    job_id = job["id"]
    state = _running_jobs[job_id]
    cancel_event: asyncio.Event = state["cancel_event"]
    log_lines: list[str] = [
        f"=== 同步任务: {job['name']} ({'预演 Dry-Run' if dry_run else '正式执行'}) ===",
        f"模式: {'完全镜像 (mirror)' if job['mode'] == 'mirror' else '增量备份 (incremental)'}",
    ]
    files_copied = 0
    files_deleted = 0
    bytes_transferred = 0
    status = "success"
    summary = ""

    try:
        src_node, src_base = _resolve_endpoint(job["source_type"], job.get("source_node_id"), job.get("source_path", ""))
        dst_node, dst_base = _resolve_endpoint(job["target_type"], job.get("target_node_id"), job.get("target_path", ""))
        excludes: list[str] = job.get("exclude_patterns") or []
        mirror = job["mode"] == "mirror"

        # Use rsync on POSIX when both endpoints are local filesystems
        if (
            os.name == "posix"
            and shutil.which("rsync")
            and src_node["protocol"] == "local"
            and dst_node["protocol"] == "local"
        ):
            src_real = safe_join_root(src_node["share_or_path"], src_base)
            dst_real = safe_join_root(dst_node["share_or_path"], dst_base)
            log_lines.append(f"使用 rsync: {src_real} -> {dst_real}")
            status, files_copied, files_deleted, bytes_transferred, rsync_out = await _run_rsync(
                src_real, dst_real, mirror, dry_run, excludes, state
            )
            log_lines.append(rsync_out)
            prefix = "[预演] " if dry_run else ""
            summary = f"{prefix}复制 {files_copied} 个文件，删除 {files_deleted} 个文件"
        else:
            src_mod, src_arg = storage._backend(src_node)  # noqa: SLF001
            dst_mod, dst_arg = storage._backend(dst_node)  # noqa: SLF001
            log_lines.append(f"源: {src_node['name']} /{src_base} -> 目标: {dst_node['name']} /{dst_base}")

            if not dry_run and dst_base:
                await dst_mod.create_dir(dst_arg, dst_base)

            src_files, src_dirs = await _walk_endpoint(src_node, src_base, excludes, cancel_event)
            dst_files, dst_dirs = await _walk_endpoint(dst_node, dst_base, excludes, cancel_event)

            # Create missing directories
            for d_rel in sorted(src_dirs):
                if cancel_event.is_set():
                    break
                if d_rel not in dst_dirs:
                    full_dst_dir = f"{dst_base}/{d_rel}".strip("/")
                    if dry_run:
                        log_lines.append(f"[预演] 创建目录: {d_rel}")
                    else:
                        await dst_mod.create_dir(dst_arg, full_dst_dir)

            # Copy new or modified files
            for f_rel, s_info in sorted(src_files.items()):
                if cancel_event.is_set():
                    status = "cancelled"
                    log_lines.append("[任务已取消]")
                    break
                d_info = dst_files.get(f_rel)
                needs_copy = False
                if d_info is None:
                    needs_copy = True
                elif int(s_info["size"]) != int(d_info["size"]):
                    needs_copy = True
                elif float(s_info["mtime"]) > float(d_info["mtime"]) + 2.0:
                    needs_copy = True

                if needs_copy:
                    src_full = f"{src_base}/{f_rel}".strip("/")
                    dst_full = f"{dst_base}/{f_rel}".strip("/")
                    size = int(s_info["size"])
                    if dry_run:
                        log_lines.append(f"[预演] 复制: {f_rel} ({size} B)")
                    else:
                        await dst_mod.write_stream(
                            dst_arg, dst_full, src_mod.read_stream(src_arg, src_full)
                        )
                        log_lines.append(f"复制: {f_rel} ({size} B)")
                    files_copied += 1
                    bytes_transferred += size

            # Mirror deletions
            if mirror and not cancel_event.is_set():
                extra_files = sorted(set(dst_files.keys()) - set(src_files.keys()))
                for f_rel in extra_files:
                    if cancel_event.is_set():
                        status = "cancelled"
                        break
                    dst_full = f"{dst_base}/{f_rel}".strip("/")
                    if dry_run:
                        log_lines.append(f"[预演] 删除多余文件: {f_rel}")
                    else:
                        await dst_mod.delete_item(dst_arg, dst_full, soft_trash=False)
                        log_lines.append(f"删除多余文件: {f_rel}")
                    files_deleted += 1

                extra_dirs = sorted(set(dst_dirs) - set(src_dirs), key=len, reverse=True)
                for d_rel in extra_dirs:
                    if cancel_event.is_set():
                        break
                    dst_full = f"{dst_base}/{d_rel}".strip("/")
                    if dry_run:
                        log_lines.append(f"[预演] 删除多余目录: {d_rel}")
                    else:
                        try:
                            await dst_mod.delete_item(dst_arg, dst_full, soft_trash=False)
                            log_lines.append(f"删除多余目录: {d_rel}")
                        except FileNotFoundError:
                            pass

            prefix = "[预演] " if dry_run else ""
            if status == "cancelled":
                summary = f"已取消（已处理 {files_copied} 个文件）"
            else:
                summary = f"{prefix}复制 {files_copied} 个文件，删除 {files_deleted} 个文件"

    except asyncio.CancelledError:
        status = "cancelled"
        summary = "任务被取消"
        log_lines.append("任务被取消")
    except Exception as exc:
        status = "failed"
        summary = f"执行失败: {str(exc)[:160]}"
        log_lines.append(f"ERROR: {exc}")
    finally:
        db.finish_sync_run(
            run_id=run_id,
            job_id=job_id,
            status=status,
            files_copied=files_copied,
            files_deleted=files_deleted,
            bytes_transferred=bytes_transferred,
            summary=summary,
            log_text="\n".join(log_lines),
        )
        _running_jobs.pop(job_id, None)


def start_sync_job(job_id: str, dry_run: bool = False) -> dict[str, Any]:
    job = db.get_sync_job(job_id)
    if not job:
        raise KeyError(f"同步任务不存在: {job_id}")
    if job_id in _running_jobs:
        raise RuntimeError("该任务正在运行中")

    run = db.create_sync_run(job_id=job_id, dry_run=dry_run)
    cancel_event = asyncio.Event()
    task = asyncio.create_task(_execute_job_async(job, run["id"], dry_run))
    _running_jobs[job_id] = {
        "run_id": run["id"],
        "cancel_event": cancel_event,
        "task": task,
        "process": None,
    }
    return run


def cancel_sync_job(job_id: str) -> bool:
    state = _running_jobs.get(job_id)
    if not state:
        return False
    state["cancel_event"].set()
    proc = state.get("process")
    if proc is not None and proc.returncode is None:
        try:
            proc.terminate()
        except Exception:
            pass
    return True


def _is_job_due(job: dict[str, Any], now_utc: datetime, now_local: datetime) -> bool:
    if not job.get("enabled") or job["id"] in _running_jobs:
        return False
    stype = job.get("schedule_type", "manual")
    sval = (job.get("schedule_value") or "").strip()
    last_iso = job.get("last_run_at")

    if stype == "interval":
        try:
            minutes = max(1, int(sval or "60"))
        except ValueError:
            return False
        if not last_iso:
            return True
        last_dt = datetime.fromisoformat(last_iso)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        return (now_utc - last_dt) >= timedelta(minutes=minutes)

    if stype == "daily":
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", sval)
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
        last_local = last_dt.astimezone(now_local.tzinfo)
        return last_local < scheduled_today

    return False


async def scheduler_loop() -> None:
    """Background loop checking scheduled sync jobs every 30s."""
    await asyncio.sleep(5)
    while True:
        try:
            now_utc = datetime.now(timezone.utc)
            now_local = datetime.now().astimezone()
            for job in db.list_sync_jobs():
                if _is_job_due(job, now_utc, now_local):
                    try:
                        start_sync_job(job["id"], dry_run=False)
                    except Exception:
                        pass
            snap_cfg = snapshot.get_snapshot_config()
            if snapshot.is_snapshot_due(snap_cfg, now_utc, now_local):
                asyncio.create_task(snapshot.run_scheduled_snapshot())
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(config.SCHEDULER_INTERVAL_SECONDS)
