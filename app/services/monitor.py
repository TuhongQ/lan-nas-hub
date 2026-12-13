"""Node health checking, latency/capacity monitoring, and background loop."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from app import config, db
from app.services import storage


async def _measure_tcp_latency(host: str, port: int, timeout: float = 4.0) -> float:
    start = time.perf_counter()
    conn = asyncio.open_connection(host, port)
    _, writer = await asyncio.wait_for(conn, timeout=timeout)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    writer.close()
    try:
        await writer.wait_closed()
    except Exception:
        pass
    return round(elapsed_ms, 1)


async def probe_node_dict(node: dict[str, Any]) -> dict[str, Any]:
    """Check reachability and capacity for a node dict (saved or unsaved)."""
    proto = node["protocol"]
    latency_ms: Optional[float] = None

    try:
        if proto == "smb":
            host = (node.get("host") or "").strip()
            port = int(node.get("port") or 445)
            latency_ms = await _measure_tcp_latency(host, port, timeout=4.0)
        elif proto == "webdav":
            host = (node.get("host") or "").strip()
            port = int(node.get("port") or (443 if node.get("use_https") else 80))
            latency_ms = await _measure_tcp_latency(host, port, timeout=4.0)
        else:
            t0 = time.perf_counter()
            usage = await storage.get_disk_usage(node)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "status": "online",
                "latency_ms": latency_ms,
                "total_bytes": usage["total"],
                "used_bytes": usage["used"],
                "free_bytes": usage["free"],
                "error": "",
            }

        # For SMB/WebDAV: verify listing works first, then fetch disk usage best-effort
        mod, arg = storage._backend(node)  # noqa: SLF001
        await mod.list_dir(arg, "")

        total_b = None
        used_b = None
        free_b = None
        try:
            usage = await storage.get_disk_usage(node)
            total_b = usage["total"] or None
            used_b = usage["used"] if total_b else None
            free_b = usage["free"] if total_b else None
        except Exception:
            pass

        return {
            "status": "online",
            "latency_ms": latency_ms,
            "total_bytes": total_b,
            "used_bytes": used_b,
            "free_bytes": free_b,
            "error": "",
        }
    except asyncio.TimeoutError:
        return {
            "status": "offline",
            "latency_ms": None,
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
            "error": "连接超时",
        }
    except Exception as exc:
        return {
            "status": "offline" if latency_ms is None else "error",
            "latency_ms": latency_ms,
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
            "error": str(exc)[:300],
        }


async def check_node(node_id: str) -> Optional[dict[str, Any]]:
    node = db.get_node_with_secret(node_id)
    if not node:
        return None
    res = await probe_node_dict(node)
    db.update_node_status(
        node_id=node_id,
        status=res["status"],
        latency_ms=res["latency_ms"],
        total_bytes=res["total_bytes"],
        used_bytes=res["used_bytes"],
        free_bytes=res["free_bytes"],
        last_error=res["error"],
    )
    return db.get_node(node_id)


async def check_all_nodes() -> list[dict[str, Any]]:
    nodes = db.list_nodes()
    if not nodes:
        return []
    await asyncio.gather(*(check_node(n["id"]) for n in nodes), return_exceptions=True)
    db.prune_old_metrics(days=30)
    return db.list_nodes()


async def monitor_loop() -> None:
    """Periodic background health monitor."""
    await asyncio.sleep(2)
    while True:
        try:
            await check_all_nodes()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(config.MONITOR_INTERVAL_SECONDS)
