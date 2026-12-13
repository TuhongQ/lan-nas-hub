"""Shared helpers across local, SMB, and WebDAV storage backends."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

from app import config

_CATEGORY_EXTENSIONS: dict[str, set[str]] = {
    "视频": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".m2ts", ".rmvb", ".iso"},
    "图片": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic", ".raw", ".cr2", ".nef", ".tiff"},
    "音频": {".mp3", ".flac", ".wav", ".aac", ".ogg", ".m4a", ".wma", ".ape", ".alac"},
    "文档": {
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md",
        ".csv", ".json", ".xml", ".yaml", ".yml", ".log", ".ini", ".conf", ".py", ".js", ".ts", ".html", ".css",
    },
    "压缩包": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".tgz", ".zst"},
    "软件与镜像": {".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".apk", ".img", ".bin", ".ova", ".vmdk"},
}

ALL_CATEGORIES = ["视频", "图片", "音频", "文档", "压缩包", "软件与镜像", "其他"]


def classify_extension(name_or_ext: str) -> str:
    ext = Path(name_or_ext).suffix.lower() if "." in name_or_ext and not name_or_ext.startswith(".") else name_or_ext.lower()
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    for category, exts in _CATEGORY_EXTENSIONS.items():
        if ext in exts:
            return category
    return "其他"


def guess_mime(filename: str) -> str:
    mime, _ = mimetypes.guess_type(filename)
    if mime:
        return mime
    ext = Path(filename).suffix.lower()
    if ext in {".md", ".log", ".yml", ".yaml", ".ini", ".conf", ".env", ".toml", ".ts", ".jsx", ".tsx", ".vue"}:
        return "text/plain"
    if ext == ".mkv":
        return "video/x-matroska"
    return "application/octet-stream"


def is_trash_rel_path(rel_path: str) -> bool:
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    return config.TRASH_DIR_NAME in parts


def init_category_buckets() -> dict[str, dict[str, int]]:
    return {cat: {"count": 0, "bytes": 0} for cat in ALL_CATEGORIES}


def add_to_category(buckets: dict[str, dict[str, int]], filename: str, size: int) -> None:
    cat = classify_extension(filename)
    buckets[cat]["count"] += 1
    buckets[cat]["bytes"] += max(0, int(size))


def format_categories(buckets: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
    items = [
        {"category": cat, "count": data["count"], "bytes": data["bytes"]}
        for cat, data in buckets.items()
        if data["count"] > 0 or data["bytes"] > 0
    ]
    items.sort(key=lambda x: x["bytes"], reverse=True)
    return items
