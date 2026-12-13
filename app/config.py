"""Application configuration."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("NAS_HUB_DATA_DIR", str(BASE_DIR / "data"))).resolve()
DB_PATH = DATA_DIR / "nas_hub.db"
KEY_PATH = DATA_DIR / ".secret.key"
STATIC_DIR = BASE_DIR / "static"

FNOS_MOUNT_ROOT = Path(os.getenv("NAS_HUB_MOUNT_ROOT", "/mnt/fnos"))

HOST = os.getenv("NAS_HUB_HOST", "0.0.0.0")
PORT = int(os.getenv("NAS_HUB_PORT", "8765"))

MONITOR_INTERVAL_SECONDS = int(os.getenv("NAS_HUB_MONITOR_INTERVAL", "300"))
SCHEDULER_INTERVAL_SECONDS = int(os.getenv("NAS_HUB_SCHEDULER_INTERVAL", "30"))
TRASH_DIR_NAME = ".nas-hub-trash"
