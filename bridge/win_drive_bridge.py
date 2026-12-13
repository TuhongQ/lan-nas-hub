"""Lightweight authenticated WebDAV server exposing all fixed Windows drives under /<DRIVE>/."""

from __future__ import annotations

import base64
import ctypes
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import urllib.parse
import xml.sax.saxutils as saxutils
from email.utils import formatdate
from pathlib import Path
from typing import Any, Optional

import aiofiles
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse

BRIDGE_DIR = Path(__file__).resolve().parent
AUTH_PATH = Path(os.getenv("WIN_BRIDGE_AUTH_PATH", str(BRIDGE_DIR / "bridge_auth.json"))).resolve()
LOG_PATH = BRIDGE_DIR / "bridge.log"
HOST = os.getenv("WIN_BRIDGE_HOST", "0.0.0.0")
PORT = int(os.getenv("WIN_BRIDGE_PORT", "18766"))
CHUNK_SIZE = 1024 * 512

# Optional override for tests: {"C": Path(...), "D": Path(...)}
_DRIVE_ROOT_OVERRIDES: Optional[dict[str, Path]] = None


def load_or_create_auth() -> tuple[str, str]:
    """Load or generate Basic Auth credentials in bridge_auth.json."""
    if AUTH_PATH.exists():
        data = json.loads(AUTH_PATH.read_text(encoding="utf-8"))
        user = str(data.get("username") or "").strip()
        pwd = str(data.get("password") or "").strip()
        if user and pwd:
            return user, pwd
    AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    user = "tuhong_bridge"
    pwd = secrets.token_urlsafe(24)
    AUTH_PATH.write_text(json.dumps({"username": user, "password": pwd}, indent=2), encoding="utf-8")
    return user, pwd


def _verify_basic_auth(auth_header: str) -> bool:
    if not auth_header or not auth_header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        provided_user, provided_pwd = decoded.split(":", 1)
    except Exception:
        return False
    expected_user, expected_pwd = load_or_create_auth()
    return hmac.compare_digest(provided_user, expected_user) and hmac.compare_digest(provided_pwd, expected_pwd)


def list_fixed_drives() -> list[dict[str, Any]]:
    """Return active fixed Windows drives (or overridden test drive roots)."""
    if _DRIVE_ROOT_OVERRIDES is not None:
        drives: list[dict[str, Any]] = []
        for letter, root in sorted(_DRIVE_ROOT_OVERRIDES.items()):
            drives.append({"letter": letter.upper(), "label": f"Disk_{letter.upper()}", "root": Path(root)})
        return drives

    if os.name != "nt":
        return []

    kernel32 = ctypes.windll.kernel32
    DRIVE_FIXED = 3
    drives = []
    bitmask = kernel32.GetLogicalDrives()
    for i in range(26):
        if not (bitmask & (1 << i)):
            continue
        letter = chr(65 + i)
        root_str = f"{letter}:\\"
        if kernel32.GetDriveTypeW(root_str) != DRIVE_FIXED:
            continue
        vol_buf = ctypes.create_unicode_buffer(256)
        ok = kernel32.GetVolumeInformationW(root_str, vol_buf, 256, None, None, None, None, 0)
        label = vol_buf.value.strip() if ok else ""
        drives.append({"letter": letter, "label": label, "root": Path(root_str)})
    return drives


def _resolve_dav_path(raw_path: str) -> tuple[Optional[str], Path | None, str]:
    """Resolve URL path into (drive_letter_or_None, real_filesystem_path_or_None, clean_rel_url).

    Returns (None, None, "") for virtual root "/".
    """
    decoded = urllib.parse.unquote(raw_path or "/")
    if "\x00" in decoded:
        raise ValueError("Invalid path")
    parts = [p for p in decoded.replace("\\", "/").split("/") if p not in ("", ".")]
    for p in parts:
        if p == "..":
            raise ValueError("Path traversal not allowed")
    if not parts:
        return None, None, ""

    drive = parts[0].upper().rstrip(":")
    drive_map = {d["letter"]: d["root"] for d in list_fixed_drives()}
    if drive not in drive_map:
        raise FileNotFoundError(f"Drive not found: {parts[0]}")

    root_real = os.path.realpath(str(drive_map[drive]))
    sub_parts = parts[1:]
    candidate = os.path.join(root_real, *sub_parts) if sub_parts else root_real
    target_real = os.path.realpath(candidate)
    if os.path.commonpath([os.path.normcase(root_real), os.path.normcase(target_real)]) != os.path.normcase(root_real):
        raise ValueError("Path traversal not allowed")

    clean_rel = "/".join([drive, *sub_parts])
    return drive, Path(target_real), clean_rel


def _xml_safe(text: str) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return saxutils.escape(cleaned)


def _encode_href(rel: str, is_dir: bool) -> str:
    if not rel:
        return "/"
    segs = "/".join(urllib.parse.quote(s) for s in rel.split("/") if s)
    return f"/{segs}/" if is_dir else f"/{segs}"


def _build_response_xml(
    href: str,
    displayname: str,
    is_dir: bool,
    size: int = 0,
    mtime: float = 0.0,
    mime: str = "",
    quota_used: Optional[int] = None,
    quota_free: Optional[int] = None,
) -> str:
    res_type = "<D:collection/>" if is_dir else ""
    parts = [f"<D:displayname>{_xml_safe(displayname)}</D:displayname>", f"<D:resourcetype>{res_type}</D:resourcetype>"]
    if not is_dir:
        parts.append(f"<D:getcontentlength>{size}</D:getcontentlength>")
        if mime:
            parts.append(f"<D:getcontenttype>{_xml_safe(mime)}</D:getcontenttype>")
    if mtime > 0:
        parts.append(f"<D:getlastmodified>{formatdate(mtime, usegmt=True)}</D:getlastmodified>")
    if quota_free is not None:
        parts.append(f"<D:quota-available-bytes>{quota_free}</D:quota-available-bytes>")
    if quota_used is not None:
        parts.append(f"<D:quota-used-bytes>{quota_used}</D:quota-used-bytes>")

    return (
        "<D:response>"
        f"<D:href>{_xml_safe(href)}</D:href>"
        "<D:propstat>"
        f"<D:prop>{''.join(parts)}</D:prop>"
        "<D:status>HTTP/1.1 200 OK</D:status>"
        "</D:propstat>"
        "</D:response>"
    )


def _multistatus_xml(responses: list[str]) -> Response:
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<D:multistatus xmlns:D="DAV:">'
        + "".join(responses)
        + "</D:multistatus>"
    )
    return Response(content=body, status_code=207, media_type="application/xml; charset=utf-8")


def _guess_mime(name: str) -> str:
    m, _ = mimetypes.guess_type(name)
    return m or "application/octet-stream"


app = FastAPI(title="Windows Multi-Drive WebDAV Bridge", docs_url=None, redoc_url=None)


@app.api_route(
    "/{full_path:path}",
    methods=["OPTIONS", "PROPFIND", "GET", "HEAD", "PUT", "MKCOL", "MOVE", "COPY", "DELETE"],
)
async def webdav_dispatch(full_path: str, request: Request) -> Response:
    if request.method != "OPTIONS" and not _verify_basic_auth(request.headers.get("authorization", "")):
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="WinDriveBridge"'},
            content="Unauthorized",
        )

    if request.method == "OPTIONS":
        return Response(
            status_code=200,
            headers={
                "DAV": "1, 2",
                "Allow": "OPTIONS, PROPFIND, GET, HEAD, PUT, MKCOL, MOVE, COPY, DELETE",
                "MS-Author-Via": "DAV",
            },
        )

    try:
        drive, target, clean_rel = _resolve_dav_path(full_path)
    except FileNotFoundError as exc:
        return Response(status_code=404, content=str(exc))
    except ValueError as exc:
        return Response(status_code=400, content=str(exc))

    method = request.method.upper()

    if method == "PROPFIND":
        depth = (request.headers.get("depth") or "1").strip().lower()
        responses: list[str] = []

        if target is None:
            # Virtual root listing all fixed drives
            drives = list_fixed_drives()
            total_used = 0
            total_free = 0
            for d in drives:
                try:
                    u = shutil.disk_usage(str(d["root"]))
                    total_used += int(u.used)
                    total_free += int(u.free)
                except OSError:
                    pass
            responses.append(
                _build_response_xml(
                    href="/",
                    displayname="TUHOME",
                    is_dir=True,
                    quota_used=total_used,
                    quota_free=total_free,
                )
            )
            if depth != "0":
                for d in drives:
                    lbl = f"{d['letter']} ({d['label']})" if d["label"] else f"{d['letter']}盘"
                    responses.append(
                        _build_response_xml(
                            href=f"/{d['letter']}/",
                            displayname=lbl,
                            is_dir=True,
                        )
                    )
            return _multistatus_xml(responses)

        if not target.exists():
            return Response(status_code=404, content="Not Found")

        is_dir = target.is_dir()
        try:
            st = target.stat()
            mtime = float(st.st_mtime)
            size = 0 if is_dir else int(st.st_size)
        except OSError:
            mtime, size = 0.0, 0

        q_used = q_free = None
        if clean_rel == drive:
            try:
                u = shutil.disk_usage(str(target))
                q_used, q_free = int(u.used), int(u.free)
            except OSError:
                pass

        responses.append(
            _build_response_xml(
                href=_encode_href(clean_rel, is_dir),
                displayname=target.name or f"{drive}:",
                is_dir=is_dir,
                size=size,
                mtime=mtime,
                mime="" if is_dir else _guess_mime(target.name),
                quota_used=q_used,
                quota_free=q_free,
            )
        )

        if is_dir and depth != "0":
            try:
                with os.scandir(target) as it:
                    for entry in it:
                        try:
                            e_dir = entry.is_dir(follow_symlinks=False)
                            e_st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        child_rel = f"{clean_rel}/{entry.name}"
                        responses.append(
                            _build_response_xml(
                                href=_encode_href(child_rel, e_dir),
                                displayname=entry.name,
                                is_dir=e_dir,
                                size=0 if e_dir else int(e_st.st_size),
                                mtime=float(e_st.st_mtime),
                                mime="" if e_dir else _guess_mime(entry.name),
                            )
                        )
            except OSError as exc:
                return Response(status_code=403, content=str(exc))

        return _multistatus_xml(responses)

    if method in ("GET", "HEAD"):
        if target is None or not target.exists():
            return Response(status_code=404, content="Not Found")
        if target.is_dir():
            return Response(status_code=405, content="Cannot GET a directory")
        total_size = target.stat().st_size
        mime = _guess_mime(target.name)
        headers = {
            "Accept-Ranges": "bytes",
            "Last-Modified": formatdate(target.stat().st_mtime, usegmt=True),
        }
        range_hdr = request.headers.get("range")
        start, end = 0, total_size - 1
        status_code = 200
        if range_hdr and total_size > 0:
            m = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip())
            if m:
                s_str, e_str = m.group(1), m.group(2)
                if s_str == "" and e_str != "":
                    start = max(0, total_size - int(e_str))
                    end = total_size - 1
                else:
                    start = int(s_str) if s_str else 0
                    end = int(e_str) if e_str else total_size - 1
                end = min(end, total_size - 1)
                if start > end or start >= total_size:
                    return Response(status_code=416, headers={"Content-Range": f"bytes */{total_size}"})
                status_code = 206
                headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"

        length = max(0, end - start + 1) if total_size > 0 else 0
        headers["Content-Length"] = str(length)
        if method == "HEAD":
            return Response(status_code=status_code, media_type=mime, headers=headers)

        async def _stream():
            async with aiofiles.open(target, "rb") as f:
                if start > 0:
                    await f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = await f.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    yield chunk
                    remaining -= len(chunk)

        return StreamingResponse(_stream(), status_code=status_code, media_type=mime, headers=headers)

    if method == "MKCOL":
        if target is None:
            return Response(status_code=403, content="Forbidden")
        if target.exists():
            return Response(status_code=405, content="Already exists")
        target.mkdir(parents=True, exist_ok=True)
        return Response(status_code=201)

    if method == "PUT":
        if target is None or clean_rel == drive:
            return Response(status_code=403, content="Cannot write to root")
        target.parent.mkdir(parents=True, exist_ok=True)
        async with aiofiles.open(target, "wb") as f:
            async for chunk in request.stream():
                if chunk:
                    await f.write(chunk)
        return Response(status_code=201)

    if method in ("MOVE", "COPY"):
        if target is None or not target.exists():
            return Response(status_code=404, content="Source not found")
        if method == "MOVE" and clean_rel == drive:
            return Response(status_code=403, content="Cannot move drive root")
        dest_hdr = request.headers.get("destination") or ""
        if not dest_hdr:
            return Response(status_code=400, content="Missing Destination header")
        dest_url_path = urllib.parse.urlsplit(dest_hdr).path
        try:
            dst_drive, dst_target, dst_rel = _resolve_dav_path(dest_url_path)
        except Exception as exc:
            return Response(status_code=400, content=str(exc))
        if dst_target is None or dst_rel == dst_drive:
            return Response(status_code=403, content="Invalid destination")
        dst_target.parent.mkdir(parents=True, exist_ok=True)
        if method == "COPY":
            if target.is_dir():
                shutil.copytree(target, dst_target, dirs_exist_ok=True)
            else:
                shutil.copy2(target, dst_target)
        else:
            shutil.move(str(target), str(dst_target))
        return Response(status_code=201)

    if method == "DELETE":
        if target is None or clean_rel == drive:
            return Response(status_code=403, content="Cannot delete root or drive root")
        if not target.exists():
            return Response(status_code=404, content="Not Found")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return Response(status_code=204)

    return Response(status_code=405)


def main() -> None:
    load_or_create_auth()
    # pythonw.exe sets sys.stdout/stderr to None; redirect to log file so Uvicorn never crashes
    if sys.stdout is None or sys.stderr is None:
        log_f = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_f
        if sys.stderr is None:
            sys.stderr = log_f
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning", use_colors=False)


if __name__ == "__main__":
    main()
