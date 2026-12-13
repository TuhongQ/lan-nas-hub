"""TV & media player read-only WebDAV gateway configuration, mount resolution, and filtering."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import mimetypes
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Optional

from app import config, db, security
from app.services import storage

_SETTING_KEY = "tv_webdav_config"

_SYSTEM_EXACT_NAMES = {
    "$recycle.bin",
    ".ds_store",
    ".fseventsd",
    ".spotlight-v100",
    ".trashes",
    ".gl_nas_sys_dir",
    "#recycle",
    "@eadir",
    "thumbs.db",
    "desktop.ini",
    "system volume information",
    config.TRASH_DIR_NAME.lower(),
}

_MEDIA_EXTS = {
    # Video
    ".mp4", ".mkv", ".avi", ".mov", ".m4v", ".ts", ".m2ts", ".iso", ".rmvb",
    ".wmv", ".flv", ".webm", ".mpg", ".mpeg", ".vob",
    # Audio
    ".mp3", ".flac", ".wav", ".ape", ".aac", ".m4a", ".ogg", ".opus", ".alac",
    ".wma", ".dsf", ".dff",
    # Subtitles & artwork / metadata
    ".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".lrc", ".nfo",
    ".jpg", ".jpeg", ".png", ".webp",
}

_MEDIA_DIR_KEYWORDS = (
    "movie", "movies", "film", "films", "video", "videos", "media", "emby",
    "plex", "jellyfin", "music", "audio", "tv", "series", "anime", "mv",
    "电影", "视频", "源视频", "音乐", "影音", "剧集", "动漫", "纪录片", "演唱会",
)

_CJK_MEDIA_KEYWORDS = ("电影", "视频", "源视频", "音乐", "影音", "剧集", "动漫", "纪录片", "演唱会")

_EXTRA_MIME_MAP = {
    ".mkv": "video/x-matroska",
    ".m4v": "video/x-m4v",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".rmvb": "application/vnd.rn-realmedia-vbr",
    ".flv": "video/x-flv",
    ".flac": "audio/flac",
    ".ape": "audio/x-ape",
    ".dsf": "audio/x-dsf",
    ".dff": "audio/x-dff",
    ".opus": "audio/opus",
    ".m4a": "audio/mp4",
    ".srt": "text/plain; charset=utf-8",
    ".ass": "text/plain; charset=utf-8",
    ".ssa": "text/plain; charset=utf-8",
    ".vtt": "text/vtt; charset=utf-8",
    ".lrc": "text/plain; charset=utf-8",
    ".nfo": "application/xml; charset=utf-8",
}

_CLIENTS_LOCK = threading.Lock()
_RECENT_CLIENTS: dict[str, dict[str, Any]] = {}


def guess_media_mime(filename: str, fallback: str = "") -> str:
    ext = Path(filename).suffix.lower()
    if ext in _EXTRA_MIME_MAP:
        return _EXTRA_MIME_MAP[ext]
    if fallback and fallback != "application/octet-stream":
        return fallback
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def _default_raw_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "mode": "all_nodes",
        "auth_enabled": False,
        "username": "tv",
        "password_enc": "",
        "hide_system_files": True,
        "media_only_filter": False,
        "shares": [],
    }


def _load_raw_config() -> dict[str, Any]:
    raw_str = db.get_setting(_SETTING_KEY)
    cfg = _default_raw_config()
    if raw_str:
        try:
            loaded = json.loads(raw_str)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    if cfg.get("mode") not in ("all_nodes", "custom"):
        cfg["mode"] = "all_nodes"
    if not isinstance(cfg.get("shares"), list):
        cfg["shares"] = []
    return cfg


def get_tv_config(include_secret: bool = False) -> dict[str, Any]:
    cfg = _load_raw_config()
    pwd_enc = str(cfg.pop("password_enc", "") or "")
    cfg["has_password"] = bool(pwd_enc)
    cfg["enabled"] = bool(cfg.get("enabled", True))
    cfg["auth_enabled"] = bool(cfg.get("auth_enabled", False))
    cfg["hide_system_files"] = bool(cfg.get("hide_system_files", True))
    cfg["media_only_filter"] = bool(cfg.get("media_only_filter", False))
    cfg["username"] = str(cfg.get("username") or "tv")
    if include_secret:
        cfg["password"] = security.decrypt_secret(pwd_enc)
    return cfg


def _sanitize_mount_name(name: str) -> str:
    cleaned = name.replace("/", "-").replace("\\", "-").strip()
    return cleaned or "Storage"


def save_tv_config(data: dict[str, Any]) -> dict[str, Any]:
    existing = _load_raw_config()
    pwd_enc = str(existing.get("password_enc") or "")
    if data.get("clear_password"):
        pwd_enc = ""
    elif data.get("password"):
        pwd_enc = security.encrypt_secret(str(data["password"]))

    shares_clean: list[dict[str, Any]] = []
    for item in data.get("shares") or []:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("node_id") or "").strip()
        if not node_id:
            continue
        shares_clean.append(
            {
                "id": str(item.get("id") or "").strip() or uuid.uuid4().hex[:10],
                "name": _sanitize_mount_name(str(item.get("name") or "")),
                "node_id": node_id,
                "sub_path": security.normalize_rel_path(str(item.get("sub_path") or "")),
                "enabled": bool(item.get("enabled", True)),
            }
        )

    payload = {
        "enabled": bool(data.get("enabled", True)),
        "mode": "custom" if data.get("mode") == "custom" else "all_nodes",
        "auth_enabled": bool(data.get("auth_enabled", False)),
        "username": (str(data.get("username") or "").strip() or "tv")[:80],
        "password_enc": pwd_enc,
        "hide_system_files": bool(data.get("hide_system_files", True)),
        "media_only_filter": bool(data.get("media_only_filter", False)),
        "shares": shares_clean,
    }
    db.set_setting(_SETTING_KEY, json.dumps(payload, ensure_ascii=False))
    return get_tv_config(include_secret=False)


def verify_dav_basic_auth(auth_header: str, cfg_with_secret: dict[str, Any]) -> bool:
    if not cfg_with_secret.get("auth_enabled"):
        return True
    if not auth_header or not auth_header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        provided_user, provided_pwd = decoded.split(":", 1)
    except Exception:
        return False
    expected_user = str(cfg_with_secret.get("username") or "tv")
    expected_pwd = str(cfg_with_secret.get("password") or "")
    return hmac.compare_digest(provided_user, expected_user) and hmac.compare_digest(provided_pwd, expected_pwd)


def _dedup_mount_names(mounts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    used: set[str] = set()
    res: list[dict[str, Any]] = []
    for m in mounts:
        base = _sanitize_mount_name(str(m.get("name") or "Storage"))
        name = base
        if name in used:
            idx = counts.get(base, 1) + 1
            while f"{base} ({idx})" in used:
                idx += 1
            counts[base] = idx
            name = f"{base} ({idx})"
        else:
            counts.setdefault(base, 1)
        used.add(name)
        res.append({**m, "name": name})
    return res


def resolve_mounts(cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    active_cfg = cfg if cfg is not None else get_tv_config(include_secret=False)
    nodes = db.list_nodes()
    node_map = {n["id"]: n for n in nodes}
    raw_mounts: list[dict[str, Any]] = []

    if active_cfg.get("mode") == "custom":
        for s in active_cfg.get("shares") or []:
            if not s.get("enabled", True):
                continue
            node = node_map.get(s.get("node_id"))
            if not node:
                continue
            raw_mounts.append(
                {
                    "id": s.get("id") or node["id"],
                    "name": s.get("name") or node["name"],
                    "node_id": node["id"],
                    "node_name": node["name"],
                    "protocol": node["protocol"],
                    "sub_path": security.normalize_rel_path(s.get("sub_path") or ""),
                }
            )
    else:
        for n in nodes:
            raw_mounts.append(
                {
                    "id": n["id"],
                    "name": n["name"],
                    "node_id": n["id"],
                    "node_name": n["name"],
                    "protocol": n["protocol"],
                    "sub_path": "",
                }
            )

    return _dedup_mount_names(raw_mounts)


def should_hide_entry(entry: dict[str, Any], cfg: dict[str, Any]) -> bool:
    name = str(entry.get("name") or "")
    low = name.lower()
    if cfg.get("hide_system_files", True):
        if low in _SYSTEM_EXACT_NAMES or name.startswith("._") or name.startswith("."):
            return True
    if cfg.get("media_only_filter", False) and not entry.get("is_dir"):
        ext = Path(name).suffix.lower()
        if ext not in _MEDIA_EXTS:
            return True
    return False


def _is_media_dir_name(name: str) -> bool:
    low = name.strip().lower()
    if not low:
        return False
    if low in _MEDIA_DIR_KEYWORDS:
        return True
    if any(kw in low for kw in _CJK_MEDIA_KEYWORDS):
        return True
    tokens = [t for t in re.split(r"[\s_\-]+", low) if t]
    return any(t in _MEDIA_DIR_KEYWORDS for t in tokens)


async def auto_detect_media_shares() -> list[dict[str, Any]]:
    nodes = db.list_nodes()
    hide_cfg = {"hide_system_files": True, "media_only_filter": False}

    async def _scan_node(node: dict[str, Any]) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        try:
            items = await asyncio.wait_for(storage.list_dir(node["id"], ""), timeout=6.0)
        except Exception:
            return found
        for entry in items:
            if not entry.get("is_dir"):
                continue
            if should_hide_entry(entry, hide_cfg):
                continue
            if _is_media_dir_name(entry["name"]):
                found.append(
                    {
                        "id": uuid.uuid4().hex[:10],
                        "name": f"{_sanitize_mount_name(node['name'])} - {entry['name']}",
                        "node_id": node["id"],
                        "node_name": node["name"],
                        "sub_path": security.normalize_rel_path(entry.get("path") or entry["name"]),
                        "enabled": True,
                    }
                )
        return found

    per_node = await asyncio.gather(*(_scan_node(n) for n in nodes))
    deduped: list[dict[str, Any]] = []
    seen_targets: set[tuple[str, str]] = set()
    for group in per_node:
        for item in group:
            key = (item["node_id"], item["sub_path"])
            if key in seen_targets:
                continue
            seen_targets.add(key)
            deduped.append(item)
    return _dedup_mount_names(deduped)


def record_tv_client(client_ip: str, user_agent: str, method: str, path: str) -> None:
    ip = db.normalize_client_ip(client_ip)
    ua = (user_agent or "").strip()[:120]
    key = f"{ip}|{ua[:60]}"
    now = db.utc_now_iso()
    with _CLIENTS_LOCK:
        entry = _RECENT_CLIENTS.get(key)
        if entry is None:
            if len(_RECENT_CLIENTS) >= 30:
                oldest_key = min(_RECENT_CLIENTS, key=lambda k: _RECENT_CLIENTS[k].get("last_seen_at", ""))
                _RECENT_CLIENTS.pop(oldest_key, None)
            _RECENT_CLIENTS[key] = {
                "client_ip": ip,
                "network_zone": db.classify_network_zone(ip),
                "user_agent": ua or "WebDAV Player",
                "last_method": method,
                "last_path": path[:200],
                "hit_count": 1,
                "last_seen_at": now,
            }
        else:
            entry["network_zone"] = db.classify_network_zone(ip)
            if ua:
                entry["user_agent"] = ua
            entry["last_method"] = method
            entry["last_path"] = path[:200]
            entry["hit_count"] = int(entry.get("hit_count", 0)) + 1
            entry["last_seen_at"] = now


def list_recent_tv_clients() -> list[dict[str, Any]]:
    with _CLIENTS_LOCK:
        items = [dict(v) for v in _RECENT_CLIENTS.values()]
    items.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
    return items
