"""Cross-platform LAN IP detection, NAS discovery scanner, and mount command generator."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import socket
import subprocess
from typing import Any, Optional


_SCAN_PORTS = [445, 5666, 5000, 5001, 8080, 5005, 5006, 80, 443]


def _is_rfc1918(ip_str: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(ip_str)
        return ip.is_private and not ip.is_loopback and not ip.is_link_local
    except ValueError:
        return False


_IGNORED_IFACE_PREFIXES = ("lo", "docker", "br-", "veth", "virbr", "cni", "flannel", "kube")


def get_lan_ips() -> list[str]:
    """Return non-loopback IPv4 addresses on the host, prioritizing primary outbound LAN IP."""
    ips: list[str] = []
    outbound_ips: list[str] = []

    def _add(ip_val: str, is_outbound: bool = False) -> None:
        ip_val = ip_val.strip()
        if not ip_val or ip_val.startswith("127.") or ip_val.startswith("169.254."):
            return
        try:
            ipaddress.IPv4Address(ip_val)
        except ValueError:
            return
        if is_outbound and ip_val not in outbound_ips:
            outbound_ips.append(ip_val)
        if ip_val not in ips:
            ips.append(ip_val)

    # 1. UDP connect trick finds primary outbound LAN IP
    for target in ("192.168.1.1", "10.0.0.1", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 80))
                _add(s.getsockname()[0], is_outbound=True)
        except OSError:
            pass

    # 2. POSIX `ip -4 addr`, skipping Docker/virtual bridge interfaces
    if os.name == "posix":
        try:
            proc = subprocess.run(
                ["ip", "-4", "-o", "addr", "show"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            for line in proc.stdout.splitlines():
                m = re.match(r"^\d+:\s+([^\s]+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/", line.strip())
                if not m:
                    continue
                iface, ip_str = m.group(1), m.group(2)
                if iface.startswith(_IGNORED_IFACE_PREFIXES):
                    continue
                _add(ip_str)
        except Exception:
            pass

    # 3. Hostname resolution fallback
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _add(info[4][0])
    except OSError:
        pass

    ips.sort(key=lambda x: (x not in outbound_ips, not _is_rfc1918(x), x))
    return ips


async def _probe_port(ip: str, port: int, timeout: float = 0.45) -> bool:
    try:
        conn = asyncio.open_connection(ip, port)
        reader, writer = await asyncio.wait_for(conn, timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True
    except Exception:
        return False


def _infer_hints(open_ports: list[int]) -> tuple[str, list[str]]:
    hints: list[str] = []
    brand = "generic"
    p = set(open_ports)
    if 5666 in p:
        brand = "fnos"
        hints.append("飞牛 fnOS")
    if 5000 in p or 5001 in p:
        if brand == "generic":
            brand = "synology"
        hints.append("群晖 Synology DSM")
    if 8080 in p and brand == "generic":
        brand = "qnap"
        hints.append("威联通 QNAP / NAS Web")
    if 5005 in p or 5006 in p:
        hints.append("WebDAV")
    if 445 in p:
        hints.append("SMB 文件共享")
    if (80 in p or 443 in p) and not hints:
        hints.append("Web 管理界面")
    return brand, hints


async def scan_lan(subnet_prefix: Optional[str] = None) -> dict[str, Any]:
    """Scan a /24 subnet concurrently for NAS & SMB/WebDAV hosts."""
    prefix = (subnet_prefix or "").strip().rstrip(".")
    if not prefix:
        lan_ips = get_lan_ips()
        if not lan_ips:
            return {"subnet": "", "devices": []}
        parts = lan_ips[0].split(".")
        prefix = ".".join(parts[:3])

    if not re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", prefix):
        raise ValueError("网段格式无效，应如 192.168.1")

    sem = asyncio.Semaphore(64)

    async def _scan_host(ip: str) -> Optional[dict[str, Any]]:
        async with sem:
            tasks = [_probe_port(ip, port) for port in _SCAN_PORTS]
            results = await asyncio.gather(*tasks)
            open_ports = [port for port, ok in zip(_SCAN_PORTS, results) if ok]
            if not open_ports:
                return None
            hostname = ""
            try:
                res = await asyncio.wait_for(asyncio.to_thread(socket.gethostbyaddr, ip), timeout=0.6)
                hostname = res[0]
            except Exception:
                pass
            brand, hints = _infer_hints(open_ports)
            return {
                "ip": ip,
                "hostname": hostname,
                "open_ports": open_ports,
                "nas_brand": brand,
                "hints": hints,
                "has_smb": 445 in open_ports,
                "has_webdav": 5005 in open_ports or 5006 in open_ports,
            }

    hosts = [f"{prefix}.{i}" for i in range(1, 255)]
    scanned = await asyncio.gather(*(_scan_host(h) for h in hosts))
    devices = [d for d in scanned if d is not None]
    devices.sort(key=lambda d: int(d["ip"].split(".")[-1]))
    return {"subnet": f"{prefix}.0/24", "devices": devices}


def generate_mount_commands(node: dict[str, Any]) -> dict[str, str]:
    """Generate copy-ready OS mount commands for SMB or WebDAV nodes."""
    proto = node.get("protocol", "")
    host = (node.get("host") or "").strip()
    share = (node.get("share_or_path") or "").strip().strip("/\\")
    user = (node.get("username") or "").strip()

    if proto == "smb":
        win_unc = f"\\\\{host}\\{share.replace('/', '\\')}" if share else f"\\\\{host}"
        smb_url_path = f"/{share.replace(chr(92), '/')}" if share else ""
        user_opt_win = f" /user:{user} *" if user else ""
        user_opt_linux = f"username={user}," if user else "guest,"
        mac_auth = f"{user}@" if user else ""
        if share:
            return {
                "windows": f'net use Z: "{win_unc}"{user_opt_win} /persistent:yes',
                "windows_explorer": win_unc,
                "macos": f"open smb://{mac_auth}{host}{smb_url_path}",
                "linux": f"sudo mount -t cifs //{host}{smb_url_path} /mnt/nas -o {user_opt_linux}iocharset=utf8",
            }
        return {
            "windows_explorer": win_unc,
            "macos": f"open smb://{mac_auth}{host}",
            "linux": f"smbclient -L //{host} -U {user or 'guest'}",
        }

    if proto == "webdav":
        scheme = "https" if node.get("use_https") else "http"
        port = int(node.get("port") or 0)
        port_part = f":{port}" if port else ""
        path_part = f"/{share}" if share else ""
        url = f"{scheme}://{host}{port_part}{path_part}"
        return {
            "windows": f'net use Z: "{url}"',
            "macos": f"Finder -> 前往 -> 连接服务器 -> {url}",
            "linux": f"sudo mount -t davfs {url} /mnt/webdav",
        }

    return {
        "local": node.get("share_or_path", ""),
    }
