"""Unified file management, streaming upload/download with Range support, search, space & duplicate analysis."""

from __future__ import annotations

import re
import urllib.parse
from typing import AsyncIterator, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from app import security
from app.models import DeleteRequest, MkdirRequest, RenameRequest, TransferRequest, WriteTextRequest
from app.security import normalize_rel_path
from app.services import storage

router = APIRouter(prefix="/api/files", tags=["files"], dependencies=[Depends(security.require_web_auth)])


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, NotADirectoryError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, FileExistsError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


@router.get("/search")
async def search_files(
    q: str = "",
    node_id: str = "",
    ext: str = "",
    min_size_mb: float = 0.0,
    max_results: int = 150,
) -> dict:
    try:
        min_bytes = int(max(0.0, min_size_mb) * 1024 * 1024)
        hits = await storage.search_files(
            query=q,
            node_id=node_id,
            ext=ext,
            min_size_bytes=min_bytes,
            max_results=max(1, min(max_results, 500)),
        )
        return {"results": hits, "count": len(hits)}
    except Exception as exc:
        raise _map_error(exc)


@router.post("/transfer")
async def transfer_item(body: TransferRequest) -> dict:
    try:
        item = await storage.transfer_path(
            source_node_id=body.source_node_id,
            source_path=body.source_path,
            target_node_id=body.target_node_id,
            target_path=body.target_path,
            operation=body.operation,
        )
        return {"ok": True, "item": item}
    except Exception as exc:
        raise _map_error(exc)


@router.get("/{node_id}/list")
async def list_directory(node_id: str, path: str = "") -> dict:
    try:
        items = await storage.list_dir(node_id, path)
        return {"node_id": node_id, "path": normalize_rel_path(path), "items": items}
    except Exception as exc:
        raise _map_error(exc)


@router.post("/{node_id}/mkdir")
async def mkdir(node_id: str, body: MkdirRequest) -> dict:
    try:
        item = await storage.create_dir(node_id, body.path)
        return {"ok": True, "item": item}
    except Exception as exc:
        raise _map_error(exc)


@router.post("/{node_id}/upload")
async def upload_files(
    node_id: str,
    path: str = Form(default=""),
    files: list[UploadFile] = File(...),
) -> dict:
    try:
        base_rel = normalize_rel_path(path)
        uploaded: list[dict] = []
        for up in files:
            safe_name = (up.filename or "upload.bin").replace("\\", "/").split("/")[-1]
            if not safe_name or safe_name in (".", ".."):
                raise ValueError("无效的文件名")
            rel = f"{base_rel}/{safe_name}".strip("/")

            async def _gen(u: UploadFile = up) -> AsyncIterator[bytes]:
                while True:
                    chunk = await u.read(512 * 1024)
                    if not chunk:
                        break
                    yield chunk

            item = await storage.write_stream(node_id, rel, _gen())
            uploaded.append(item)
        return {"ok": True, "uploaded": uploaded}
    except Exception as exc:
        raise _map_error(exc)


@router.get("/{node_id}/download")
async def download_file(
    node_id: str,
    path: str,
    request: Request,
    inline: int = 0,
):
    try:
        info = await storage.stat_item(node_id, path)
        if info["is_dir"]:
            raise ValueError("不支持直接下载文件夹")
        total_size = int(info["size"])
        mime = info.get("mime") or "application/octet-stream"
        filename = info["name"]
        encoded_name = urllib.parse.quote(filename)
        disp_type = "inline" if inline else "attachment"
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": f"{disp_type}; filename*=UTF-8''{encoded_name}",
        }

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
                headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"
                headers["Content-Length"] = str(end - start + 1)
                return StreamingResponse(
                    storage.read_stream(node_id, path, start=start, end=end),
                    status_code=206,
                    media_type=mime,
                    headers=headers,
                )

        if total_size >= 0:
            headers["Content-Length"] = str(total_size)
        return StreamingResponse(
            storage.read_stream(node_id, path),
            status_code=200,
            media_type=mime,
            headers=headers,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise _map_error(exc)


@router.get("/{node_id}/preview-text")
async def preview_text(node_id: str, path: str) -> dict:
    try:
        return await storage.read_text(node_id, path)
    except Exception as exc:
        raise _map_error(exc)


@router.post("/{node_id}/write-text")
async def write_text(node_id: str, body: WriteTextRequest) -> dict:
    try:
        item = await storage.write_text(node_id, body.path, body.content, append=body.append)
        return {"ok": True, "item": item}
    except Exception as exc:
        raise _map_error(exc)


@router.post("/{node_id}/rename")
async def rename_item(node_id: str, body: RenameRequest) -> dict:
    try:
        item = await storage.rename_item(node_id, body.path, body.new_name)
        return {"ok": True, "item": item}
    except Exception as exc:
        raise _map_error(exc)


@router.post("/{node_id}/delete")
async def delete_item(node_id: str, body: DeleteRequest) -> dict:
    try:
        res = await storage.delete_item(node_id, body.path, soft_trash=body.use_trash, deleted_by="web")
        return {"ok": True, **res}
    except Exception as exc:
        raise _map_error(exc)


@router.get("/{node_id}/analyze")
async def analyze_space(node_id: str, path: str = "", top_n: int = 50) -> dict:
    try:
        return await storage.analyze_space(node_id, rel_path=path, top_n=max(1, min(top_n, 200)))
    except Exception as exc:
        raise _map_error(exc)


@router.get("/{node_id}/duplicates")
async def find_duplicates(
    node_id: str,
    path: str = "",
    min_size_kb: int = 100,
    max_groups: int = 50,
) -> dict:
    try:
        return await storage.find_duplicates(
            node_id,
            rel_path=path,
            min_size_bytes=max(1, min_size_kb) * 1024,
            max_groups=max(1, min(max_groups, 100)),
        )
    except Exception as exc:
        raise _map_error(exc)
