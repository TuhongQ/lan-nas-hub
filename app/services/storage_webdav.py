"""Async WebDAV storage backend using httpx."""

from __future__ import annotations

import hashlib
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from collections import deque
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import httpx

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

_PROPFIND_LIST_BODY = """<?xml version="1.0" encoding="utf-8" ?>
<D:propfind xmlns:D="DAV:">
  <D:prop>
    <D:displayname/>
    <D:getcontentlength/>
    <D:getlastmodified/>
    <D:resourcetype/>
    <D:getcontenttype/>
  </D:prop>
</D:propfind>"""

_PROPFIND_QUOTA_BODY = """<?xml version="1.0" encoding="utf-8" ?>
<D:propfind xmlns:D="DAV:">
  <D:prop>
    <D:quota-available-bytes/>
    <D:quota-used-bytes/>
  </D:prop>
</D:propfind>"""


def _base_url(node: dict[str, Any]) -> str:
    scheme = "https" if node.get("use_https") else "http"
    host = (node.get("host") or "").strip()
    if not host:
        raise ValueError("WebDAV 节点缺少主机地址")
    port = int(node.get("port") or 0)
    default_port = 443 if scheme == "https" else 80
    port_part = f":{port}" if port and port != default_port else ""
    prefix = "/" + (node.get("share_or_path") or "").strip().strip("/")
    if prefix == "/":
        prefix = ""
    return f"{scheme}://{host}{port_part}{prefix}"


def _build_url(node: dict[str, Any], rel_path: str = "", is_dir: bool = False) -> str:
    base = _base_url(node).rstrip("/")
    norm = normalize_rel_path(rel_path)
    if not norm:
        return base + "/"
    encoded = "/".join(urllib.parse.quote(seg) for seg in norm.split("/"))
    return f"{base}/{encoded}{'/' if is_dir else ''}"


def _make_client(node: dict[str, Any], use_digest: bool = False) -> httpx.AsyncClient:
    username = (node.get("username") or "").strip()
    password = node.get("password") or ""
    auth: Optional[httpx.Auth] = None
    if username:
        auth = httpx.DigestAuth(username, password) if use_digest else httpx.BasicAuth(username, password)
    return httpx.AsyncClient(
        auth=auth,
        verify=bool(node.get("verify_ssl", False)),
        timeout=httpx.Timeout(30.0, connect=8.0),
        follow_redirects=True,
    )


async def _dav_request(
    node: dict[str, Any],
    method: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    async with _make_client(node, use_digest=False) as client:
        resp = await client.request(method, url, **kwargs)
        if resp.status_code == 401 and "digest" in (resp.headers.get("www-authenticate") or "").lower():
            async with _make_client(node, use_digest=True) as dclient:
                resp = await dclient.request(method, url, **kwargs)
        return resp


def _parse_http_mtime(val: str) -> float:
    if not val:
        return 0.0
    try:
        return parsedate_to_datetime(val).timestamp()
    except Exception:
        return 0.0


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


def parse_propfind_xml(xml_text: str, base_path: str = "/", target_rel: str = "") -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Parse WebDAV PROPFIND XML cleanly across vendor namespaces.

    Returns (entries, quota_dict).
    """
    root = ET.fromstring(xml_text)
    entries: list[dict[str, Any]] = []
    quota: dict[str, int] = {}

    norm_base = "/" + base_path.strip("/") if base_path.strip("/") else ""
    norm_target = normalize_rel_path(target_rel)
    target_full_path = (f"{norm_base}/{norm_target}" if norm_target else norm_base).rstrip("/") or "/"

    for resp_el in root.iter():
        if _local_tag(resp_el.tag) != "response":
            continue
        href_raw = ""
        displayname = ""
        size = 0
        mtime = 0.0
        is_dir = False
        content_type = ""

        for child in resp_el:
            lt = _local_tag(child.tag)
            if lt == "href" and child.text:
                href_raw = child.text.strip()
            elif lt == "propstat":
                status_text = ""
                prop_el = None
                for ps_child in child:
                    plt = _local_tag(ps_child.tag)
                    if plt == "status" and ps_child.text:
                        status_text = ps_child.text
                    elif plt == "prop":
                        prop_el = ps_child
                if status_text and " 200 " not in status_text:
                    continue
                if prop_el is not None:
                    for p in prop_el:
                        pt = _local_tag(p.tag)
                        if pt == "displayname" and p.text:
                            displayname = p.text.strip()
                        elif pt == "getcontentlength" and p.text:
                            try:
                                size = int(p.text.strip())
                            except ValueError:
                                pass
                        elif pt == "getlastmodified" and p.text:
                            mtime = _parse_http_mtime(p.text.strip())
                        elif pt == "getcontenttype" and p.text:
                            content_type = p.text.strip()
                        elif pt == "resourcetype":
                            for rt in p:
                                if _local_tag(rt.tag) == "collection":
                                    is_dir = True
                        elif pt == "quota-available-bytes" and p.text:
                            try:
                                quota["free"] = int(p.text.strip())
                            except ValueError:
                                pass
                        elif pt == "quota-used-bytes" and p.text:
                            try:
                                quota["used"] = int(p.text.strip())
                            except ValueError:
                                pass

        parsed_href = urllib.parse.urlsplit(href_raw).path if href_raw else ""
        decoded_href = urllib.parse.unquote(parsed_href).rstrip("/") or "/"

        # Skip the queried directory itself
        if decoded_href == target_full_path:
            continue

        rel = decoded_href
        if norm_base and rel.startswith(norm_base):
            rel = rel[len(norm_base) :]
        rel = rel.strip("/")
        name = displayname or (rel.split("/")[-1] if rel else "")
        if not name or name == config.TRASH_DIR_NAME:
            continue
        ext = "" if is_dir else Path(name).suffix.lower()
        entries.append(
            {
                "name": name,
                "path": rel,
                "is_dir": is_dir,
                "size": 0 if is_dir else size,
                "mtime": mtime,
                "ext": ext,
                "mime": "inode/directory" if is_dir else (content_type or guess_mime(name)),
            }
        )

    entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    if "free" in quota and "used" in quota:
        quota["total"] = quota["free"] + quota["used"]
    return entries, quota


async def get_disk_usage(node: dict[str, Any]) -> dict[str, int]:
    url = _build_url(node, "", is_dir=True)
    resp = await _dav_request(
        node,
        "PROPFIND",
        url,
        headers={"Depth": "0", "Content-Type": "application/xml"},
        content=_PROPFIND_QUOTA_BODY,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"WebDAV 请求失败: HTTP {resp.status_code}")
    base_path = urllib.parse.urlsplit(_base_url(node)).path
    _, quota = parse_propfind_xml(resp.text, base_path=base_path, target_rel="")
    return {
        "total": int(quota.get("total", 0)),
        "used": int(quota.get("used", 0)),
        "free": int(quota.get("free", 0)),
    }


async def list_dir(node: dict[str, Any], rel_path: str = "") -> list[dict[str, Any]]:
    norm = normalize_rel_path(rel_path)
    url = _build_url(node, norm, is_dir=True)
    resp = await _dav_request(
        node,
        "PROPFIND",
        url,
        headers={"Depth": "1", "Content-Type": "application/xml"},
        content=_PROPFIND_LIST_BODY,
    )
    if resp.status_code == 404:
        raise FileNotFoundError(f"目录不存在: {norm or '/'}")
    if resp.status_code >= 400:
        raise RuntimeError(f"WebDAV PROPFIND 失败: HTTP {resp.status_code}")
    base_path = urllib.parse.urlsplit(_base_url(node)).path
    entries, _ = parse_propfind_xml(resp.text, base_path=base_path, target_rel=norm)
    return entries


async def stat_item(node: dict[str, Any], rel_path: str) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not norm:
        return {
            "name": node.get("name", "WebDAV"),
            "path": "",
            "is_dir": True,
            "size": 0,
            "mtime": 0.0,
            "ext": "",
            "mime": "inode/directory",
        }
    parent = "/".join(norm.split("/")[:-1])
    entries = await list_dir(node, parent)
    for e in entries:
        if e["path"] == norm:
            return e
    raise FileNotFoundError(f"路径不存在: {rel_path}")


async def create_dir(node: dict[str, Any], rel_path: str) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("文件夹路径不能为空")
    parts = norm.split("/")
    cur = ""
    for part in parts:
        cur = f"{cur}/{part}" if cur else part
        url = _build_url(node, cur, is_dir=True)
        resp = await _dav_request(node, "MKCOL", url)
        if resp.status_code not in (200, 201, 204, 301, 405):
            raise RuntimeError(f"创建目录失败: HTTP {resp.status_code}")
    return await stat_item(node, norm)


async def read_text(node: dict[str, Any], rel_path: str, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    url = _build_url(node, norm)
    resp = await _dav_request(node, "GET", url, headers={"Range": f"bytes=0-{max_bytes - 1}"})
    if resp.status_code == 404:
        raise FileNotFoundError(f"文件不存在: {rel_path}")
    if resp.status_code >= 400:
        raise RuntimeError(f"读取失败: HTTP {resp.status_code}")
    raw = resp.content[:max_bytes]
    total_size = len(resp.content)
    content_range = resp.headers.get("content-range", "")
    if "/" in content_range:
        try:
            total_size = int(content_range.split("/")[-1])
        except ValueError:
            pass
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")
    return {"content": text, "size": total_size, "truncated": total_size > max_bytes or len(resp.content) > max_bytes}


async def write_text(node: dict[str, Any], rel_path: str, content: str, append: bool = False) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("文件路径不能为空")
    if "/" in norm:
        parent = "/".join(norm.split("/")[:-1])
        await create_dir(node, parent)
    payload = content.encode("utf-8")
    if append:
        try:
            existing = await read_text(node, norm, max_bytes=4 * 1024 * 1024)
            payload = (existing["content"] + content).encode("utf-8")
        except FileNotFoundError:
            pass
    url = _build_url(node, norm)
    resp = await _dav_request(node, "PUT", url, content=payload)
    if resp.status_code >= 400:
        raise RuntimeError(f"写入失败: HTTP {resp.status_code}")
    return await stat_item(node, norm)


async def rename_item(node: dict[str, Any], rel_path: str, new_name: str) -> dict[str, Any]:
    if not new_name or "/" in new_name or "\\" in new_name or new_name in (".", ".."):
        raise ValueError("无效的新名称")
    norm = normalize_rel_path(rel_path)
    parent = "/".join(norm.split("/")[:-1])
    dst_rel = f"{parent}/{new_name}" if parent else new_name
    return await move_item(node, norm, dst_rel)


async def copy_item(node: dict[str, Any], src_rel: str, dst_rel: str) -> dict[str, Any]:
    src_norm = normalize_rel_path(src_rel)
    dst_norm = normalize_rel_path(dst_rel)
    if "/" in dst_norm:
        await create_dir(node, "/".join(dst_norm.split("/")[:-1]))
    src_url = _build_url(node, src_norm)
    dst_url = _build_url(node, dst_norm)
    resp = await _dav_request(
        node,
        "COPY",
        src_url,
        headers={"Destination": dst_url, "Overwrite": "T"},
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"WebDAV COPY 失败: HTTP {resp.status_code}")
    return await stat_item(node, dst_norm)


async def move_item(node: dict[str, Any], src_rel: str, dst_rel: str) -> dict[str, Any]:
    src_norm = normalize_rel_path(src_rel)
    dst_norm = normalize_rel_path(dst_rel)
    if "/" in dst_norm:
        await create_dir(node, "/".join(dst_norm.split("/")[:-1]))
    src_url = _build_url(node, src_norm)
    dst_url = _build_url(node, dst_norm)
    resp = await _dav_request(
        node,
        "MOVE",
        src_url,
        headers={"Destination": dst_url, "Overwrite": "T"},
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"WebDAV MOVE 失败: HTTP {resp.status_code}")
    return await stat_item(node, dst_norm)


async def delete_item(node: dict[str, Any], rel_path: str, soft_trash: bool = False) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if not norm:
        raise ValueError("禁止删除根目录")
    info = await stat_item(node, norm)
    if soft_trash:
        trash_name = f"{uuid.uuid4().hex[:12]}_{info['name']}"
        trash_rel = f"{config.TRASH_DIR_NAME}/{trash_name}"
        await create_dir(node, config.TRASH_DIR_NAME)
        await move_item(node, norm, trash_rel)
        return {
            "deleted": True,
            "soft_trash": True,
            "original_path": norm,
            "trash_path": trash_rel,
            "is_dir": info["is_dir"],
            "size": info["size"],
        }
    url = _build_url(node, norm, is_dir=info["is_dir"])
    resp = await _dav_request(node, "DELETE", url)
    if resp.status_code == 404:
        raise FileNotFoundError(f"路径不存在: {rel_path}")
    if resp.status_code >= 400:
        raise RuntimeError(f"WebDAV DELETE 失败: HTTP {resp.status_code}")
    return {
        "deleted": True,
        "soft_trash": False,
        "original_path": norm,
        "trash_path": "",
        "is_dir": info["is_dir"],
        "size": info["size"],
    }


async def restore_trash_item(node: dict[str, Any], trash_rel: str, original_rel: str) -> dict[str, Any]:
    return await move_item(node, trash_rel, original_rel)


async def purge_trash_item(node: dict[str, Any], trash_rel: str) -> None:
    try:
        await delete_item(node, trash_rel, soft_trash=False)
    except FileNotFoundError:
        pass


async def write_stream(node: dict[str, Any], rel_path: str, stream: AsyncIterator[bytes]) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    if "/" in norm:
        await create_dir(node, "/".join(norm.split("/")[:-1]))
    url = _build_url(node, norm)
    async with _make_client(node, use_digest=False) as client:
        resp = await client.put(url, content=stream)
        if resp.status_code == 401 and "digest" in (resp.headers.get("www-authenticate") or "").lower():
            raise RuntimeError("Digest Auth 上传大文件请先在 WebDAV 启用 Basic Auth")
    if resp.status_code >= 400:
        raise RuntimeError(f"WebDAV 上传失败: HTTP {resp.status_code}")
    return await stat_item(node, norm)


async def read_stream(
    node: dict[str, Any], rel_path: str, start: int = 0, end: Optional[int] = None
) -> AsyncIterator[bytes]:
    norm = normalize_rel_path(rel_path)
    url = _build_url(node, norm)
    headers: dict[str, str] = {}
    if start > 0 or end is not None:
        end_str = str(end) if end is not None else ""
        headers["Range"] = f"bytes={start}-{end_str}"

    async with _make_client(node, use_digest=False) as client:
        async with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code >= 400:
                raise RuntimeError(f"WebDAV 下载失败: HTTP {resp.status_code}")
            async for chunk in resp.aiter_bytes(CHUNK_SIZE):
                if chunk:
                    yield chunk


async def search_files(
    node: dict[str, Any],
    query: str,
    ext: str = "",
    min_size_bytes: int = 0,
    max_results: int = 200,
    timeout_sec: float = 15.0,
) -> list[dict[str, Any]]:
    q = query.strip().lower()
    ext_norm = ext.strip().lower()
    if ext_norm and not ext_norm.startswith("."):
        ext_norm = f".{ext_norm}"
    results: list[dict[str, Any]] = []
    queue: deque[str] = deque([""])
    deadline = time.monotonic() + timeout_sec

    while queue and len(results) < max_results and time.monotonic() < deadline:
        cur = queue.popleft()
        try:
            entries = await list_dir(node, cur)
        except Exception:
            continue
        for item in entries:
            if is_trash_rel_path(item["path"]):
                continue
            if item["is_dir"]:
                queue.append(item["path"])
            if q and q not in item["name"].lower() and q not in item["path"].lower():
                continue
            if ext_norm and (item["is_dir"] or item["ext"] != ext_norm):
                continue
            if min_size_bytes > 0 and (item["is_dir"] or item["size"] < min_size_bytes):
                continue
            results.append(item)
            if len(results) >= max_results:
                break
    return results


async def analyze_space(
    node: dict[str, Any],
    rel_path: str = "",
    top_n: int = 50,
    max_depth: int = 8,
    timeout_sec: float = 20.0,
) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    buckets = init_category_buckets()
    largest: list[dict[str, Any]] = []
    total_files = 0
    total_dirs = 0
    total_bytes = 0
    truncated = False
    queue: deque[tuple[str, int]] = deque([(norm, 0)])
    deadline = time.monotonic() + timeout_sec

    while queue:
        if time.monotonic() >= deadline:
            truncated = True
            break
        cur, depth = queue.popleft()
        try:
            entries = await list_dir(node, cur)
        except Exception:
            continue
        for item in entries:
            if item["is_dir"]:
                total_dirs += 1
                if depth < max_depth:
                    queue.append((item["path"], depth + 1))
            else:
                total_files += 1
                size = int(item["size"])
                total_bytes += size
                add_to_category(buckets, item["name"], size)
                largest.append(
                    {
                        "name": item["name"],
                        "path": item["path"],
                        "size": size,
                        "mtime": item["mtime"],
                        "ext": item["ext"],
                    }
                )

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


async def find_duplicates(
    node: dict[str, Any],
    rel_path: str = "",
    min_size_bytes: int = 1024,
    max_groups: int = 50,
    timeout_sec: float = 25.0,
) -> dict[str, Any]:
    norm = normalize_rel_path(rel_path)
    deadline = time.monotonic() + timeout_sec
    truncated = False
    by_size: dict[int, list[str]] = {}
    queue: deque[str] = deque([norm])

    while queue:
        if time.monotonic() >= deadline:
            truncated = True
            break
        cur = queue.popleft()
        try:
            entries = await list_dir(node, cur)
        except Exception:
            continue
        for item in entries:
            if item["is_dir"]:
                queue.append(item["path"])
            else:
                size = int(item["size"])
                if size >= max(1, min_size_bytes):
                    by_size.setdefault(size, []).append(item["path"])

    groups: list[dict[str, Any]] = []
    reclaimable_bytes = 0
    for size in sorted((s for s, paths in by_size.items() if len(paths) > 1), reverse=True):
        if time.monotonic() >= deadline or len(groups) >= max_groups:
            if time.monotonic() >= deadline:
                truncated = True
            break
        full_map: dict[str, list[str]] = {}
        for p in by_size[size]:
            h = hashlib.sha256()
            try:
                async for chunk in read_stream(node, p):
                    h.update(chunk)
                full_map.setdefault(h.hexdigest(), []).append(p)
            except Exception:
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
