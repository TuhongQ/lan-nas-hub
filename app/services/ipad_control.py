"""Remote control service for the jailbroken M1 iPad Pro (PickatekiiPad) via LAN NAS Hub MCP."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import time
from typing import Any

import httpx

from app import config as app_config

SSH_DIR = app_config.DATA_DIR / ".ipad_ssh"
SSH_KEY = SSH_DIR / "id_ed25519"
SSH_KNOWN_HOSTS = SSH_DIR / "known_hosts"
DEVICE_MAP_PATH = app_config.DATA_DIR / "device-map.json"

SERVICES = {
    "llama": {
        "plist": "/var/jb/Library/LaunchDaemons/com.tuhome.m1-llama.plist",
        "log": "/var/jb/var/mobile/m1-worker/logs/llama.err.log",
        "port": 11434,
    },
    "whisper": {
        "plist": "/var/jb/Library/LaunchDaemons/com.tuhome.m1-whisper.plist",
        "log": "/var/jb/var/mobile/m1-worker/logs/whisper.err.log",
        "port": 11435,
    },
    "health": {
        "plist": "/var/jb/Library/LaunchDaemons/com.tuhome.m1-health.plist",
        "log": "/var/jb/var/mobile/m1-worker/logs/health.err.log",
        "port": 11436,
    },
    "picoclaw": {
        "plist": "/var/jb/Library/LaunchDaemons/com.picoclaw.launcher.plist",
        "log": "/var/jb/var/mobile/.picoclaw/logs/gateway.log",
        "port": 18800,
    },
    "chargelimiter": {
        "plist": "/var/jb/Library/LaunchDaemons/chaoge.ChargeLimiter.plist",
        "log": "/var/root/aldente.conf",
        "port": 0,
    },
}

_DENY_PATTERNS = [
    re.compile(r"\brm\s+-[rf]{1,2}\s+/(\s|$|\*)"),
    re.compile(r"\bmkfs\b|\bdd\s+if=|\bnvram\b|\bshutdown\b|\bhalt\b"),
]


def _read_device_map() -> dict[str, Any]:
    if not DEVICE_MAP_PATH.exists():
        return {"updated_at": "", "devices": {}}
    try:
        d = json.loads(DEVICE_MAP_PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("devices", {})
            return d
    except Exception:
        pass
    return {"updated_at": "", "devices": {}}


def get_ipad_target() -> tuple[str, int, dict[str, Any]]:
    data = _read_device_map()
    info = data.get("devices", {}).get("ipad") or {}
    ip = str(info.get("ip") or "192.168.1.130").strip()
    port = int(info.get("port") or 22)
    return ip, port, info


async def ipad_status() -> dict[str, Any]:
    ip, port, info = get_ipad_target()
    res: dict[str, Any] = {
        "ip": ip,
        "ssh_port": port,
        "mapped_info": info,
        "online": False,
    }
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get(f"http://{ip}:11436/api/status")
            r.raise_for_status()
            res["online"] = True
            res["status"] = r.json()
    except Exception as exc:
        res["error"] = str(exc)
    return res


def ipad_set_ip(ip: str, port: int = 22) -> dict[str, Any]:
    ip_str = ip.strip()
    ipaddress.ip_address(ip_str)
    if not (1 <= port <= 65535):
        raise ValueError("port must be 1-65535")
    data = _read_device_map()
    devices = data.setdefault("devices", {})
    prev = devices.get("ipad") if isinstance(devices.get("ipad"), dict) else {}
    ts_str = time.strftime("%Y-%m-%d %H:%M:%S")
    entry = {
        **prev,
        "hostname": prev.get("hostname") or "PickatekiiPad",
        "ip": ip_str,
        "port": port,
        "users": prev.get("users") or ["mobile", "root"],
        "updated_at": ts_str,
        "services": {
            "llm": f"http://{ip_str}:11434/",
            "whisper": f"http://{ip_str}:11435/",
            "health": f"http://{ip_str}:11436/",
            "picoclaw": f"http://{ip_str}:18800/",
        },
    }
    devices["ipad"] = entry
    data["updated_at"] = ts_str
    DEVICE_MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEVICE_MAP_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "ipad": entry}


async def ipad_exec(command: str, as_root: bool = False, timeout: int = 30) -> dict[str, Any]:
    cmd_text = command.strip()
    if not cmd_text:
        return {"ok": False, "error": "empty command"}
    for pat in _DENY_PATTERNS:
        if pat.search(cmd_text):
            return {"ok": False, "error": "blocked by safety guard"}
    if not SSH_KEY.exists():
        return {"ok": False, "error": f"SSH key not found at {SSH_KEY}"}

    ip, port, _ = get_ipad_target()
    user = "root" if as_root else "mobile"
    timeout = max(3, min(int(timeout), 180))

    wrapped = (
        "export PATH=/var/jb/usr/local/bin:/var/jb/usr/bin:/var/jb/bin:/usr/bin:/bin:/sbin:$PATH "
        "LC_CTYPE=UTF-8; " + cmd_text
    )
    ssh_cmd = [
        "ssh",
        "-i", str(SSH_KEY),
        "-p", str(port),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=8",
        "-o", f"UserKnownHostsFile={SSH_KNOWN_HOSTS}",
        "-o", "HostKeyAlias=ipad-m1",
        "-o", "StrictHostKeyChecking=yes",
        f"{user}@{ip}",
        wrapped,
    ]
    proc = await asyncio.create_subprocess_exec(
        *ssh_cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        return {"ok": False, "ip": ip, "user": user, "error": f"command timed out after {timeout}s"}

    return {
        "ok": proc.returncode == 0,
        "ip": ip,
        "user": user,
        "exit_code": proc.returncode,
        "stdout": stdout_b.decode("utf-8", errors="replace")[:16000],
        "stderr": stderr_b.decode("utf-8", errors="replace")[:4000],
    }


async def ipad_service(service: str, action: str = "status", log_lines: int = 40) -> dict[str, Any]:
    svc = service.strip().lower()
    act = action.strip().lower()
    if svc not in SERVICES:
        return {"ok": False, "error": f"unknown service '{svc}', supported: {sorted(SERVICES.keys())}"}
    meta = SERVICES[svc]
    plist = meta["plist"]

    if act == "status":
        st = await ipad_status()
        return {"ok": st.get("online", False), "service": svc, "ip": st.get("ip"), "status": st.get("status")}
    if act == "logs":
        n = max(5, min(int(log_lines), 200))
        return await ipad_exec(f"tail -n {n} {meta['log']}", as_root=(svc == "chargelimiter"), timeout=15)
    if act == "stop":
        return await ipad_exec(f"launchctl unload {plist}", as_root=True, timeout=20)
    if act == "start":
        return await ipad_exec(f"launchctl load -w {plist}", as_root=True, timeout=25)
    if act == "restart":
        return await ipad_exec(
            f"launchctl unload {plist} 2>/dev/null || true; sleep 1; launchctl load -w {plist}",
            as_root=True,
            timeout=30,
        )
    return {"ok": False, "error": f"unknown action '{act}', supported: status, start, stop, restart, logs"}


async def ipad_chat(prompt: str, system: str = "", max_tokens: int = 512) -> dict[str, Any]:
    ip, _, _ = get_ipad_target()
    messages = []
    if system.strip():
        messages.append({"role": "system", "content": system.strip()})
    messages.append({"role": "user", "content": prompt})
    payload = {
        "model": "qwen3.5-9b-max",
        "messages": messages,
        "max_tokens": max(32, min(int(max_tokens), 4096)),
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        r = await client.post(f"http://{ip}:11434/v1/chat/completions", json=payload)
        r.raise_for_status()
        d = r.json()
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    return {
        "ok": True,
        "ip": ip,
        "model": d.get("model", "qwen3.5-9b-max"),
        "reply": msg.get("content", ""),
        "usage": d.get("usage", {}),
    }
