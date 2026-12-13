"""Distributed Workspace federation endpoints: push-index, members, Union Tree, search, diff, safe copy."""

from __future__ import annotations

import gzip
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app import db, security
from app.models import WorkspaceNodeMemberCreate, WorkspaceSkeletonRequest, WorkspaceSyncFileRequest
from app.services import workspace_hub

router = APIRouter(
    prefix="/api/workspace",
    tags=["workspace"],
    dependencies=[Depends(security.require_web_auth)],
)

_MAX_PUSH_BODY_BYTES = 50 * 1024 * 1024


@router.post("/push-index")
async def push_workspace_index(request: Request) -> dict[str, Any]:
    # If caller explicitly sends an Authorization header, always verify it even when PIN lock is off
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr:
        expected = db.get_setting("mcp_api_token") or ""
        provided = security.extract_token_from_request(request)
        if not security.verify_bearer_token(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="无效的 Bearer Token",
            )

    raw = await request.body()
    if len(raw) > _MAX_PUSH_BODY_BYTES:
        raise HTTPException(status_code=413, detail="索引数据包超过 50 MB 上限")

    if (request.headers.get("content-encoding") or "").strip().lower() == "gzip":
        try:
            raw = gzip.decompress(raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"gzip 解压失败: {exc}")
        if len(raw) > _MAX_PUSH_BODY_BYTES:
            raise HTTPException(status_code=413, detail="解压后索引数据超过 50 MB 上限")

    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无效的 JSON 载荷: {exc}")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="索引载荷必须是 JSON 对象")

    return workspace_hub.ingest_pushed_index(payload)


@router.get("/members")
async def list_workspace_members() -> dict[str, Any]:
    members = workspace_hub.list_members()
    return {"members": members, "count": len(members)}


@router.post("/members/node")
async def add_node_member(body: WorkspaceNodeMemberCreate) -> dict[str, Any]:
    try:
        member = workspace_hub.register_node_member(
            node_id=body.node_id,
            sub_path=body.sub_path,
            device_name=body.device_name,
            member_id=body.member_id,
        )
        init_res = None
        scan_res = None
        if body.init_skeleton:
            init_res = await workspace_hub.init_node_workspace_skeleton(body.node_id, body.sub_path)
        if body.scan_now:
            scan_res = await workspace_hub.scan_node_member(member["member_id"])
            member = workspace_hub.get_member(member["member_id"]) or member
        return {"ok": True, "member": member, "init_result": init_res, "scan_result": scan_res}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/members/{member_id}/scan")
async def scan_member(member_id: str) -> dict[str, Any]:
    try:
        res = await workspace_hub.scan_node_member(member_id)
        member = workspace_hub.get_member(member_id)
        return {"ok": True, "scan_result": res, "member": member}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/members/{member_id}")
async def remove_member(member_id: str) -> dict[str, Any]:
    if not workspace_hub.delete_member(member_id):
        raise HTTPException(status_code=404, detail="工作区成员不存在")
    return {"ok": True}


@router.get("/tree")
async def browse_union_tree(
    path: str = "",
    member_id: str = "",
    filter_mode: str = "all",
) -> dict[str, Any]:
    try:
        return workspace_hub.get_union_tree(parent_path=path, member_id=member_id, filter_mode=filter_mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/search")
async def search_workspace_files(
    q: str = "",
    member_id: str = "",
    category: str = "",
    filter_mode: str = "all",
    limit: int = 80,
) -> dict[str, Any]:
    return workspace_hub.search_workspace(
        query=q,
        member_id=member_id,
        category=category,
        filter_mode=filter_mode,
        limit=max(1, min(limit, 300)),
    )


@router.get("/diff")
async def diff_workspace_members(
    left: str = "",
    right: str = "",
    category: str = "",
    limit: int = 150,
) -> dict[str, Any]:
    return workspace_hub.diff_workspace(
        left_member_id=left,
        right_member_id=right,
        category=category,
        limit=max(1, min(limit, 500)),
    )


@router.post("/sync-file")
async def sync_file_between_members(body: WorkspaceSyncFileRequest) -> dict[str, Any]:
    try:
        return await workspace_hub.safe_copy_between_members(
            rel_path=body.rel_path,
            source_member_id=body.source_member_id,
            target_member_id=body.target_member_id,
            allow_overwrite=body.allow_overwrite,
        )
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/init-skeleton")
async def init_skeleton(body: WorkspaceSkeletonRequest) -> dict[str, Any]:
    try:
        return await workspace_hub.init_node_workspace_skeleton(body.node_id, body.sub_path)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
