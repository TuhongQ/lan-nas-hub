"""Pure-Python SMB2/3 storage backend using smbprotocol + Samba share discovery.

Supports both:
- Fixed-share mode (``share_or_path`` set to e.g. ``Media``)
- Server-root mode (``share_or_path`` left empty — auto-enumerates all SMB shares as top-level folders, e.g. Xiaomi NAS)
"""

from __future__ import annotations

import asyncio
import hashlib
import ntpath
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import smbclient
import smbclient.shutil
from smbclient import _pool
from smbprotocol.connection import Connection, Dialects
from smbprotocol.session import Session

from app import config
from app.security import normalize_rel_path
from app.services.storage_common import (
    add_to_category,
    format_categories,
    guess_mime,
    init_category_buckets,
    is_trash_rel_path,
)

CHUNK_SIZE = 1024 * 512

# Improve compatibility with consumer NAS routers (e.g. Xiaomi NAS, Samba)
try:
    smbclient.ClientConfig(require_secure_negotiate=False)
except Exception:
    pass


def _has_root_share(node: dict[str, Any]) -> bool:
    return bool((node.get("share_or_path") or "").strip().strip("/\\"))


def _smb_host(node: dict[str, Any]) -> str:
    host = (node.get("host") or "").strip()
    if not host:
        raise ValueError("SMB 节点缺少主机地址")
    return host


def _smb_root_unc(node: dict[str, Any]) -> str:
    host = _smb_host(node)
    share_raw = (node.get("share_or_path") or "").strip().replace("/", "\\").strip("\\")
    if not share_raw:
        raise ValueError("当前节点处于服务器根目录模式，未固定单一共享名")
    return f"\\\\{host}\\{share_raw}"


def _smb_join(node: dict[str, Any], rel_path: str = "") -> str:
    host = _smb_host(node)
    norm = normalize_rel_path(rel_path)
    if _has_root_share(node):
        root = _smb_root_unc(node)
        if not norm:
            return root
        return f"{root}\\{norm.replace('/', '\\')}"
    if not norm:
        raise ValueError("根目录下请先选择一个共享文件夹")
    return f"\\\\{host}\\{norm.replace('/', '\\')}"


_SESSION_LOCK = threading.RLock()


def _effective_creds(node: dict[str, Any]) -> tuple[str, str, bool]:
    raw_user = (node.get("username") or "").strip()
    if raw_user:
        return raw_user, (node.get("password") or ""), False
    return "guest", "", True


def _smb_kwargs(node: dict[str, Any]) -> dict[str, Any]:
    username, password, _ = _effective_creds(node)
    kw: dict[str, Any] = {
        "username": username,
        "password": password,
    }
    port = int(node.get("port") or 445)
    if port != 445:
        kw["port"] = port
    return kw


def reset_host_session(host: str, port: int = 445) -> None:
    """Clear any cached smbclient session for host/port."""
    h = (host or "").strip()
    if not h:
        return
    p = int(port or 445)
    with _SESSION_LOCK:
        try:
            smbclient.delete_session(h, port=p)
        except Exception:
            pass
        conn_key = f"{h.lower()}:{p}"
        conn = _pool._SMB_CONNECTIONS.pop(conn_key, None)  # noqa: SLF001
        if conn is not None:
            try:
                conn.disconnect(close=True)
            except Exception:
                pass


def _ensure_session(node: dict[str, Any]) -> None:
    host = _smb_host(node)
    port = int(node.get("port") or 445)
    username, password, is_guest = _effective_creds(node)
    conn_key = f"{host.lower()}:{port}"

    with _SESSION_LOCK:
        existing = _pool._SMB_CONNECTIONS.get(conn_key)  # noqa: SLF001
        if existing is not None and getattr(existing.transport, "connected", False):
            if any(s.username == username for s in existing.session_table.values()):
                return

        if is_guest:
            strategies: list[tuple[Optional[int], bool, str]] = [
                (None, False, "ntlm"),
                (Dialects.SMB_2_0_2, False, "ntlm"),
                (Dialects.SMB_2_1_0, False, "ntlm"),
            ]
        else:
            strategies = [
                (None, True, "negotiate"),
                (None, False, "ntlm"),
                (Dialects.SMB_2_0_2, False, "ntlm"),
                (Dialects.SMB_2_1_0, False, "ntlm"),
            ]

        last_exc: Optional[Exception] = None
        for dialect, require_signing, auth_proto in strategies:
            conn: Optional[Connection] = None
            try:
                conn = Connection(smbclient.ClientConfig().client_guid, host, port, require_signing=require_signing)
                if dialect is None:
                    conn.connect(timeout=6)
                else:
                    conn.connect(dialect=dialect, timeout=6)
                sess = Session(
                    conn,
                    username=username,
                    password=password,
                    require_encryption=False,
                    auth_protocol=auth_proto,
                )
                sess.connect()
                old = _pool._SMB_CONNECTIONS.get(conn_key)  # noqa: SLF001
                if old is not None and old is not conn:
                    try:
                        old.disconnect(close=True)
                    except Exception:
                        pass
                _pool._SMB_CONNECTIONS[conn_key] = conn  # noqa: SLF001
                return
            except Exception as exc:
                last_exc = exc
                if conn is not None:
                    try:
                        conn.disconnect(close=True)
                    except Exception:
                        pass

        if last_exc is not None:
            raise last_exc


def parse_smbclient_shares(output: str) -> list[dict[str, str]]:
    """Parse ``smbclient -L`` output into visible Disk shares."""
    shares: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_line in output.splitlines():
        line = raw_line.rstrip()
        if not line or line.lstrip().startswith(("Sharename", "---", "Reconnecting", "SMB1")):
            continue
        m = re.match(r"^\s*(.+?)\s+Disk(?:\s+(.*))?$", line)
        if not m:
            continue
        name = m.group(1).strip()
        comment = (m.group(2) or "").strip()
        if not name or name.endswith("$") or name in seen:
            continue
        seen.add(name)
        shares.append({"name": name, "type": "Disk", "comment": comment})
    return shares


def parse_net_view_shares(output: str) -> list[dict[str, str]]:
    """Parse Windows ``net view \\\\host`` output into Disk shares."""
    shares: list[dict[str, str]] = []
    seen: set[str] = set()
    for line in output.splitlines():
        m = re.match(r"^(.+?)\s+(Disk|磁盘)\s*(.*)$", line.strip())
        if not m:
            continue
        name = m.group(1).strip()
        comment = (m.group(3) or "").strip()
        if not name or name.endswith("$") or name in seen:
            continue
        seen.add(name)
        shares.append({"name": name, "type": "Disk", "comment": comment})
    return shares


def _dcerpc_net_share_enum(node: dict[str, Any]) -> list[dict[str, str]]:
    """Fallback pure-Python DCE/RPC NetShareEnumAll over \\\\host\\IPC$\\srvsvc."""
    host = _smb_host(node)
    kw = _smb_kwargs(node)
    _ensure_session(node)
    pipe_path = f"\\\\{host}\\IPC$\\srvsvc"

    # MSRPC Bind PDU to srvsvc (4b324fc8-1670-01d3-1278-5a47bf6ee188 v3.0)
    srvsvc_uuid = bytes.fromhex("c84f324b7016d30112785a47bf6ee188")
    ndr_uuid = bytes.fromhex("045d888aeb1cc9119fe808002b104860")
    bind_pdu = (
        struct.pack("<BBBBIHHH", 5, 0, 11, 0x03, 0x10, 72, 0, 1)
        + struct.pack("<HHII", 4280, 4280, 0, 1)  # max_xmit, max_recv, assoc, num_ctx
        + struct.pack("<HBB", 0, 1, 0)  # ctx_id=0, num_trans=1
        + srvsvc_uuid
        + struct.pack("<HH", 3, 0)  # v3.0
        + ndr_uuid
        + struct.pack("<I", 2)  # v2.0
    )

    def _ndr_str(s: str) -> bytes:
        enc = (s + "\x00").encode("utf-16-le")
        chars = len(s) + 1
        hdr = struct.pack("<III", chars, 0, chars)
        pad = b"\x00" * ((4 - (len(enc) % 4)) % 4)
        return hdr + enc + pad

    # NetrShareEnum (opnum 15), InfoStruct Level 1
    stub = (
        struct.pack("<I", 0x00020000)
        + _ndr_str(f"\\\\{host}")
        + struct.pack("<IIIIIIIII", 1, 1, 0x00020004, 0, 0, 0xFFFFFFFF, 0x00020008, 0, 0)
    )
    req_pdu = (
        struct.pack("<BBBBIHHH", 5, 0, 0, 0x03, 0x10, 24 + len(stub), 0, 2)
        + struct.pack("<IH H", len(stub), 0, 15)
        + stub
    )

    with smbclient.open_file(pipe_path, mode="r+b", buffering=0, **kw) as pipe:
        pipe.write(bind_pdu)
        bind_resp = pipe.read(4096)
        if len(bind_resp) < 16 or bind_resp[2] != 12:
            raise RuntimeError("MSRPC Bind 失败")
        pipe.write(req_pdu)
        resp = pipe.read(65536)

    if len(resp) < 32:
        return []
    # Extract UTF-16-LE share names from NDR deferred strings (level 1: count + entries [ptr_name, type, ptr_remark])
    body = resp[24:]
    if len(body) < 20:
        return []
    # Find count near start of SHARE_INFO_1_CONTAINER
    count = struct.unpack_from("<I", body, 12)[0] if len(body) >= 16 else 0
    if count == 0 or count > 512:
        return []
    offset = 16 + count * 12  # skip container header + array of (name_ptr, type, remark_ptr)
    if offset > len(body):
        return []

    types: list[int] = []
    for idx in range(count):
        if 16 + idx * 12 + 8 <= len(body):
            _, stype, _ = struct.unpack_from("<III", body, 16 + idx * 12)
            types.append(stype)

    shares: list[dict[str, str]] = []
    pos = offset
    for idx in range(count):
        if pos + 12 > len(body):
            break
        max_len, _, actual_len = struct.unpack_from("<III", body, pos)
        pos += 12
        byte_len = actual_len * 2
        if pos + byte_len > len(body):
            break
        name_raw = body[pos : pos + byte_len].decode("utf-16-le", errors="ignore").rstrip("\x00")
        pos += byte_len + ((4 - (byte_len % 4)) % 4)
        # Try reading remark string if remark_ptr != 0
        remark = ""
        if 16 + idx * 12 + 12 <= len(body):
            remark_ptr = struct.unpack_from("<I", body, 16 + idx * 12 + 8)[0]
            if remark_ptr != 0 and pos + 12 <= len(body):
                _, _, r_actual = struct.unpack_from("<III", body, pos)
                pos += 12
                r_bytes = r_actual * 2
                if pos + r_bytes <= len(body):
                    remark = body[pos : pos + r_bytes].decode("utf-16-le", errors="ignore").rstrip("\x00")
                    pos += r_bytes + ((4 - (r_bytes % 4)) % 4)

        stype = types[idx] if idx < len(types) else 0
        if (stype & 0x0FFFFFFF) == 0 and name_raw and not name_raw.endswith("$"):
            shares.append({"name": name_raw, "type": "Disk", "comment": remark})
    return shares


def _list_shares_sync(node: dict[str, Any]) -> list[dict[str, str]]:
    host = _smb_host(node)
    port = int(node.get("port") or 445)
    username = (node.get("username") or "").strip()
    password = node.get("password") or ""

    # 1. Samba `smbclient -L` CLI (best compatibility with Xiaomi NAS, routers, SMB1/2/3)
    if shutil.which("smbclient"):
        env = os.environ.copy()
        base_args = ["smbclient", "-L", f"//{host}", "-p", str(port)]
        attempts: list[tuple[list[str], Optional[str]]] = []
        if username:
            attempts.append(([*base_args, "-U", username], password))
        else:
            attempts.append(([*base_args, "-N"], None))
            attempts.append(([*base_args, "-U", "guest%"], None))

        last_err = ""
        for args, pwd in attempts:
            run_env = env.copy()
            if pwd is not None:
                run_env["PASSWD"] = pwd
            proc = subprocess.run(
                args,
                env=run_env,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
            parsed = parse_smbclient_shares(combined)
            if parsed:
                return parsed
            last_err = (proc.stderr or proc.stdout or "").strip()

        # If auth succeeded cleanly but literally 0 non-hidden disk shares exist
        if "Sharename" in last_err:
            return []

    # 2. Pure-Python DCE/RPC fallback
    try:
        shares = _dcerpc_net_share_enum(node)
        if shares:
            return shares
    except Exception:
        pass

    # 3. Windows `net view` fallback
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["net", "view", f"\\\\{host}"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            parsed = parse_net_view_shares(proc.stdout or "")
            if parsed:
                return parsed
        except Exception:
            pass

    raise RuntimeError(f"无法枚举 {host} 的 SMB 共享列表，请检查 IP、用户名/密码或 SMB 服务是否开启")


async def list_shares(node: dict[str, Any]) -> list[dict[str, str]]:
    return await asyncio.to_thread(_list_shares_sync, node)


def _hash_smb_file_sync(unc_path: str, kw: dict[str, Any], max_bytes: Optional[int] = None) -> str:
    h = hashlib.sha256()
    remaining = max_bytes
    with smbclient.open_file(unc_path, mode="rb", **kw) as f:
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


def aggregate_smb_volumes(vol_stats: list[tuple[int, int, int]]) -> dict[str, int]:
    """Deduplicate and sum SMB volume stats across shares on the same host.

    Each item in ``vol_stats`` is ``(total_size, actual_available_size, caller_available_size)``.
    Background writes on a NAS during a multi-share scan can shift ``actual_available_size``
    by KB/MB between shares backed by the same physical pool, so shares with matching
    ``total_size`` and free space within max(512 MiB, 1% of volume size) are treated as
    the same underlying volume.
    """
    seen_vols: list[tuple[int, int]] = []
    total_sum = 0
    used_sum = 0
    free_sum = 0

    for total_size, actual_avail, caller_avail in vol_stats:
        t = int(total_size)
        avail = int(actual_avail)
        caller_free = int(caller_avail)
        if t <= 0:
            continue
        tolerance = max(512 * 1024 * 1024, int(t * 0.01))
        if any(st_t == t and abs(avail - st_avail) <= tolerance for st_t, st_avail in seen_vols):
            continue
        seen_vols.append((t, avail))
        total_sum += t
        used_sum += max(0, t - avail)
        free_sum += caller_free

    return {"total": total_sum, "used": used_sum, "free": free_sum}


async def get_disk_usage(node: dict[str, Any]) -> dict[str, int]:
    kw = _smb_kwargs(node)
    host = _smb_host(node)
    port = int(node.get("port") or 445)

    def _stat_volume() -> dict[str, int]:
        _ensure_session(node)
        if _has_root_share(node):
            root = _smb_root_unc(node)
            last_exc: Optional[Exception] = None
            for attempt in range(2):
                try:
                    st = smbclient.stat_volume(root, **kw)
                    total = int(st.total_size)
                    free = int(st.caller_available_size)
                    used = max(0, total - int(st.actual_available_size))
                    return {"total": total, "used": used, "free": free}
                except Exception as exc:
                    last_exc = exc
                    if attempt == 0:
                        reset_host_session(host, port)
                        _ensure_session(node)
            assert last_exc is not None
            raise last_exc

        # Server-root mode: aggregate deduplicated volumes across visible shares
        shares = _list_shares_sync(node)
        vol_stats: list[tuple[int, int, int]] = []
        for sh in shares:
            unc = f"\\\\{host}\\{sh['name']}"
            for attempt in range(2):
                try:
                    st = smbclient.stat_volume(unc, **kw)
                    vol_stats.append(
                        (int(st.total_size), int(st.actual_available_size), int(st.caller_available_size))
                    )
                    break
                except Exception:
                    if attempt == 0:
                        try:
                            reset_host_session(host, port)
                            _ensure_session(node)
                        except Exception:
                            break
        return aggregate_smb_volumes(vol_stats)

    return await asyncio.to_thread(_stat_volume)


def _entry_size_and_mtime(entry: Any, is_dir: bool) -> tuple[int, float]:
    info = getattr(entry, "smb_info", None)
    if info is not None:
        size = 0 if is_dir else int(getattr(info, "end_of_file", 0) or 0)
        lwt = getattr(info, "last_write_time", None)
        mtime = float(lwt.timestamp()) if lwt is not None else 0.0
        return size, mtime
    st = entry.stat()
    return (0 if is_dir else int(st.st_size)), float(st.st_mtime)


async def list_dir(node: dict[str, Any], rel_path: str = "") -> list[dict[str, Any]]:
    norm_parent = normalize_rel_path(rel_path)

    if not _has_root_share(node) and not norm_parent:
        shares = await list_shares(node)
        entries = [
            {
                "name": s["name"],
                "path": s["name"],
                "is_dir": True,
                "size": 0,
                "mtime": 0.0,
                "ext": "",
                "mime": "inode/directory",
            }
            for s in shares
        ]
        entries.sort(key=lambda x: x["name"].lower())
        return entries

    target = _smb_join(node, norm_parent)
    kw = _smb_kwargs(node)

    def _scan() -> list[dict[str, Any]]:
        _ensure_session(node)
        entries: list[dict[str, Any]] = []
        try:
            scandir_iter = smbclient.scandir(target, **kw)
        except Exception as exc:
            if _has_root_share(node) and not norm_parent:
                try:
                    avail = [s["name"] for s in _list_shares_sync(node)]
                    if avail:
                        raise RuntimeError(
                            f"无法访问共享「{node.get('share_or_path')}」，该设备可用共享：{', '.join(avail)}（也可将共享名留空自动浏览全部）"
                        ) from exc
                except RuntimeError:
                    raise
                except Exception:
                    pass
            raise
        for entry in scandir_iter:
            if entry.name in (".", "..", config.TRASH_DIR_NAME):
                continue
            try:
                is_dir = entry.is_dir()
                size, mtime = _entry_size_and_mtime(entry, is_dir)
            except OSError:
                continue
            child_rel = f"{norm_parent}/{entry.name}" if norm_parent else entry.name
            ext = "" if is_dir else Path(entry.name).suffix.lower()
            entries.append(
                {
                    "name": entry.name,
                    "path": child_rel,
                    "is_dir": is_dir,
                    "size": size,
                    "mtime": mtime,
                    "ext": ext,
                    "mime": "inode/directory" if is_dir else guess_mime(entry.name),
                }
            )
        entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
        return entries

    return await asyncio.to_thread(_scan)


async def stat_item(node: dict[str, Any], rel_path: str) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not _has_root_share(node) and not norm:
        return {
            "name": node.get("name", "SMB"),
            "path": "",
            "is_dir": True,
            "size": 0,
            "mtime": 0.0,
            "ext": "",
            "mime": "inode/directory",
        }

    target = _smb_join(node, norm)
    kw = _smb_kwargs(node)

    def _stat() -> dict[str, Any]:
        _ensure_session(node)
        if not _has_root_share(node) and "/" not in norm:
            # Top-level share directory
            if smbclient.path.isdir(target, **kw):
                return {
                    "name": norm,
                    "path": norm,
                    "is_dir": True,
                    "size": 0,
                    "mtime": 0.0,
                    "ext": "",
                    "mime": "inode/directory",
                }
        st = smbclient.stat(target, **kw)
        is_dir = smbclient.path.isdir(target, **kw)
        name = ntpath.basename(target) if norm else node.get("name", "SMB")
        ext = "" if is_dir else Path(name).suffix.lower()
        return {
            "name": name,
            "path": norm,
            "is_dir": is_dir,
            "size": 0 if is_dir else int(st.st_size),
            "mtime": float(st.st_mtime),
            "ext": ext,
            "mime": "inode/directory" if is_dir else guess_mime(name),
        }

    return await asyncio.to_thread(_stat)


async def create_dir(node: dict[str, Any], rel_path: str) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("文件夹路径不能为空")
    if not _has_root_share(node) and "/" not in norm:
        raise ValueError("请先进入一个共享文件夹后再创建子目录")
    target = _smb_join(node, norm)
    kw = _smb_kwargs(node)

    def _mk() -> None:
        _ensure_session(node)
        smbclient.makedirs(target, exist_ok=True, **kw)

    await asyncio.to_thread(_mk)
    return await stat_item(node, norm)


async def read_text(node: dict[str, Any], rel_path: str, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    target = _smb_join(node, norm)
    kw = _smb_kwargs(node)

    def _read() -> tuple[bytes, int]:
        _ensure_session(node)
        st = smbclient.stat(target, **kw)
        with smbclient.open_file(target, mode="rb", **kw) as f:
            raw = f.read(max_bytes)
        return raw, int(st.st_size)

    raw, size = await asyncio.to_thread(_read)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")
    return {"content": text, "size": size, "truncated": size > max_bytes}


async def write_text(node: dict[str, Any], rel_path: str, content: str, append: bool = False) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("文件路径不能为空")
    if not _has_root_share(node) and "/" not in norm:
        raise ValueError("请指定共享文件夹内的文件路径")
    target = _smb_join(node, norm)
    parent = ntpath.dirname(target)
    kw = _smb_kwargs(node)
    data = content.encode("utf-8")

    def _write() -> None:
        _ensure_session(node)
        if parent:
            smbclient.makedirs(parent, exist_ok=True, **kw)
        mode = "ab" if append else "wb"
        with smbclient.open_file(target, mode=mode, **kw) as f:
            f.write(data)

    await asyncio.to_thread(_write)
    return await stat_item(node, norm)


async def rename_item(node: dict[str, Any], rel_path: str, new_name: str) -> dict[str, Any]:
    if not new_name or "/" in new_name or "\\" in new_name or new_name in (".", ".."):
        raise ValueError("无效的新名称")
    norm = normalize_rel_path(rel_path)
    if not _has_root_share(node) and "/" not in norm:
        raise ValueError("不能重命名顶层 SMB 共享目录")
    parent = "/".join(norm.split("/")[:-1])
    new_rel = f"{parent}/{new_name}" if parent else new_name
    src = _smb_join(node, norm)
    dst = _smb_join(node, new_rel)
    kw = _smb_kwargs(node)

    def _ren() -> None:
        _ensure_session(node)
        smbclient.rename(src, dst, **kw)

    await asyncio.to_thread(_ren)
    return await stat_item(node, new_rel)


async def copy_item(node: dict[str, Any], src_rel: str, dst_rel: str) -> dict[str, Any]:
    src_norm = normalize_rel_path(src_rel)
    dst_norm = normalize_rel_path(dst_rel)
    src = _smb_join(node, src_norm)
    dst = _smb_join(node, dst_norm)
    kw = _smb_kwargs(node)

    def _cp() -> None:
        _ensure_session(node)
        parent = ntpath.dirname(dst)
        if parent:
            smbclient.makedirs(parent, exist_ok=True, **kw)
        if smbclient.path.isdir(src, **kw):
            smbclient.shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            smbclient.shutil.copy2(src, dst)

    await asyncio.to_thread(_cp)
    return await stat_item(node, dst_norm)


async def move_item(node: dict[str, Any], src_rel: str, dst_rel: str) -> dict[str, Any]:
    src_norm = normalize_rel_path(src_rel)
    dst_norm = normalize_rel_path(dst_rel)
    if not _has_root_share(node) and ("/" not in src_norm or "/" not in dst_norm):
        raise ValueError("源路径和目标路径必须在具体的共享文件夹内")
    src = _smb_join(node, src_norm)
    dst = _smb_join(node, dst_norm)
    kw = _smb_kwargs(node)

    def _mv() -> None:
        _ensure_session(node)
        parent = ntpath.dirname(dst)
        if parent:
            smbclient.makedirs(parent, exist_ok=True, **kw)
        smbclient.replace(src, dst, **kw)

    await asyncio.to_thread(_mv)
    return await stat_item(node, dst_norm)


def _smb_rmtree_sync(unc_dir: str, kw: dict[str, Any]) -> tuple[int, int]:
    total_size = 0
    for entry in smbclient.scandir(unc_dir, **kw):
        if entry.name in (".", ".."):
            continue
        child = f"{unc_dir}\\{entry.name}"
        if entry.is_dir():
            sub_size, _ = _smb_rmtree_sync(child, kw)
            total_size += sub_size
            smbclient.rmdir(child, **kw)
        else:
            try:
                sz, _ = _entry_size_and_mtime(entry, False)
                total_size += sz
            except OSError:
                pass
            smbclient.remove(child, **kw)
    return total_size, 1


async def delete_item(node: dict[str, Any], rel_path: str, soft_trash: bool = False) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("禁止删除根目录")
    if not _has_root_share(node) and "/" not in norm:
        raise ValueError("不能删除顶层 SMB 共享目录")
    target = _smb_join(node, norm)
    kw = _smb_kwargs(node)

    def _del() -> dict[str, Any]:
        _ensure_session(node)
        is_dir = smbclient.path.isdir(target, **kw)
        size = 0 if is_dir else int(smbclient.stat(target, **kw).st_size)
        if soft_trash:
            trash_name = f"{uuid.uuid4().hex[:12]}_{ntpath.basename(target)}"
            if _has_root_share(node):
                trash_rel = f"{config.TRASH_DIR_NAME}/{trash_name}"
            else:
                share_top = norm.split("/")[0]
                trash_rel = f"{share_top}/{config.TRASH_DIR_NAME}/{trash_name}"
            trash_target = _smb_join(node, trash_rel)
            smbclient.makedirs(ntpath.dirname(trash_target), exist_ok=True, **kw)
            smbclient.rename(target, trash_target, **kw)
            return {
                "deleted": True,
                "soft_trash": True,
                "original_path": norm,
                "trash_path": trash_rel,
                "is_dir": is_dir,
                "size": size,
            }
        if is_dir:
            dir_size, _ = _smb_rmtree_sync(target, kw)
            smbclient.rmdir(target, **kw)
            size = dir_size
        else:
            smbclient.remove(target, **kw)
        return {
            "deleted": True,
            "soft_trash": False,
            "original_path": norm,
            "trash_path": "",
            "is_dir": is_dir,
            "size": size,
        }

    return await asyncio.to_thread(_del)


async def restore_trash_item(node: dict[str, Any], trash_rel: str, original_rel: str) -> dict[str, Any]:
    src = _smb_join(node, trash_rel)
    dst = _smb_join(node, original_rel)
    kw = _smb_kwargs(node)

    def _res() -> None:
        _ensure_session(node)
        parent = ntpath.dirname(dst)
        if parent:
            smbclient.makedirs(parent, exist_ok=True, **kw)
        smbclient.rename(src, dst, **kw)

    await asyncio.to_thread(_res)
    return await stat_item(node, original_rel)


async def purge_trash_item(node: dict[str, Any], trash_rel: str) -> None:
    await delete_item(node, trash_rel, soft_trash=False)


async def write_stream(node: dict[str, Any], rel_path: str, stream: AsyncIterator[bytes]) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not _has_root_share(node) and "/" not in norm:
        raise ValueError("请先进入一个共享文件夹后再上传文件")
    target = _smb_join(node, norm)
    parent = ntpath.dirname(target)
    kw = _smb_kwargs(node)

    def _open():
        _ensure_session(node)
        if parent:
            smbclient.makedirs(parent, exist_ok=True, **kw)
        return smbclient.open_file(target, mode="wb", **kw)

    fh = await asyncio.to_thread(_open)
    try:
        async for chunk in stream:
            if chunk:
                await asyncio.to_thread(fh.write, chunk)
    finally:
        await asyncio.to_thread(fh.close)
    return await stat_item(node, norm)


async def read_stream(
    node: dict[str, Any], rel_path: str, start: int = 0, end: Optional[int] = None
) -> AsyncIterator[bytes]:
    norm = normalize_rel_path(rel_path)
    target = _smb_join(node, norm)
    kw = _smb_kwargs(node)

    def _open():
        _ensure_session(node)
        f = smbclient.open_file(target, mode="rb", **kw)
        if start > 0:
            f.seek(start)
        return f

    fh = await asyncio.to_thread(_open)
    try:
        remaining = (end - start + 1) if end is not None else None
        while True:
            to_read = CHUNK_SIZE if remaining is None else min(CHUNK_SIZE, remaining)
            if to_read <= 0:
                break
            chunk = await asyncio.to_thread(fh.read, to_read)
            if not chunk:
                break
            yield chunk
            if remaining is not None:
                remaining -= len(chunk)
    finally:
        await asyncio.to_thread(fh.close)


def _initial_bfs_roots(node: dict[str, Any], rel_path: str = "") -> list[tuple[str, str]]:
    norm = normalize_rel_path(rel_path)
    if _has_root_share(node):
        return [(_smb_join(node, norm), norm)]
    if norm:
        return [(_smb_join(node, norm), norm)]
    host = _smb_host(node)
    return [(f"\\\\{host}\\{s['name']}", s["name"]) for s in _list_shares_sync(node)]


async def search_files(
    node: dict[str, Any],
    query: str,
    ext: str = "",
    min_size_bytes: int = 0,
    max_results: int = 200,
    timeout_sec: float = 12.0,
) -> list[dict[str, Any]]:
    kw = _smb_kwargs(node)
    q = query.strip().lower()
    ext_norm = ext.strip().lower()
    if ext_norm and not ext_norm.startswith("."):
        ext_norm = f".{ext_norm}"

    def _bfs() -> list[dict[str, Any]]:
        _ensure_session(node)
        results: list[dict[str, Any]] = []
        queue: deque[tuple[str, str]] = deque(_initial_bfs_roots(node, ""))
        deadline = time.monotonic() + timeout_sec
        while queue and len(results) < max_results and time.monotonic() < deadline:
            cur_unc, cur_rel = queue.popleft()
            try:
                for entry in smbclient.scandir(cur_unc, **kw):
                    if entry.name in (".", "..", config.TRASH_DIR_NAME):
                        continue
                    try:
                        is_dir = entry.is_dir()
                        size, mtime = _entry_size_and_mtime(entry, is_dir)
                    except OSError:
                        continue
                    child_rel = f"{cur_rel}/{entry.name}" if cur_rel else entry.name
                    child_unc = f"{cur_unc}\\{entry.name}"
                    if is_dir:
                        queue.append((child_unc, child_rel))
                    if is_trash_rel_path(child_rel):
                        continue
                    item_ext = "" if is_dir else Path(entry.name).suffix.lower()
                    if q and q not in entry.name.lower() and q not in child_rel.lower():
                        continue
                    if ext_norm and (is_dir or item_ext != ext_norm):
                        continue
                    if min_size_bytes > 0 and (is_dir or size < min_size_bytes):
                        continue
                    results.append(
                        {
                            "name": entry.name,
                            "path": child_rel,
                            "is_dir": is_dir,
                            "size": size,
                            "mtime": mtime,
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
    node: dict[str, Any],
    rel_path: str = "",
    top_n: int = 50,
    max_depth: int = 10,
    timeout_sec: float = 20.0,
) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    kw = _smb_kwargs(node)

    def _scan() -> dict[str, Any]:
        _ensure_session(node)
        buckets = init_category_buckets()
        largest: list[dict[str, Any]] = []
        total_files = 0
        total_dirs = 0
        total_bytes = 0
        truncated = False
        queue: deque[tuple[str, str, int]] = deque(
            (unc, rel, 0) for unc, rel in _initial_bfs_roots(node, norm)
        )
        deadline = time.monotonic() + timeout_sec

        while queue:
            if time.monotonic() >= deadline:
                truncated = True
                break
            cur_unc, cur_rel, depth = queue.popleft()
            try:
                for entry in smbclient.scandir(cur_unc, **kw):
                    if entry.name in (".", "..", config.TRASH_DIR_NAME):
                        continue
                    try:
                        is_dir = entry.is_dir()
                        size, mtime = _entry_size_and_mtime(entry, is_dir)
                    except OSError:
                        continue
                    child_rel = f"{cur_rel}/{entry.name}" if cur_rel else entry.name
                    child_unc = f"{cur_unc}\\{entry.name}"
                    if is_dir:
                        total_dirs += 1
                        if depth < max_depth:
                            queue.append((child_unc, child_rel, depth + 1))
                    else:
                        total_files += 1
                        total_bytes += size
                        add_to_category(buckets, entry.name, size)
                        largest.append(
                            {
                                "name": entry.name,
                                "path": child_rel,
                                "size": size,
                                "mtime": mtime,
                                "ext": Path(entry.name).suffix.lower(),
                            }
                        )
            except OSError:
                continue

        largest.sort(key=lambda x: x["size"], reverse=True)
        return {
            "path": norm,
            "total_files": total_files,
            "total_dirs": total_dirs,
            "total_bytes": total_bytes,
            "truncated": truncated,
            "categories": format_categories(buckets),
            "largest_files": largest[:top_n],
        }

    return await asyncio.to_thread(_scan)


async def find_duplicates(
    node: dict[str, Any],
    rel_path: str = "",
    min_size_bytes: int = 1024,
    max_groups: int = 50,
    timeout_sec: float = 25.0,
) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    kw = _smb_kwargs(node)

    def _find() -> dict[str, Any]:
        _ensure_session(node)
        deadline = time.monotonic() + timeout_sec
        truncated = False
        by_size: dict[int, list[tuple[str, str]]] = {}
        queue: deque[tuple[str, str]] = deque(_initial_bfs_roots(node, norm))

        while queue:
            if time.monotonic() >= deadline:
                truncated = True
                break
            cur_unc, cur_rel = queue.popleft()
            try:
                for entry in smbclient.scandir(cur_unc, **kw):
                    if entry.name in (".", "..", config.TRASH_DIR_NAME):
                        continue
                    try:
                        is_dir = entry.is_dir()
                        size, _ = _entry_size_and_mtime(entry, is_dir)
                    except OSError:
                        continue
                    child_rel = f"{cur_rel}/{entry.name}" if cur_rel else entry.name
                    child_unc = f"{cur_unc}\\{entry.name}"
                    if is_dir:
                        queue.append((child_unc, child_rel))
                    else:
                        if size >= max(1, min_size_bytes):
                            by_size.setdefault(size, []).append((child_unc, child_rel))
            except OSError:
                continue

        groups: list[dict[str, Any]] = []
        reclaimable_bytes = 0
        for size in sorted((s for s, items in by_size.items() if len(items) > 1), reverse=True):
            if time.monotonic() >= deadline or len(groups) >= max_groups:
                if time.monotonic() >= deadline:
                    truncated = True
                break
            partial_map: dict[str, list[tuple[str, str]]] = {}
            for unc_p, rel_p in by_size[size]:
                try:
                    ph = _hash_smb_file_sync(unc_p, kw, max_bytes=65536)
                    partial_map.setdefault(ph, []).append((unc_p, rel_p))
                except OSError:
                    continue
            for p_items in partial_map.values():
                if len(p_items) < 2:
                    continue
                full_map: dict[str, list[str]] = {}
                for unc_p, rel_p in p_items:
                    try:
                        fh = _hash_smb_file_sync(unc_p, kw, max_bytes=None)
                        full_map.setdefault(fh, []).append(rel_p)
                    except OSError:
                        continue
                for fh, dup_rels in full_map.items():
                    if len(dup_rels) < 2:
                        continue
                    dup_sorted = sorted(dup_rels)
                    wasted = size * (len(dup_sorted) - 1)
                    reclaimable_bytes += wasted
                    groups.append(
                        {
                            "sha256": fh,
                            "size": size,
                            "count": len(dup_sorted),
                            "reclaimable_bytes": wasted,
                            "files": dup_sorted,
                        }
                    )
                    if len(groups) >= max_groups:
                        break

        groups.sort(key=lambda g: g["reclaimable_bytes"], reverse=True)
        return {
            "path": norm,
            "group_count": len(groups),
            "reclaimable_bytes": reclaimable_bytes,
            "truncated": truncated,
            "groups": groups[:max_groups],
        }

    return await asyncio.to_thread(_find)
