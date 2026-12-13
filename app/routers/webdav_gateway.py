"""Unified read-only aggregated WebDAV gateway (/dav) and TV media management API (/api/tv)."""

from __future__ import annotations

import asyncio
import html
import re
import time
import urllib.parse
import xml.sax.saxutils as saxutils
from email.utils import formatdate
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, StreamingResponse

from app import config, db, security
from app.models import TvWebdavConfigUpdate
from app.routers import system as system_router
from app.services import discovery, storage, tv_webdav

api_router = APIRouter(prefix="/api/tv", tags=["tv"], dependencies=[Depends(security.require_web_auth)])
dav_router = APIRouter(tags=["webdav-gateway"])

_DAV_METHODS = [
    "OPTIONS",
    "PROPFIND",
    "GET",
    "HEAD",
    "PUT",
    "DELETE",
    "MKCOL",
    "MOVE",
    "COPY",
    "LOCK",
    "UNLOCK",
    "PROPPATCH",
]
_READ_ONLY_ALLOW = "OPTIONS, PROPFIND, GET, HEAD"


def _extract_client_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        first = xff.split(",", 1)[0].strip()
        if first:
            return first
    xri = (request.headers.get("x-real-ip") or "").strip()
    if xri:
        return xri
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _xml_safe(text: str) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text or ""))
    return saxutils.escape(cleaned)


def _dav_href(*segments: str, is_dir: bool) -> str:
    encoded = [urllib.parse.quote(str(s), safe="") for s in segments if str(s)]
    if not encoded:
        return "/dav/"
    path = "/dav/" + "/".join(encoded)
    return path + "/" if is_dir else path


def _build_propfind_item(
    href: str,
    displayname: str,
    is_dir: bool,
    size: int = 0,
    mtime: float = 0.0,
    mime: str = "",
) -> str:
    res_type = "<D:collection/>" if is_dir else ""
    props = [
        f"<D:displayname>{_xml_safe(displayname)}</D:displayname>",
        f"<D:resourcetype>{res_type}</D:resourcetype>",
    ]
    if not is_dir:
        props.append(f"<D:getcontentlength>{max(0, int(size))}</D:getcontentlength>")
        if mime:
            props.append(f"<D:getcontenttype>{_xml_safe(mime)}</D:getcontenttype>")
        props.append(f'<D:getetag>"{max(0, int(size))}-{max(0, int(mtime))}"</D:getetag>')
    else:
        props.append(f'<D:getetag>"dir-{max(0, int(mtime))}"</D:getetag>')
    if mtime and mtime > 0:
        props.append(f"<D:getlastmodified>{formatdate(mtime, usegmt=True)}</D:getlastmodified>")

    return (
        "<D:response>"
        f"<D:href>{_xml_safe(href)}</D:href>"
        "<D:propstat>"
        f"<D:prop>{''.join(props)}</D:prop>"
        "<D:status>HTTP/1.1 200 OK</D:status>"
        "</D:propstat>"
        "</D:response>"
    )


def _multistatus_response(items_xml: list[str]) -> Response:
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<D:multistatus xmlns:D="DAV:">'
        + "".join(items_xml)
        + "</D:multistatus>"
    )
    return Response(content=body, status_code=207, media_type="application/xml; charset=utf-8")


def _html_dir_index(title: str, up_href: Optional[str], entries: list[dict[str, Any]]) -> HTMLResponse:
    rows: list[str] = []
    if up_href is not None:
        rows.append(f'<li><a href="{html.escape(up_href, quote=True)}">⬆️ 返回上一级 (../)</a></li>')
    for e in entries:
        icon = "📁" if e.get("is_dir") else "🎬"
        href = html.escape(e["href"], quote=True)
        name = html.escape(e["name"])
        rows.append(f'<li><a href="{href}">{icon} {name}</a></li>')
    body = (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'/>"
        f"<title>{html.escape(title)} · LAN NAS Hub TV</title>"
        "<style>body{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;padding:24px;line-height:1.8;}"
        "a{color:#60a5fa;text-decoration:none;}a:hover{text-decoration:underline;}ul{list-style:none;padding:0;}"
        "li{padding:4px 0;border-bottom:1px solid #1e293b;}</style></head><body>"
        f"<h2>📺 {html.escape(title)}</h2><p>只读聚合 WebDAV 媒体网关（支持 Kodi / Infuse / 当贝 / VidHub / VLC）</p>"
        f"<ul>{''.join(rows) or '<li>（空目录）</li>'}</ul></body></html>"
    )
    return HTMLResponse(content=body, status_code=200)


# ── TV Management REST API ──────────────────────────────────────────────────

@api_router.get("/config")
async def get_tv_config(request: Request, host: str = "") -> dict[str, Any]:
    lan_ips = discovery.get_lan_ips()
    preferred = system_router._preferred_host(request, lan_ips)  # noqa: SLF001
    target_host = system_router._resolve_target_host(request, host)  # noqa: SLF001
    cfg = tv_webdav.get_tv_config(include_secret=False)
    mounts = tv_webdav.resolve_mounts(cfg)
    return {
        "config": cfg,
        "mounts": mounts,
        "target_host": target_host,
        "port": config.PORT,
        "host_candidates": system_router._classify_host_candidates(lan_ips, preferred),  # noqa: SLF001
        "dav_url": f"http://{target_host}:{config.PORT}/dav",
        "recent_clients": tv_webdav.list_recent_tv_clients(),
    }


@api_router.put("/config")
async def update_tv_config(body: TvWebdavConfigUpdate) -> dict[str, Any]:
    saved = tv_webdav.save_tv_config(body.model_dump())
    return {
        "ok": True,
        "config": saved,
        "mounts": tv_webdav.resolve_mounts(saved),
    }


@api_router.post("/auto-detect")
async def auto_detect_media() -> dict[str, Any]:
    detected = await tv_webdav.auto_detect_media_shares()
    return {"shares": detected, "count": len(detected)}


@api_router.post("/test")
async def test_tv_gateway() -> dict[str, Any]:
    cfg = tv_webdav.get_tv_config(include_secret=False)
    mounts = tv_webdav.resolve_mounts(cfg)
    t0 = time.perf_counter()
    sample_mount = ""
    sample_items = 0
    error_msg = ""

    if cfg.get("enabled") and mounts:
        first = mounts[0]
        sample_mount = first["name"]
        try:
            items = await asyncio.wait_for(
                storage.list_dir(first["node_id"], first["sub_path"]),
                timeout=8.0,
            )
            sample_items = sum(1 for item in items if not tv_webdav.should_hide_entry(item, cfg))
        except Exception as exc:
            error_msg = str(exc)

    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    ok = bool(cfg.get("enabled") and len(mounts) > 0 and not error_msg)
    return {
        "ok": ok,
        "enabled": cfg.get("enabled", True),
        "mount_count": len(mounts),
        "auth_enabled": cfg.get("auth_enabled", False),
        "sample_mount": sample_mount,
        "sample_items": sample_items,
        "latency_ms": latency_ms,
        "error": error_msg,
        "checked_at": db.utc_now_iso(),
    }


# ── Unified Aggregated Read-Only WebDAV Endpoint (/dav) ─────────────────────

async def _handle_dav(full_path: str, request: Request) -> Response:
    method = request.method.upper()
    if method == "OPTIONS":
        return Response(
            status_code=200,
            headers={
                "DAV": "1",
                "Allow": _READ_ONLY_ALLOW,
                "MS-Author-Via": "DAV",
            },
        )

    cfg = tv_webdav.get_tv_config(include_secret=True)
    if not cfg.get("enabled", True):
        return Response(status_code=503, content="WebDAV TV Gateway is disabled")

    if method not in ("PROPFIND", "GET", "HEAD"):
        return Response(
            status_code=405,
            headers={"Allow": _READ_ONLY_ALLOW},
            content="Read-only TV WebDAV gateway",
        )

    if not tv_webdav.verify_dav_basic_auth(request.headers.get("authorization", ""), cfg):
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="LAN-NAS-Hub-TV"'},
            content="Unauthorized",
        )

    decoded = urllib.parse.unquote(full_path or "")
    if "\x00" in decoded:
        return Response(status_code=400, content="Invalid path")
    parts = [p for p in decoded.replace("\\", "/").split("/") if p not in ("", ".")]
    for seg in parts:
        if seg == "..":
            return Response(status_code=400, content="Path traversal not allowed")

    tv_webdav.record_tv_client(
        _extract_client_ip(request),
        request.headers.get("user-agent", ""),
        method,
        "/" + "/".join(parts),
    )

    mounts = tv_webdav.resolve_mounts(cfg)
    now_ts = time.time()

    # Virtual Root: /dav/
    if not parts:
        if method == "HEAD":
            return Response(status_code=200, media_type="inode/directory")
        if method == "GET":
            entries = [{"name": m["name"], "href": _dav_href(m["name"], is_dir=True), "is_dir": True} for m in mounts]
            return _html_dir_index("全部挂载媒体存储", None, entries)

        depth = (request.headers.get("depth") or "1").strip().lower()
        responses = [_build_propfind_item("/dav/", "LAN NAS Hub", is_dir=True, mtime=now_ts)]
        if depth != "0":
            for m in mounts:
                responses.append(
                    _build_propfind_item(
                        _dav_href(m["name"], is_dir=True),
                        m["name"],
                        is_dir=True,
                        mtime=now_ts,
                    )
                )
        return _multistatus_response(responses)

    # Inside a virtual mount: /dav/<mount_name>/...
    mount_name = parts[0]
    sub_parts = parts[1:]
    mount_map = {m["name"]: m for m in mounts}
    mount = mount_map.get(mount_name)
    if not mount:
        return Response(status_code=404, content="Mount not found")

    rel_segments = [p for p in (mount.get("sub_path") or "").split("/") if p] + sub_parts
    try:
        target_rel = security.normalize_rel_path("/".join(rel_segments))
    except ValueError as exc:
        return Response(status_code=400, content=str(exc))

    try:
        if not sub_parts and not mount.get("sub_path"):
            info: dict[str, Any] = {
                "name": mount_name,
                "is_dir": True,
                "size": 0,
                "mtime": now_ts,
                "mime": "inode/directory",
            }
        else:
            info = await storage.stat_item(mount["node_id"], target_rel)
            if not sub_parts:
                info = {**info, "name": mount_name, "is_dir": True}
    except (FileNotFoundError, KeyError):
        return Response(status_code=404, content="Not Found")
    except PermissionError as exc:
        return Response(status_code=403, content=str(exc))
    except Exception as exc:
        return Response(status_code=502, content=f"Backend error: {exc}")

    is_dir = bool(info.get("is_dir"))
    if sub_parts and tv_webdav.should_hide_entry(info, cfg):
        return Response(status_code=404, content="Not Found")

    self_href = _dav_href(mount_name, *sub_parts, is_dir=is_dir)

    if method == "PROPFIND":
        depth = (request.headers.get("depth") or "1").strip().lower()
        self_mime = "" if is_dir else tv_webdav.guess_media_mime(info["name"], info.get("mime", ""))
        responses = [
            _build_propfind_item(
                self_href,
                mount_name if not sub_parts else info["name"],
                is_dir=is_dir,
                size=int(info.get("size") or 0),
                mtime=float(info.get("mtime") or now_ts),
                mime=self_mime,
            )
        ]
        if is_dir and depth != "0":
            try:
                children = await storage.list_dir(mount["node_id"], target_rel)
            except FileNotFoundError:
                return Response(status_code=404, content="Not Found")
            except PermissionError as exc:
                return Response(status_code=403, content=str(exc))
            except Exception as exc:
                return Response(status_code=502, content=f"Backend list error: {exc}")

            for c in children:
                if tv_webdav.should_hide_entry(c, cfg):
                    continue
                c_dir = bool(c.get("is_dir"))
                c_mime = "" if c_dir else tv_webdav.guess_media_mime(c["name"], c.get("mime", ""))
                responses.append(
                    _build_propfind_item(
                        _dav_href(mount_name, *sub_parts, c["name"], is_dir=c_dir),
                        c["name"],
                        is_dir=c_dir,
                        size=int(c.get("size") or 0),
                        mtime=float(c.get("mtime") or 0.0),
                        mime=c_mime,
                    )
                )
        return _multistatus_response(responses)

    if is_dir:
        if method == "HEAD":
            return Response(status_code=200, media_type="inode/directory")
        try:
            children = await storage.list_dir(mount["node_id"], target_rel)
        except FileNotFoundError:
            return Response(status_code=404, content="Not Found")
        except Exception as exc:
            return Response(status_code=502, content=f"Backend list error: {exc}")

        entries = [
            {
                "name": c["name"],
                "href": _dav_href(mount_name, *sub_parts, c["name"], is_dir=bool(c.get("is_dir"))),
                "is_dir": bool(c.get("is_dir")),
            }
            for c in children
            if not tv_webdav.should_hide_entry(c, cfg)
        ]
        up_href = _dav_href(mount_name, *sub_parts[:-1], is_dir=True) if sub_parts else "/dav/"
        return _html_dir_index(mount_name if not sub_parts else "/".join(parts), up_href, entries)

    # File HEAD or GET (with RFC 7233 Range 206 support)
    total_size = max(0, int(info.get("size") or 0))
    mtime = float(info.get("mtime") or 0.0)
    mime = tv_webdav.guess_media_mime(info["name"], info.get("mime", ""))
    file_headers = {
        "Accept-Ranges": "bytes",
        "ETag": f'"{total_size}-{int(mtime)}"',
    }
    if mtime > 0:
        file_headers["Last-Modified"] = formatdate(mtime, usegmt=True)

    if method == "HEAD":
        file_headers["Content-Length"] = str(total_size)
        return Response(status_code=200, media_type=mime, headers=file_headers)

    range_header = request.headers.get("range")
    if range_header and total_size > 0:
        m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
        if m:
            start_s, end_s = m.group(1), m.group(2)
            if start_s == "" and end_s != "":
                suffix = int(end_s)
                start = max(0, total_size - suffix)
                end = total_size - 1
            else:
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else total_size - 1
            end = min(end, total_size - 1)
            if start > end or start >= total_size:
                raise HTTPException(
                    status_code=416,
                    detail="Range Not Satisfiable",
                    headers={"Content-Range": f"bytes */{total_size}"},
                )
            file_headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"
            file_headers["Content-Length"] = str(end - start + 1)
            return StreamingResponse(
                storage.read_stream(mount["node_id"], target_rel, start=start, end=end),
                status_code=206,
                media_type=mime,
                headers=file_headers,
            )

    file_headers["Content-Length"] = str(total_size)
    return StreamingResponse(
        storage.read_stream(mount["node_id"], target_rel),
        status_code=200,
        media_type=mime,
        headers=file_headers,
    )


@dav_router.api_route("/dav", methods=_DAV_METHODS, include_in_schema=False)
async def webdav_root_dispatch(request: Request) -> Response:
    return await _handle_dav("", request)


@dav_router.api_route("/dav/{full_path:path}", methods=_DAV_METHODS, include_in_schema=False)
async def webdav_sub_dispatch(full_path: str, request: Request) -> Response:
    return await _handle_dav(full_path, request)
