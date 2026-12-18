"""Storage node CRUD, connection test, health check, metrics, and mount helpers."""

from __future__ import annotations

import asyncio

import ipaddress
import json
import time
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException
from app import config as app_config

from app import db, security
from app.models import AiAccessPatch, NodeCreate, NodeTestRequest, NodeUpdate
from app.services import discovery, memory, monitor, storage_smb


def _schedule_memory_sync() -> None:
    async def _run() -> None:
        try:
            await memory.sync_storage_map_to_memory(include_top_folders=True)
        except Exception:
            pass

    try:
        asyncio.create_task(_run())
    except RuntimeError:
        pass

router = APIRouter(prefix="/api/nodes", tags=["nodes"], dependencies=[Depends(security.require_web_auth)])

class DeviceMapUpdate(BaseModel):
    ip: str
    port: int = 22
    hostname: str = ""


def _read_device_map() -> dict:
    p = app_config.DATA_DIR / "device-map.json"
    if not p.exists():
        return {"updated_at": "", "devices": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("devices", {})
            return data
    except Exception:
        pass
    return {"updated_at": "", "devices": {}}


@router.get("/device-map")
async def get_device_map() -> dict:
    return _read_device_map()


@router.put("/device-map/{device_key}")
async def update_device_map(device_key: str, body: DeviceMapUpdate) -> dict:
    key = device_key.strip()
    if not key or "/" in key or ".." in key:
        raise HTTPException(status_code=400, detail="无效的设备标识")
    ip_str = body.ip.strip()
    try:
        ipaddress.ip_address(ip_str)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"无效的 IP 地址: {ip_str}")
    if not (1 <= body.port <= 65535):
        raise HTTPException(status_code=400, detail="端口范围须为 1-65535")

    data = _read_device_map()
    devices = data.setdefault("devices", {})
    prev = devices.get(key) if isinstance(devices.get(key), dict) else {}
    old_ip = prev.get("ip", "")
    ts_str = time.strftime("%Y-%m-%d %H:%M:%S")

    services = dict(prev.get("services") or {})
    if key == "ipad":
        services = {
            "llm": f"http://{ip_str}:11434/",
            "whisper": f"http://{ip_str}:11435/",
            "health": f"http://{ip_str}:11436/",
            "picoclaw": f"http://{ip_str}:18800/",
        }
    elif old_ip and old_ip != ip_str and services:
        services = {k: str(v).replace(old_ip, ip_str) for k, v in services.items()}

    entry = {
        **prev,
        "hostname": body.hostname.strip() or prev.get("hostname") or key,
        "ip": ip_str,
        "port": body.port,
        "updated_at": ts_str,
        "services": services,
    }
    devices[key] = entry
    data["updated_at"] = ts_str

    p = app_config.DATA_DIR / "device-map.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "key": key, "device": entry, "updated_at": ts_str}



@router.get("")
async def list_nodes() -> dict:
    return {"nodes": db.list_nodes()}


@router.post("")
async def create_node(body: NodeCreate) -> dict:
    node = db.create_node(body.model_dump())
    checked = await monitor.check_node(node["id"])
    _schedule_memory_sync()
    return {"node": checked or node}


@router.post("/test")
async def test_node_connection(body: NodeTestRequest) -> dict:
    payload = body.model_dump()
    if not payload.get("password") and body.node_id:
        existing = db.get_node_with_secret(body.node_id)
        if existing:
            payload["password"] = existing.get("password", "")
    if payload.get("protocol") == "smb":
        storage_smb.reset_host_session(payload.get("host", ""), int(payload.get("port") or 445))
    result = await monitor.probe_node_dict(payload)
    return result


@router.post("/smb-shares")
async def probe_smb_shares(body: NodeTestRequest) -> dict:
    payload = body.model_dump()
    if not payload.get("password") and body.node_id:
        existing = db.get_node_with_secret(body.node_id)
        if existing:
            payload["password"] = existing.get("password", "")
    try:
        shares = await storage_smb.list_shares(payload)
        return {"shares": shares}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/check-all")
async def check_all_nodes() -> dict:
    nodes = await monitor.check_all_nodes()
    return {"nodes": nodes}


@router.get("/{node_id}")
async def get_node(node_id: str) -> dict:
    node = db.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="节点不存在")
    return {"node": node}


@router.put("/{node_id}")
async def update_node(node_id: str, body: NodeUpdate) -> dict:
    updated = db.update_node(node_id, body.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail="节点不存在")
    if updated.get("protocol") == "smb":
        storage_smb.reset_host_session(updated.get("host", ""), int(updated.get("port") or 445))
    checked = await monitor.check_node(node_id)
    _schedule_memory_sync()
    return {"node": checked or updated}


@router.patch("/{node_id}/ai-access")
async def patch_ai_access(node_id: str, body: AiAccessPatch) -> dict:
    updated = db.update_node(node_id, {"ai_access": body.ai_access})
    if not updated:
        raise HTTPException(status_code=404, detail="节点不存在")
    _schedule_memory_sync()
    return {"node": updated}


@router.delete("/{node_id}")
async def delete_node(node_id: str) -> dict:
    ok = db.delete_node(node_id)
    if not ok:
        raise HTTPException(status_code=404, detail="节点不存在")
    _schedule_memory_sync()
    return {"ok": True}


@router.post("/{node_id}/check")
async def check_node(node_id: str) -> dict:
    node = await monitor.check_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="节点不存在")
    return {"node": node}


@router.get("/{node_id}/metrics")
async def get_node_metrics(node_id: str, limit: int = 120) -> dict:
    node = db.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="节点不存在")
    return {"metrics": db.get_node_metrics(node_id, limit=max(1, min(limit, 500)))}


@router.get("/{node_id}/mount-commands")
async def get_mount_commands(node_id: str) -> dict:
    node = db.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="节点不存在")
    return {"node": node, "commands": discovery.generate_mount_commands(node)}
