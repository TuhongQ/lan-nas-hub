"""Unified Cross-AI / Cross-Device Memory REST endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from app import security
from app.models import ActivityCreate, MemoryCreate, MemoryUpdate
from app.services import memory

router = APIRouter(prefix="/api/memory", tags=["memory"], dependencies=[Depends(security.require_web_auth)])


@router.get("/overview")
async def memory_overview() -> dict:
    return memory.get_overview()


@router.get("/items")
async def list_memory_items(
    q: str = "",
    category: str = "",
    source_ai: str = "",
    device_name: str = "",
    project_name: str = "",
    pinned_only: bool = False,
    limit: int = 100,
) -> dict:
    items = memory.list_memories(
        query=q,
        category=category,
        source_ai=source_ai,
        device_name=device_name,
        project_name=project_name,
        pinned_only=pinned_only,
        limit=limit,
    )
    return {"items": items, "count": len(items)}


@router.post("/items")
async def create_or_save_memory(body: MemoryCreate) -> dict:
    item = memory.save_memory(**body.model_dump())
    return {"item": item}


@router.put("/items/{memory_id}")
async def update_memory_item(memory_id: str, body: MemoryUpdate) -> dict:
    item = memory.update_memory(memory_id, body.model_dump(exclude_unset=True))
    if not item:
        raise HTTPException(status_code=404, detail="记忆条目不存在")
    return {"item": item}


@router.delete("/items/{memory_id}")
async def delete_memory_item(memory_id: str) -> dict:
    ok = memory.delete_memory(memory_id)
    if not ok:
        raise HTTPException(status_code=404, detail="记忆条目不存在")
    return {"ok": True}


@router.get("/activities")
async def list_activities(
    q: str = "",
    source_ai: str = "",
    device_name: str = "",
    project_name: str = "",
    days: int = 0,
    limit: int = 100,
) -> dict:
    items = memory.list_activities(
        query=q,
        source_ai=source_ai,
        device_name=device_name,
        project_name=project_name,
        days=days,
        limit=limit,
    )
    return {"items": items, "count": len(items)}


@router.post("/activities")
async def create_activity(body: ActivityCreate) -> dict:
    item = memory.log_activity(**body.model_dump())
    return {"item": item}


@router.delete("/activities/{activity_id}")
async def delete_activity_item(activity_id: str) -> dict:
    ok = memory.delete_activity(activity_id)
    if not ok:
        raise HTTPException(status_code=404, detail="动态记录不存在")
    return {"ok": True}


@router.get("/search")
async def search_memory_and_activities(
    q: str = "",
    kind: Literal["all", "memory", "activity"] = "all",
    source_ai: str = "",
    device_name: str = "",
    category: str = "",
    project_name: str = "",
    limit: int = 30,
) -> dict:
    items = memory.search_all(
        query=q,
        kind=kind,
        source_ai=source_ai,
        device_name=device_name,
        category=category,
        project_name=project_name,
        limit=limit,
    )
    return {"items": items, "count": len(items)}


@router.post("/sync-storage-map")
async def sync_storage_map() -> dict:
    res = await memory.sync_storage_map_to_memory(include_top_folders=True)
    return {"ok": True, "item": res["item"], "node_count": len(res["catalog"]), "catalog": res["catalog"]}


@router.get("/rules-snippet")
async def get_rules_snippet(
    source_ai: str = "ai-client",
    device_name: str = "MY-DEVICE",
    mcp_name: str = "lan-nas-hub",
    include_storage: bool = True,
) -> dict:
    catalog = await memory.collect_storage_catalog(include_top_folders=include_storage)
    return {
        "source_ai": source_ai,
        "device_name": device_name,
        "mcp_name": mcp_name,
        "markdown": memory.generate_rules_markdown(
            source_ai_hint=source_ai,
            device_name_hint=device_name,
            mcp_name=mcp_name,
            catalog=catalog,
        ),
    }
