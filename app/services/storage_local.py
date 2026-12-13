"""Local / fnOS-mounted filesystem storage backend."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import aiofiles

from app import config
from app.security import normalize_rel_path, safe_join_root
from app.services.storage_common import (
    add_to_category,
    format_categories,
    guess_mime,
    init_category_buckets,
    is_trash_rel_path,
)

CHUNK_SIZE = 1024 * 512  # 512 KB


def _make_entry(root: Path, full_path: Path, stat_res: os.stat_result) -> dict[str, Any]:
    rel = os.path.relpath(full_path, root).replace("\\", "/")
    if rel == ".":
        rel = ""
    is_dir = full_path.is_dir()
    ext = "" if is_dir else full_path.suffix.lower()
    return {
        "name": full_path.name,
        "path": rel,
        "is_dir": is_dir,
        "size": 0 if is_dir else int(stat_res.st_size),
        "mtime": float(stat_res.st_mtime),
        "ext": ext,
        "mime": "inode/directory" if is_dir else guess_mime(full_path.name),
    }


def _path_size_sync(target: Path) -> int:
    if target.is_file():
        return target.stat().st_size
    total = 0
    for dirpath, _, filenames in os.walk(target):
        for fn in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                pass
    return total


def _hash_file_sync(path: Path, max_bytes: Optional[int] = None) -> str:
    h = hashlib.sha256()
    remaining = max_bytes
    with open(path, "rb") as f:
        while True:
            to_read = 65536 if remaining is None else min(65536, remaining)
            if to_read <= 0:
                break
            chunk = f.read(to_read)
            if not chunk:
                break
            h.update(chunk)
            if remaining is not None:
                remaining -= len(chunk)
    return h.hexdigest()


async def get_disk_usage(root_path: str) -> dict[str, int]:
    root = Path(root_path)
    if not root.exists():
        raise FileNotFoundError(f"路径不存在: {root_path}")
    usage = await asyncio.to_thread(shutil.disk_usage, str(root))
    return {"total": int(usage.total), "used": int(usage.used), "free": int(usage.free)}


async def list_dir(root_path: str, rel_path: str = "") -> list[dict[str, Any]]:
    root = Path(os.path.realpath(root_path))
    target = safe_join_root(root, rel_path)
    if not target.exists():
        raise FileNotFoundError(f"目录不存在: {rel_path or '/'}")
    if not target.is_dir():
        raise NotADirectoryError(f"不是目录: {rel_path}")

    def _scan() -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        with os.scandir(target) as it:
            for entry in it:
                if entry.name == config.TRASH_DIR_NAME:
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                rel = os.path.relpath(entry.path, root).replace("\\", "/")
                ext = "" if is_dir else Path(entry.name).suffix.lower()
                entries.append(
                    {
                        "name": entry.name,
                        "path": rel,
                        "is_dir": is_dir,
                        "size": 0 if is_dir else int(st.st_size),
                        "mtime": float(st.st_mtime),
                        "ext": ext,
                        "mime": "inode/directory" if is_dir else guess_mime(entry.name),
                    }
                )
        entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
        return entries

    return await asyncio.to_thread(_scan)


async def stat_item(root_path: str, rel_path: str) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    target = safe_join_root(root, rel_path)
    if not target.exists():
        raise FileNotFoundError(f"路径不存在: {rel_path}")
    st = await asyncio.to_thread(target.stat)
    return _make_entry(root, target, st)


async def create_dir(root_path: str, rel_path: str) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("文件夹路径不能为空")
    target = safe_join_root(root, norm)
    await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)
    st = await asyncio.to_thread(target.stat)
    return _make_entry(root, target, st)


async def read_text(root_path: str, rel_path: str, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    target = safe_join_root(root_path, rel_path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"文件不存在: {rel_path}")
    size = (await asyncio.to_thread(target.stat)).st_size
    truncated = size > max_bytes
    async with aiofiles.open(target, "rb") as f:
        raw = await f.read(max_bytes)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")
    return {"content": text, "size": int(size), "truncated": truncated}


async def write_text(root_path: str, rel_path: str, content: str, append: bool = False) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("文件路径不能为空")
    target = safe_join_root(root, norm)
    await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
    mode = "a" if append else "w"
    async with aiofiles.open(target, mode, encoding="utf-8", newline="") as f:
        await f.write(content)
    st = await asyncio.to_thread(target.stat)
    return _make_entry(root, target, st)


async def rename_item(root_path: str, rel_path: str, new_name: str) -> dict[str, Any]:
    if not new_name or "/" in new_name or "\\" in new_name or new_name in (".", ".."):
        raise ValueError("无效的新名称")
    root = Path(os.path.realpath(root_path))
    src = safe_join_root(root, rel_path)
    if not src.exists():
        raise FileNotFoundError(f"路径不存在: {rel_path}")
    dst = safe_join_root(root, str((Path(normalize_rel_path(rel_path)).parent / new_name)).replace("\\", "/"))
    if dst.exists():
        raise FileExistsError(f"目标已存在: {new_name}")
    await asyncio.to_thread(src.rename, dst)
    st = await asyncio.to_thread(dst.stat)
    return _make_entry(root, dst, st)


async def copy_item(root_path: str, src_rel: str, dst_rel: str) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    src = safe_join_root(root, src_rel)
    dst = safe_join_root(root, dst_rel)
    if not src.exists():
        raise FileNotFoundError(f"源路径不存在: {src_rel}")

    def _do_copy() -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)

    await asyncio.to_thread(_do_copy)
    st = await asyncio.to_thread(dst.stat)
    return _make_entry(root, dst, st)


async def move_item(root_path: str, src_rel: str, dst_rel: str) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    src = safe_join_root(root, src_rel)
    dst = safe_join_root(root, dst_rel)
    if not src.exists():
        raise FileNotFoundError(f"源路径不存在: {src_rel}")

    def _do_move() -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))

    await asyncio.to_thread(_do_move)
    st = await asyncio.to_thread(dst.stat)
    return _make_entry(root, dst, st)


async def delete_item(root_path: str, rel_path: str, soft_trash: bool = False) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("禁止删除根目录")
    target = safe_join_root(root, norm)
    if not target.exists():
        raise FileNotFoundError(f"路径不存在: {rel_path}")
    is_dir = target.is_dir()
    size = await asyncio.to_thread(_path_size_sync, target)

    if soft_trash:
        trash_name = f"{uuid.uuid4().hex[:12]}_{target.name}"
        trash_rel = f"{config.TRASH_DIR_NAME}/{trash_name}"
        trash_target = safe_join_root(root, trash_rel)

        def _move_to_trash() -> None:
            trash_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(trash_target))

        await asyncio.to_thread(_move_to_trash)
        return {
            "deleted": True,
            "soft_trash": True,
            "original_path": norm,
            "trash_path": trash_rel,
            "is_dir": is_dir,
            "size": size,
        }

    def _remove() -> None:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()

    await asyncio.to_thread(_remove)
    return {
        "deleted": True,
        "soft_trash": False,
        "original_path": norm,
        "trash_path": "",
        "is_dir": is_dir,
        "size": size,
    }


async def restore_trash_item(root_path: str, trash_rel: str, original_rel: str) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    src = safe_join_root(root, trash_rel)
    dst = safe_join_root(root, original_rel)
    if not src.exists():
        raise FileNotFoundError("回收站中已不存在该文件")
    if dst.exists():
        raise FileExistsError(f"原路径已存在同名项目: {original_rel}")

    def _restore() -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))

    await asyncio.to_thread(_restore)
    st = await asyncio.to_thread(dst.stat)
    return _make_entry(root, dst, st)


async def purge_trash_item(root_path: str, trash_rel: str) -> None:
    root = Path(os.path.realpath(root_path))
    target = safe_join_root(root, trash_rel)
    if not target.exists():
        return

    def _rm() -> None:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()

    await asyncio.to_thread(_rm)


async def write_stream(root_path: str, rel_path: str, stream: AsyncIterator[bytes]) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    norm = normalize_rel_path(rel_path)
    target = safe_join_root(root, norm)
    await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
    async with aiofiles.open(target, "wb") as f:
        async for chunk in stream:
            if chunk:
                await f.write(chunk)
    st = await asyncio.to_thread(target.stat)
    return _make_entry(root, target, st)


async def read_stream(
    root_path: str, rel_path: str, start: int = 0, end: Optional[int] = None
) -> AsyncIterator[bytes]:
    target = safe_join_root(root_path, rel_path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"文件不存在: {rel_path}")
    async with aiofiles.open(target, "rb") as f:
        if start > 0:
            await f.seek(start)
        remaining = (end - start + 1) if end is not None else None
        while True:
            to_read = CHUNK_SIZE if remaining is None else min(CHUNK_SIZE, remaining)
            if to_read <= 0:
                break
            chunk = await f.read(to_read)
            if not chunk:
                break
            yield chunk
            if remaining is not None:
                remaining -= len(chunk)


async def search_files(
    root_path: str,
    query: str,
    ext: str = "",
    min_size_bytes: int = 0,
    max_results: int = 200,
    timeout_sec: float = 12.0,
) -> list[dict[str, Any]]:
    root = Path(os.path.realpath(root_path))
    if not root.exists():
        return []
    q = query.strip().lower()
    ext_norm = ext.strip().lower()
    if ext_norm and not ext_norm.startswith("."):
        ext_norm = f".{ext_norm}"

    def _bfs() -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        queue: deque[Path] = deque([root])
        deadline = time.monotonic() + timeout_sec
        while queue and len(results) < max_results and time.monotonic() < deadline:
            cur = queue.popleft()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if entry.name == config.TRASH_DIR_NAME:
                            continue
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if is_dir:
                            queue.append(Path(entry.path))
                        rel = os.path.relpath(entry.path, root).replace("\\", "/")
                        if is_trash_rel_path(rel):
                            continue
                        item_ext = "" if is_dir else Path(entry.name).suffix.lower()
                        size = 0 if is_dir else int(st.st_size)
                        if q and q not in entry.name.lower() and q not in rel.lower():
                            continue
                        if ext_norm and (is_dir or item_ext != ext_norm):
                            continue
                        if min_size_bytes > 0 and (is_dir or size < min_size_bytes):
                            continue
                        results.append(
                            {
                                "name": entry.name,
                                "path": rel,
                                "is_dir": is_dir,
                                "size": size,
                                "mtime": float(st.st_mtime),
                                "ext": item_ext,
                                "mime": "inode/directory" if is_dir else guess_mime(entry.name),
                            }
                        )
                        if len(results) >= max_results:
                            break
            except OSError:
                continue
        return results

    return await asyncio.to_thread(_bfs)


async def analyze_space(
    root_path: str,
    rel_path: str = "",
    top_n: int = 50,
    max_depth: int = 10,
    timeout_sec: float = 20.0,
) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    start_dir = safe_join_root(root, rel_path)
    if not start_dir.exists() or not start_dir.is_dir():
        raise NotADirectoryError(f"目录不存在: {rel_path or '/'}")

    def _scan() -> dict[str, Any]:
        buckets = init_category_buckets()
        largest: list[dict[str, Any]] = []
        total_files = 0
        total_dirs = 0
        total_bytes = 0
        truncated = False
        queue: deque[tuple[Path, int]] = deque([(start_dir, 0)])
        deadline = time.monotonic() + timeout_sec

        while queue:
            if time.monotonic() >= deadline:
                truncated = True
                break
            cur, depth = queue.popleft()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if entry.name == config.TRASH_DIR_NAME:
                            continue
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if is_dir:
                            total_dirs += 1
                            if depth < max_depth:
                                queue.append((Path(entry.path), depth + 1))
                        else:
                            total_files += 1
                            size = int(st.st_size)
                            total_bytes += size
                            add_to_category(buckets, entry.name, size)
                            rel = os.path.relpath(entry.path, root).replace("\\", "/")
                            largest.append(
                                {
                                    "name": entry.name,
                                    "path": rel,
                                    "size": size,
                                    "mtime": float(st.st_mtime),
                                    "ext": Path(entry.name).suffix.lower(),
                                }
                            )
            except OSError:
                continue

        largest.sort(key=lambda x: x["size"], reverse=True)
        return {
            "path": normalize_rel_path(rel_path),
            "total_files": total_files,
            "total_dirs": total_dirs,
            "total_bytes": total_bytes,
            "truncated": truncated,
            "categories": format_categories(buckets),
            "largest_files": largest[:top_n],
        }

    return await asyncio.to_thread(_scan)


async def find_duplicates(
    root_path: str,
    rel_path: str = "",
    min_size_bytes: int = 1024,
    max_groups: int = 50,
    timeout_sec: float = 25.0,
) -> dict[str, Any]:
    root = Path(os.path.realpath(root_path))
    start_dir = safe_join_root(root, rel_path)
    if not start_dir.exists() or not start_dir.is_dir():
        raise NotADirectoryError(f"目录不存在: {rel_path or '/'}")

    def _find() -> dict[str, Any]:
        deadline = time.monotonic() + timeout_sec
        truncated = False
        by_size: dict[int, list[Path]] = {}
        queue: deque[Path] = deque([start_dir])

        while queue:
            if time.monotonic() >= deadline:
                truncated = True
                break
            cur = queue.popleft()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if entry.name == config.TRASH_DIR_NAME:
                            continue
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if is_dir:
                            queue.append(Path(entry.path))
                        else:
                            size = int(st.st_size)
                            if size >= max(1, min_size_bytes):
                                by_size.setdefault(size, []).append(Path(entry.path))
            except OSError:
                continue

        groups: list[dict[str, Any]] = []
        reclaimable_bytes = 0
        # Check largest candidate groups first
        for size in sorted((s for s, paths in by_size.items() if len(paths) > 1), reverse=True):
            if time.monotonic() >= deadline or len(groups) >= max_groups:
                if len(groups) >= max_groups:
                    break
                truncated = True
                break
            partial_map: dict[str, list[Path]] = {}
            for p in by_size[size]:
                try:
                    ph = _hash_file_sync(p, max_bytes=65536)
                    partial_map.setdefault(ph, []).append(p)
                except OSError:
                    continue
            for p_paths in partial_map.values():
                if len(p_paths) < 2:
                    continue
                full_map: dict[str, list[Path]] = {}
                for p in p_paths:
                    try:
                        fh = _hash_file_sync(p, max_bytes=None)
                        full_map.setdefault(fh, []).append(p)
                    except OSError:
                        continue
                for fh, dup_paths in full_map.items():
                    if len(dup_paths) < 2:
                        continue
                    rel_files = sorted(os.path.relpath(p, root).replace("\\", "/") for p in dup_paths)
                    wasted = size * (len(rel_files) - 1)
                    reclaimable_bytes += wasted
                    groups.append(
                        {
                            "sha256": fh,
                            "size": size,
                            "count": len(rel_files),
                            "reclaimable_bytes": wasted,
                            "files": rel_files,
                        }
                    )
                    if len(groups) >= max_groups:
                        break

        groups.sort(key=lambda g: g["reclaimable_bytes"], reverse=True)
        return {
            "path": normalize_rel_path(rel_path),
            "group_count": len(groups),
            "reclaimable_bytes": reclaimable_bytes,
            "truncated": truncated,
            "groups": groups[:max_groups],
        }

    return await asyncio.to_thread(_find)
