"""Unified storage facade across local, SMB, and WebDAV nodes + cross-node transfer & AI permissions."""

from __future__ import annotations

from typing import Any, AsyncIterator, Literal, Optional

from app import db
from app.security import normalize_rel_path
from app.services import storage_local, storage_smb, storage_webdav


def get_node_or_raise(node_id: str) -> dict[str, Any]:
    node = db.get_node_with_secret(node_id)
    if not node:
        raise KeyError(f"存储节点不存在: {node_id}")
    return node


def check_ai_permission(node: dict[str, Any], action: Literal["read", "write", "delete"]) -> bool:
    """Enforce per-node AI access policy.

    Returns True when delete must use soft_trash.
    Raises PermissionError when action is disallowed.
    """
    level = node.get("ai_access", "full")
    if level == "disabled":
        raise PermissionError(f"节点「{node['name']}」已禁止 AI 访问")
    if level == "read_only" and action in ("write", "delete"):
        raise PermissionError(f"节点「{node['name']}」仅允许 AI 只读访问")
    if level == "safe_trash" and action == "delete":
        return True
    return False


def _backend(node: dict[str, Any]):
    proto = node["protocol"]
    if proto == "local":
        return storage_local, node["share_or_path"]
    if proto == "smb":
        return storage_smb, node
    if proto == "webdav":
        return storage_webdav, node
    raise ValueError(f"不支持的存储协议: {proto}")


async def get_disk_usage(node: dict[str, Any]) -> dict[str, int]:
    mod, arg = _backend(node)
    return await mod.get_disk_usage(arg)


async def list_dir(node_id: str, rel_path: str = "") -> list[dict[str, Any]]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    return await mod.list_dir(arg, rel_path)


async def stat_item(node_id: str, rel_path: str) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    return await mod.stat_item(arg, rel_path)


async def create_dir(node_id: str, rel_path: str) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    return await mod.create_dir(arg, rel_path)


async def read_text(node_id: str, rel_path: str, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    return await mod.read_text(arg, rel_path, max_bytes=max_bytes)


async def write_text(node_id: str, rel_path: str, content: str, append: bool = False) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    return await mod.write_text(arg, rel_path, content, append=append)


async def rename_item(node_id: str, rel_path: str, new_name: str) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    return await mod.rename_item(arg, rel_path, new_name)


async def delete_item(
    node_id: str,
    rel_path: str,
    soft_trash: bool = False,
    deleted_by: str = "web",
) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    res = await mod.delete_item(arg, rel_path, soft_trash=soft_trash)
    if res.get("soft_trash"):
        trash_rec = db.add_trash_item(
            node_id=node_id,
            original_path=res["original_path"],
            trash_path=res["trash_path"],
            is_dir=bool(res["is_dir"]),
            size=int(res["size"]),
            deleted_by=deleted_by,
        )
        res["trash_id"] = trash_rec["id"]
    return res


async def restore_trash(trash_id: str) -> dict[str, Any]:
    rec = db.get_trash_item(trash_id)
    if not rec:
        raise KeyError("回收站记录不存在")
    node = get_node_or_raise(rec["node_id"])
    mod, arg = _backend(node)
    restored = await mod.restore_trash_item(arg, rec["trash_path"], rec["original_path"])
    db.delete_trash_record(trash_id)
    return restored


async def purge_trash(trash_id: str) -> None:
    rec = db.get_trash_item(trash_id)
    if not rec:
        return
    node = get_node_or_raise(rec["node_id"])
    mod, arg = _backend(node)
    await mod.purge_trash_item(arg, rec["trash_path"])
    db.delete_trash_record(trash_id)


async def write_stream(node_id: str, rel_path: str, stream: AsyncIterator[bytes]) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    return await mod.write_stream(arg, rel_path, stream)


async def read_stream(
    node_id: str, rel_path: str, start: int = 0, end: Optional[int] = None
) -> AsyncIterator[bytes]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    async for chunk in mod.read_stream(arg, rel_path, start=start, end=end):
        yield chunk


async def _cross_copy_recursive(
    src_node: dict[str, Any],
    src_rel: str,
    dst_node: dict[str, Any],
    dst_rel: str,
) -> dict[str, Any]:
    src_mod, src_arg = _backend(src_node)
    dst_mod, dst_arg = _backend(dst_node)
    info = await src_mod.stat_item(src_arg, src_rel)
    if not info["is_dir"]:
        return await dst_mod.write_stream(dst_arg, dst_rel, src_mod.read_stream(src_arg, src_rel))
    await dst_mod.create_dir(dst_arg, dst_rel)
    children = await src_mod.list_dir(src_arg, src_rel)
    for child in children:
        child_dst = f"{normalize_rel_path(dst_rel)}/{child['name']}".strip("/")
        await _cross_copy_recursive(src_node, child["path"], dst_node, child_dst)
    return await dst_mod.stat_item(dst_arg, dst_rel)


async def transfer_path(
    source_node_id: str,
    source_path: str,
    target_node_id: str,
    target_path: str,
    operation: Literal["copy", "move"] = "copy",
) -> dict[str, Any]:
    src_norm = normalize_rel_path(source_path)
    dst_norm = normalize_rel_path(target_path)
    if not src_norm or not dst_norm:
        raise ValueError("源路径和目标路径均不能为空")

    src_node = get_node_or_raise(source_node_id)
    if source_node_id == target_node_id:
        mod, arg = _backend(src_node)
        if operation == "copy":
            return await mod.copy_item(arg, src_norm, dst_norm)
        return await mod.move_item(arg, src_norm, dst_norm)

    dst_node = get_node_or_raise(target_node_id)
    result = await _cross_copy_recursive(src_node, src_norm, dst_node, dst_norm)
    if operation == "move":
        src_mod, src_arg = _backend(src_node)
        await src_mod.delete_item(src_arg, src_norm, soft_trash=False)
    return result


async def batch_move(
    node_id: str,
    operations: list[dict[str, str]],
    dry_run: bool = True,
) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0

    for op in operations:
        src = normalize_rel_path(op.get("source_path", ""))
        dst = normalize_rel_path(op.get("target_path", ""))
        if not src or not dst:
            failed += 1
            results.append({"source_path": src, "target_path": dst, "ok": False, "message": "路径不能为空"})
            continue
        try:
            await mod.stat_item(arg, src)
            if not dry_run:
                await mod.move_item(arg, src, dst)
            succeeded += 1
            results.append(
                {
                    "source_path": src,
                    "target_path": dst,
                    "ok": True,
                    "message": "预演通过" if dry_run else "已移动",
                }
            )
        except Exception as exc:
            failed += 1
            results.append({"source_path": src, "target_path": dst, "ok": False, "message": str(exc)})

    return {
        "node_id": node_id,
        "dry_run": dry_run,
        "total": len(operations),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


async def search_files(
    query: str,
    node_id: str = "",
    ext: str = "",
    min_size_bytes: int = 0,
    max_results: int = 150,
    for_ai: bool = False,
) -> list[dict[str, Any]]:
    nodes = [get_node_or_raise(node_id)] if node_id else [
        n for n in (db.get_node_with_secret(item["id"]) for item in db.list_nodes()) if n
    ]
    aggregated: list[dict[str, Any]] = []
    for node in nodes:
        if for_ai and node.get("ai_access") == "disabled":
            continue
        mod, arg = _backend(node)
        try:
            hits = await mod.search_files(
                arg,
                query=query,
                ext=ext,
                min_size_bytes=min_size_bytes,
                max_results=max_results,
            )
            for h in hits:
                h["node_id"] = node["id"]
                h["node_name"] = node["name"]
                aggregated.append(h)
        except Exception:
            continue
        if len(aggregated) >= max_results:
            break
    return aggregated[:max_results]


async def analyze_space(node_id: str, rel_path: str = "", top_n: int = 50) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    data = await mod.analyze_space(arg, rel_path=rel_path, top_n=top_n)
    data["node_id"] = node["id"]
    data["node_name"] = node["name"]
    return data


async def find_duplicates(
    node_id: str,
    rel_path: str = "",
    min_size_bytes: int = 1024,
    max_groups: int = 50,
) -> dict[str, Any]:
    node = get_node_or_raise(node_id)
    mod, arg = _backend(node)
    data = await mod.find_duplicates(
        arg,
        rel_path=rel_path,
        min_size_bytes=min_size_bytes,
        max_groups=max_groups,
    )
    data["node_id"] = node["id"]
    data["node_name"] = node["name"]
    return data
