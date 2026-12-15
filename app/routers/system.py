"""System, authentication, AI/MCP configuration, audit log, trash, and LAN discovery routes."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import secrets
import socket
import time
from typing import Optional

from fastapi import APIRouter, Cookie, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import PlainTextResponse

from app import config, db, security
from app.models import (
    DiscoveryScanRequest,
    PinLoginRequest,
    PinSetupRequest,
    SnapshotConfigUpdate,
    SnapshotPushRequest,
    SnapshotRestoreRemoteRequest,
)
from app.services import discovery, snapshot, storage

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/system/auth/status")
async def auth_status(
    nas_hub_session: Optional[str] = Cookie(default=None, alias=security._SESSION_COOKIE),
) -> dict:
    pin_enabled = bool(db.get_setting("pin_hash"))
    if not pin_enabled:
        return {"pin_enabled": False, "authenticated": True}
    signing_key = db.get_setting("session_signing_key") or ""
    authenticated = security.verify_session_token(nas_hub_session, signing_key)
    return {"pin_enabled": True, "authenticated": authenticated}


@router.post("/system/auth/login")
async def auth_login(body: PinLoginRequest, response: Response) -> dict:
    pin_hash = db.get_setting("pin_hash")
    if not pin_hash:
        return {"ok": True}
    if not security.verify_pin(body.pin, pin_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="PIN 码错误")
    signing_key = db.get_setting("session_signing_key") or ""
    token = security.sign_session_token(signing_key)
    response.set_cookie(
        key=security._SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=security._SESSION_TTL_SECONDS,
    )
    return {"ok": True}


@router.post("/system/auth/logout")
async def auth_logout(response: Response) -> dict:
    response.delete_cookie(security._SESSION_COOKIE)
    return {"ok": True}


@router.post("/system/auth/setup", dependencies=[Depends(security.require_web_auth)])
async def auth_setup(body: PinSetupRequest, response: Response) -> dict:
    existing_hash = db.get_setting("pin_hash")
    if existing_hash and not security.verify_pin(body.current_pin, existing_hash):
        raise HTTPException(status_code=400, detail="当前 PIN 码不正确")

    if not body.enabled:
        db.delete_setting("pin_hash")
        response.delete_cookie(security._SESSION_COOKIE)
        return {"pin_enabled": False}

    if len(body.pin) < 4:
        raise HTTPException(status_code=400, detail="PIN 码长度至少 4 位")
    db.set_setting("pin_hash", security.hash_pin(body.pin))
    signing_key = db.get_setting("session_signing_key") or ""
    token = security.sign_session_token(signing_key)
    response.set_cookie(
        key=security._SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=security._SESSION_TTL_SECONDS,
    )
    return {"pin_enabled": True}


_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SAFE_DEVICE_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff ]+$")


def _preferred_host(request: Request, lan_ips: list[str]) -> str:
    req_host = (request.url.hostname or "").strip()
    if req_host and req_host not in ("127.0.0.1", "localhost", "testserver", "0.0.0.0"):
        return req_host
    return lan_ips[0] if lan_ips else "127.0.0.1"


def _classify_host_candidates(lan_ips: list[str], preferred_ip: str) -> list[dict[str, str]]:
    ordered: list[str] = []
    for ip in [preferred_ip, *lan_ips]:
        if ip and ip not in ordered:
            ordered.append(ip)
    candidates: list[dict[str, str]] = []
    for ip in ordered:
        if ip.startswith("192.168.191.") or ip.startswith("10.147.") or ip.startswith("100."):
            label = "ZeroTier / 异地组网 IP"
        elif ip.startswith(("192.168.", "10.", "172.")):
            label = "局域网 IP"
        else:
            label = "访问地址"
        candidates.append({"host": ip, "label": label})
    return candidates


def _resolve_target_host(request: Request, host_override: str = "") -> str:
    lan_ips = discovery.get_lan_ips()
    h = host_override.strip()
    if h:
        if not _SAFE_HOST_RE.fullmatch(h):
            raise HTTPException(status_code=400, detail="无效的主机名或 IP")
        return h
    return _preferred_host(request, lan_ips)


def _require_setup_token(request: Request) -> str:
    expected = db.get_setting("mcp_api_token") or ""
    provided = security.extract_token_from_request(request)
    if not security.verify_bearer_token(provided, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效或缺失 MCP Token")
    return expected


@router.get("/system/info", dependencies=[Depends(security.require_web_auth)])
async def system_info(request: Request) -> dict:
    lan_ips = discovery.get_lan_ips()
    port = config.PORT
    primary_ip = _preferred_host(request, lan_ips)
    access_urls = [f"http://{ip}:{port}" for ip in lan_ips] or [f"http://127.0.0.1:{port}"]
    fnos_volumes: list[str] = []
    if config.FNOS_MOUNT_ROOT.exists() and config.FNOS_MOUNT_ROOT.is_dir():
        fnos_volumes = [
            p.name for p in sorted(config.FNOS_MOUNT_ROOT.iterdir())
            if p.is_dir() and not p.name.startswith(".")
        ]

    return {
        "hostname": socket.gethostname(),
        "platform": platform.system(),
        "os_name": os.name,
        "port": port,
        "lan_ips": lan_ips,
        "primary_ip": primary_ip,
        "access_urls": access_urls,
        "mcp_url": f"http://{primary_ip}:{port}/mcp",
        "webdav_tv_url": f"http://{primary_ip}:{port}/dav",
        "pin_enabled": bool(db.get_setting("pin_hash")),
        "fnos_mount_root": str(config.FNOS_MOUNT_ROOT),
        "fnos_mount_exists": config.FNOS_MOUNT_ROOT.exists(),
        "fnos_volumes": fnos_volumes,
    }


@router.get("/system/ai-config", dependencies=[Depends(security.require_web_auth)])
async def ai_config(request: Request, host: str = "") -> dict:
    lan_ips = discovery.get_lan_ips()
    preferred = _preferred_host(request, lan_ips)
    target_host = _resolve_target_host(request, host)
    port = config.PORT
    token = db.get_setting("mcp_api_token") or ""
    base_url = f"http://{target_host}:{port}"
    mcp_url = f"{base_url}/mcp"
    mcp_url_with_token = f"{mcp_url}?token={token}"

    antigravity_cfg = {
        "mcpServers": {
            "lan-nas-hub": {
                "url": mcp_url_with_token,
            }
        }
    }
    generic_http_cfg = {
        "mcpServers": {
            "lan-nas-hub": {
                "type": "streamable-http",
                "url": mcp_url,
                "headers": {
                    "Authorization": f"Bearer {token}",
                },
            }
        }
    }
    codex_cfg_toml = f'[mcp_servers.lan_nas_hub]\nurl = "{mcp_url_with_token}"\n'

    return {
        "target_host": target_host,
        "port": port,
        "host_candidates": _classify_host_candidates(lan_ips, preferred),
        "mcp_url": mcp_url,
        "all_mcp_urls": [f"http://{ip}:{port}/mcp" for ip in lan_ips] or [f"http://127.0.0.1:{port}/mcp"],
        "token": token,
        "antigravity_config_json": json.dumps(antigravity_cfg, indent=2, ensure_ascii=False),
        "generic_config_json": json.dumps(generic_http_cfg, indent=2, ensure_ascii=False),
        "codex_config_toml": codex_cfg_toml,
        "win_oneline_cmd": f'irm "{base_url}/api/system/setup-script.ps1?token={token}&host={target_host}" | iex',
        "mac_oneline_cmd": f'curl -fsSL "{base_url}/api/system/setup-script.sh?token={token}&host={target_host}" | bash',
    }


@router.get("/system/setup-script.ps1", response_class=PlainTextResponse)
async def setup_script_ps1(request: Request, host: str = "", device: str = "") -> str:
    token = _require_setup_token(request)
    target_host = _resolve_target_host(request, host)
    clean_device = device.strip()
    if clean_device and not _SAFE_DEVICE_RE.fullmatch(clean_device):
        raise HTTPException(status_code=400, detail="无效的设备名称")

    base_url = f"http://{target_host}:{config.PORT}"
    mcp_url_with_token = f"{base_url}/mcp?token={token}"
    device_expr = f"'{clean_device}'" if clean_device else "$env:COMPUTERNAME"

    return f"""$ErrorActionPreference = "Stop"
$BaseUrl = "{base_url}"
$Token = "{token}"
$McpUrl = "{mcp_url_with_token}"
$DeviceName = {device_expr}
if ([string]::IsNullOrWhiteSpace($DeviceName)) {{ $DeviceName = [System.Net.Dns]::GetHostName() }}
$Utf8NoBom = New-Object System.Text.UTF8Encoding $false
$Headers = @{{ Authorization = "Bearer $Token" }}
$EncodedDev = [System.Uri]::EscapeDataString($DeviceName)

Write-Host "=== LAN NAS Hub Setup for [$DeviceName] ===" -ForegroundColor Cyan

# 1. Antigravity MCP & Rules
$AgyDir = Join-Path $HOME ".gemini\\config"
New-Item -ItemType Directory -Force -Path $AgyDir | Out-Null
$AgyMcp = Join-Path $AgyDir "mcp_config.json"
$AgyObj = @{{}}
if (Test-Path $AgyMcp) {{
    $rawAgy = [System.IO.File]::ReadAllText($AgyMcp, $Utf8NoBom).Trim()
    if ($rawAgy) {{
        Copy-Item $AgyMcp "$AgyMcp.bak" -Force
        $parsed = $rawAgy | ConvertFrom-Json
        foreach ($prop in $parsed.PSObject.Properties) {{ $AgyObj[$prop.Name] = $prop.Value }}
    }}
}}
if (-not $AgyObj.ContainsKey("mcpServers") -or -not $AgyObj["mcpServers"]) {{
    $AgyObj["mcpServers"] = @{{}}
}} elseif ($AgyObj["mcpServers"] -is [PSCustomObject]) {{
    $srvMap = @{{}}
    foreach ($p in $AgyObj["mcpServers"].PSObject.Properties) {{ $srvMap[$p.Name] = $p.Value }}
    $AgyObj["mcpServers"] = $srvMap
}}
$AgyObj["mcpServers"]["lan-nas-hub"] = @{{ url = $McpUrl }}
[System.IO.File]::WriteAllText($AgyMcp, ($AgyObj | ConvertTo-Json -Depth 10) + "`n", $Utf8NoBom)

$AgyRules = Join-Path $AgyDir "GEMINI.md"
if (Test-Path $AgyRules) {{ Copy-Item $AgyRules "$AgyRules.bak" -Force }}
$agyMdResp = Invoke-RestMethod -Uri "$BaseUrl/api/memory/rules-snippet?source_ai=antigravity&device_name=$EncodedDev&mcp_name=lan-nas-hub&include_storage=true" -Headers $Headers
[System.IO.File]::WriteAllText($AgyRules, $agyMdResp.markdown, $Utf8NoBom)
Write-Host "[OK] Antigravity configured: $AgyMcp & $AgyRules" -ForegroundColor Green

# 2. Codex MCP & Rules
$CodexDir = Join-Path $HOME ".codex"
New-Item -ItemType Directory -Force -Path $CodexDir | Out-Null
$CodexToml = Join-Path $CodexDir "config.toml"
if (Test-Path $CodexToml) {{ Copy-Item $CodexToml "$CodexToml.bak" -Force }}

$codexCmd = Get-Command codex -ErrorAction SilentlyContinue
if ($codexCmd) {{
    & $codexCmd.Source mcp remove lan_nas_hub 2>$null | Out-Null
    & $codexCmd.Source mcp add lan_nas_hub --url $McpUrl | Out-Null
}} else {{
    $tomlText = if (Test-Path $CodexToml) {{ [System.IO.File]::ReadAllText($CodexToml, $Utf8NoBom) }} else {{ "" }}
    $tomlText = [System.Text.RegularExpressions.Regex]::Replace($tomlText, '(?ms)^\\[mcp_servers\\.lan_nas_hub\\]\\r?\\n(?:[^\\[].*\\r?\\n?)*', '')
    $tomlText = $tomlText.TrimEnd() + "`n`n[mcp_servers.lan_nas_hub]`nurl = `"$McpUrl`"`n"
    [System.IO.File]::WriteAllText($CodexToml, $tomlText.TrimStart(), $Utf8NoBom)
}}

$CodexRules = Join-Path $CodexDir "AGENTS.md"
if (Test-Path $CodexRules) {{ Copy-Item $CodexRules "$CodexRules.bak" -Force }}
$codexMdResp = Invoke-RestMethod -Uri "$BaseUrl/api/memory/rules-snippet?source_ai=codex&device_name=$EncodedDev&mcp_name=lan_nas_hub&include_storage=true" -Headers $Headers
[System.IO.File]::WriteAllText($CodexRules, $codexMdResp.markdown, $Utf8NoBom)
Write-Host "[OK] Codex configured: $CodexToml & $CodexRules" -ForegroundColor Green

Write-Host "Done! Restart or open a new Antigravity / Codex session to use Unified Memory & all NAS storage." -ForegroundColor Yellow
"""


@router.get("/system/setup-script.sh", response_class=PlainTextResponse)
async def setup_script_sh(request: Request, host: str = "", device: str = "") -> str:
    token = _require_setup_token(request)
    target_host = _resolve_target_host(request, host)
    clean_device = device.strip()
    if clean_device and not _SAFE_DEVICE_RE.fullmatch(clean_device):
        raise HTTPException(status_code=400, detail="无效的设备名称")

    base_url = f"http://{target_host}:{config.PORT}"
    mcp_url_with_token = f"{base_url}/mcp?token={token}"
    device_init = f'DEVICE_NAME="{clean_device}"' if clean_device else 'DEVICE_NAME="$(scutil --get ComputerName 2>/dev/null || hostname -s 2>/dev/null || echo MY-MAC)"'

    return f"""#!/usr/bin/env bash
set -euo pipefail

BASE_URL="{base_url}"
TOKEN="{token}"
MCP_URL="{mcp_url_with_token}"
{device_init}

echo "=== 正在为设备 [$DEVICE_NAME] 接入 LAN NAS Hub ==="

mkdir -p "$HOME/.gemini/config" "$HOME/.codex"

export LAN_HUB_BASE="$BASE_URL"
export LAN_HUB_TOKEN="$TOKEN"
export LAN_HUB_MCP_URL="$MCP_URL"
export LAN_HUB_DEVICE="$DEVICE_NAME"

python3 - << 'PYEOF'
import json, os, pathlib, re, shutil, urllib.parse, urllib.request

base = os.environ["LAN_HUB_BASE"]
token = os.environ["LAN_HUB_TOKEN"]
mcp_url = os.environ["LAN_HUB_MCP_URL"]
device = os.environ["LAN_HUB_DEVICE"]
home = pathlib.Path.home()

# 1. Antigravity mcp_config.json
agy_dir = home / ".gemini" / "config"
agy_mcp = agy_dir / "mcp_config.json"
agy_data = {{}}
if agy_mcp.exists():
    raw = agy_mcp.read_text(encoding="utf-8").strip()
    if raw:
        shutil.copy2(agy_mcp, str(agy_mcp) + ".bak")
        agy_data = json.loads(raw)
agy_data.setdefault("mcpServers", {{}})["lan-nas-hub"] = {{"url": mcp_url}}
agy_mcp.write_text(json.dumps(agy_data, indent=2, ensure_ascii=False) + "\\n", encoding="utf-8")

# 2. Codex config.toml
codex_dir = home / ".codex"
codex_toml = codex_dir / "config.toml"
toml_text = ""
if codex_toml.exists():
    shutil.copy2(codex_toml, str(codex_toml) + ".bak")
    toml_text = codex_toml.read_text(encoding="utf-8")
toml_text = re.sub(r"(?ms)^\\[mcp_servers\\.lan_nas_hub\\]\\n(?:[^\\[].*\\n?)*", "", toml_text).rstrip()
new_block = f'[mcp_servers.lan_nas_hub]\\nurl = "{{mcp_url}}"\\n'
codex_toml.write_text((toml_text + "\\n\\n" + new_block).lstrip(), encoding="utf-8")

# 3. Download GEMINI.md & AGENTS.md
def fetch_rules(source_ai: str, mcp_name: str) -> str:
    qs = urllib.parse.urlencode({{
        "source_ai": source_ai,
        "device_name": device,
        "mcp_name": mcp_name,
        "include_storage": "true",
    }})
    req = urllib.request.Request(
        f"{{base}}/api/memory/rules-snippet?{{qs}}",
        headers={{"Authorization": f"Bearer {{token}}"}},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))["markdown"]

agy_rules = agy_dir / "GEMINI.md"
if agy_rules.exists():
    shutil.copy2(agy_rules, str(agy_rules) + ".bak")
agy_rules.write_text(fetch_rules("antigravity", "lan-nas-hub"), encoding="utf-8")

codex_rules = codex_dir / "AGENTS.md"
if codex_rules.exists():
    shutil.copy2(codex_rules, str(codex_rules) + ".bak")
codex_rules.write_text(fetch_rules("codex", "lan_nas_hub"), encoding="utf-8")
PYEOF

echo "[OK] Antigravity 已配置: $HOME/.gemini/config/mcp_config.json 与 GEMINI.md"
echo "[OK] Codex 已配置: $HOME/.codex/config.toml 与 AGENTS.md"
echo "全部配置完成！请重启或新开 Antigravity / Codex 对话即可同步使用统一记忆与全网 NAS 存储。"
"""


@router.post("/system/ai-token/rotate", dependencies=[Depends(security.require_web_auth)])
async def rotate_ai_token() -> dict:
    new_token = secrets.token_urlsafe(32)
    db.set_setting("mcp_api_token", new_token)
    return {"token": new_token}


@router.get("/system/mcp-clients", dependencies=[Depends(security.require_web_auth)])
async def list_mcp_clients(limit: int = 50) -> dict:
    clients = db.list_mcp_clients(limit=max(1, min(limit, 200)))
    summary = {
        "total": len(clients),
        "active": sum(1 for c in clients if c.get("activity_status") == "active"),
        "idle": sum(1 for c in clients if c.get("activity_status") == "idle"),
        "offline": sum(1 for c in clients if c.get("activity_status") == "offline"),
    }
    return {"clients": clients, "summary": summary}


@router.delete("/system/mcp-clients/{client_key}", dependencies=[Depends(security.require_web_auth)])
async def remove_mcp_client(client_key: str) -> dict:
    if not db.delete_mcp_client(client_key):
        raise HTTPException(status_code=404, detail="客户端记录不存在")
    return {"ok": True}


@router.post("/system/mcp-health", dependencies=[Depends(security.require_web_auth)])
async def check_mcp_health() -> dict:
    from app.mcp_server import mcp_server

    t0 = time.perf_counter()
    tools = await mcp_server.list_tools()
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    token_ok = bool(db.get_setting("mcp_api_token"))
    nodes = db.list_nodes()
    clients = db.list_mcp_clients(limit=100)
    ok = bool(token_ok and len(tools) > 0)
    return {
        "ok": ok,
        "status": "healthy" if ok else "degraded",
        "server_name": "lan-nas-hub",
        "transport": "Streamable HTTP (stateless)",
        "tool_count": len(tools),
        "token_configured": token_ok,
        "node_count": len(nodes),
        "client_count": len(clients),
        "latency_ms": latency_ms,
        "checked_at": db.utc_now_iso(),
    }


@router.get("/system/audit-logs", dependencies=[Depends(security.require_web_auth)])
async def get_audit_logs(limit: int = 100) -> dict:
    return {"logs": db.list_audit_logs(limit=max(1, min(limit, 500)))}


@router.get("/system/trash", dependencies=[Depends(security.require_web_auth)])
async def get_trash(node_id: Optional[str] = None, limit: int = 100) -> dict:
    return {"items": db.list_trash_items(node_id=node_id, limit=max(1, min(limit, 500)))}


@router.post("/system/trash/{trash_id}/restore", dependencies=[Depends(security.require_web_auth)])
async def restore_trash_item(trash_id: str) -> dict:
    try:
        restored = await storage.restore_trash(trash_id)
        return {"ok": True, "item": restored}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/system/trash/{trash_id}", dependencies=[Depends(security.require_web_auth)])
async def purge_trash_item(trash_id: str) -> dict:
    try:
        await storage.purge_trash(trash_id)
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/discovery/scan", dependencies=[Depends(security.require_web_auth)])
async def scan_lan_devices(body: DiscoveryScanRequest) -> dict:
    try:
        return await discovery.scan_lan(subnet_prefix=body.subnet_prefix)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/system/snapshot/config", dependencies=[Depends(security.require_web_auth)])
async def get_snapshot_config_endpoint() -> dict:
    cfg = snapshot.get_snapshot_config()
    db_size = config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0
    key_exists = config.KEY_PATH.exists()
    remote_snapshots: list[dict] = []
    remote_error = ""
    if cfg.get("target_node_id"):
        try:
            remote_snapshots = await snapshot.list_remote_snapshots()
        except Exception as exc:
            remote_error = str(exc)
    return {
        "config": cfg,
        "db_size_bytes": db_size,
        "key_exists": key_exists,
        "remote_snapshots": remote_snapshots,
        "remote_error": remote_error,
    }


@router.put("/system/snapshot/config", dependencies=[Depends(security.require_web_auth)])
async def update_snapshot_config_endpoint(body: SnapshotConfigUpdate) -> dict:
    try:
        cfg = snapshot.save_snapshot_config(body.model_dump(exclude_unset=True))
        return {"config": cfg}
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/system/snapshot/download", dependencies=[Depends(security.require_web_auth)])
async def download_snapshot_endpoint(include_secret_key: bool = True) -> Response:
    try:
        zip_bytes, filename, _ = await asyncio.to_thread(
            snapshot.build_snapshot_zip, include_secret_key=include_secret_key
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"生成快照失败: {exc}")


@router.post("/system/snapshot/push", dependencies=[Depends(security.require_web_auth)])
async def push_snapshot_endpoint(body: Optional[SnapshotPushRequest] = None) -> dict:
    try:
        return await snapshot.push_snapshot_to_node(
            node_id=body.target_node_id if body else None,
            target_path=body.target_path if body else None,
            keep_count=body.keep_count if body else None,
            include_secret_key=body.include_secret_key if body else None,
            trigger="manual",
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"异机备份失败: {exc}")


@router.post("/system/snapshot/restore", dependencies=[Depends(security.require_web_auth)])
async def restore_snapshot_upload_endpoint(
    file: UploadFile = File(...),
    restore_secret_key: bool = Form(True),
) -> dict:
    zip_bytes = await file.read()
    if len(zip_bytes) > snapshot.MAX_SNAPSHOT_BYTES:
        raise HTTPException(status_code=413, detail="快照文件超过 512 MB 上限")
    try:
        return await asyncio.to_thread(
            snapshot.restore_snapshot_zip,
            zip_bytes,
            restore_secret_key=restore_secret_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"恢复快照失败: {exc}")


@router.post("/system/snapshot/restore-remote", dependencies=[Depends(security.require_web_auth)])
async def restore_snapshot_remote_endpoint(body: SnapshotRestoreRemoteRequest) -> dict:
    try:
        return await snapshot.restore_from_remote_snapshot(
            body.node_id,
            body.path,
            restore_secret_key=body.restore_secret_key,
        )
    except (ValueError, KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"从远程快照恢复失败: {exc}")
