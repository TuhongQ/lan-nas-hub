"""Tests for System Snapshot & Off-Site Disaster Recovery."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import config, db, security
from app.main import app
from app.services import memory, snapshot


@pytest.fixture()
def isolated_snapshot_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    remote_dir = tmp_path / "remote_nas"
    remote_dir.mkdir(parents=True)

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "nas_hub.db")
    monkeypatch.setattr(config, "KEY_PATH", data_dir / ".secret.key")
    monkeypatch.setattr(config, "FNOS_MOUNT_ROOT", tmp_path / "mnt_empty")

    db.init_db()
    remote_node = db.create_node(
        {
            "name": "模拟小米NAS",
            "protocol": "local",
            "nas_brand": "xiaomi",
            "share_or_path": str(remote_dir),
            "ai_access": "full",
        }
    )
    return {"data_dir": data_dir, "remote_dir": remote_dir, "remote_node": remote_node}


def test_snapshot_download_validate_and_full_disaster_restore(isolated_snapshot_env):
    client = TestClient(app)

    # Seed encrypted credential, unified memory, and activity
    nas_node = db.create_node(
        {
            "name": "测试群晖",
            "protocol": "smb",
            "nas_brand": "synology",
            "host": "192.168.100.110",
            "port": 445,
            "username": "admin",
            "password": "SuperSecretNasPassword!2026",
            "ai_access": "full",
        }
    )
    memory.save_memory(
        title="重要家庭拓扑",
        content="飞牛负责中枢，小米负责归档",
        category="decision",
        source_ai="antigravity",
        device_name="TUHOME",
        pinned=True,
    )
    memory.log_activity(
        title="完成迁移",
        summary="全部测试数据就绪",
        source_ai="antigravity",
        device_name="TUHOME",
    )

    # 1. Download snapshot WITH secret key
    resp = client.get("/api/system/snapshot/download?include_secret_key=true")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert "lan-nas-hub-snapshot-" in resp.headers["content-disposition"]
    zip_bytes = resp.content

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "nas_hub.db", ".secret.key"}.issubset(names)
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["format"] == "lan-nas-hub-snapshot"
        assert manifest["stats"]["nodes"] == 2
        assert manifest["stats"]["memories"] >= 1
        assert manifest["stats"]["activities"] >= 1

    # 2. Download snapshot WITHOUT secret key
    resp_nokey = client.get("/api/system/snapshot/download?include_secret_key=false")
    assert resp_nokey.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp_nokey.content), "r") as zf:
        assert ".secret.key" not in zf.namelist()

    # 3. Simulate total fnOS crash (wipe DB + rotate .secret.key to a brand new random key)
    config.DB_PATH.unlink(missing_ok=True)
    for suf in ("-wal", "-shm"):
        Path(f"{config.DB_PATH}{suf}").unlink(missing_ok=True)
    config.KEY_PATH.unlink(missing_ok=True)
    db.init_db()
    security._ensure_fernet()
    assert len(db.list_nodes()) == 0
    assert len(memory.list_memories()) == 0

    # 4. Upload snapshot to restore DB AND original .secret.key
    restore_resp = client.post(
        "/api/system/snapshot/restore",
        files={"file": ("backup.zip", zip_bytes, "application/zip")},
        data={"restore_secret_key": "true"},
    )
    assert restore_resp.status_code == 200, restore_resp.text
    r_data = restore_resp.json()
    assert r_data["ok"] is True
    assert r_data["restored_secret_key"] is True
    assert r_data["pre_restore_backup"].startswith("pre-restore-")
    assert (isolated_snapshot_env["data_dir"] / "pre_restore_backups" / r_data["pre_restore_backup"]).exists()

    # 5. Encrypted NAS password & memories & activities are completely intact
    restored_node = db.get_node_with_secret(nas_node["id"])
    assert restored_node is not None
    assert restored_node["password"] == "SuperSecretNasPassword!2026"
    assert any(m["title"] == "重要家庭拓扑" for m in memory.list_memories())
    assert any(a["title"] == "完成迁移" for a in memory.list_activities())


def test_snapshot_rejects_corrupted_or_tampered_archives(isolated_snapshot_env):
    client = TestClient(app)

    # Not a zip
    r1 = client.post(
        "/api/system/snapshot/restore",
        files={"file": ("bad.zip", b"not-a-zip-at-all", "application/zip")},
        data={"restore_secret_key": "true"},
    )
    assert r1.status_code == 400

    # Valid zip structure, tampered nas_hub.db (SHA-256 mismatch)
    good_bytes, _, _ = snapshot.build_snapshot_zip(include_secret_key=True)
    tampered_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(good_bytes), "r") as zin, zipfile.ZipFile(tampered_buf, "w") as zout:
        for item in zin.infolist():
            if item.filename == "nas_hub.db":
                zout.writestr("nas_hub.db", b"corrupted-sqlite-payload")
            else:
                zout.writestr(item.filename, zin.read(item.filename))

    r2 = client.post(
        "/api/system/snapshot/restore",
        files={"file": ("tampered.zip", tampered_buf.getvalue(), "application/zip")},
        data={"restore_secret_key": "true"},
    )
    assert r2.status_code == 400
    assert "SHA-256" in r2.json()["detail"]

    # Path traversal inside zip rejected
    traversal_buf = io.BytesIO()
    with zipfile.ZipFile(traversal_buf, "w") as zt:
        zt.writestr("../../evil.txt", "oops")
    r3 = client.post(
        "/api/system/snapshot/restore",
        files={"file": ("evil.zip", traversal_buf.getvalue(), "application/zip")},
        data={"restore_secret_key": "true"},
    )
    assert r3.status_code == 400

    # Live DB remained untouched
    assert len(db.list_nodes()) == 1


def test_snapshot_remote_push_rotation_and_remote_restore(isolated_snapshot_env):
    client = TestClient(app)
    remote_node = isolated_snapshot_env["remote_node"]
    remote_dir = isolated_snapshot_env["remote_dir"]

    # 1. Invalid daily format rejected
    bad_cfg = client.put(
        "/api/system/snapshot/config",
        json={"enabled": True, "target_node_id": remote_node["id"], "schedule_type": "daily", "schedule_value": "99:99"},
    )
    assert bad_cfg.status_code == 400

    # 2. Save valid config with keep_count=2
    cfg_resp = client.put(
        "/api/system/snapshot/config",
        json={
            "enabled": True,
            "target_node_id": remote_node["id"],
            "target_path": "LAN-NAS-Hub-Snapshots",
            "schedule_type": "daily",
            "schedule_value": "03:30",
            "keep_count": 2,
            "include_secret_key": True,
        },
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["config"]["keep_count"] == 2

    # 3. Push 3 snapshots with slight spacing so names sort monotonically -> rotation keeps newest 2
    pushed_files: list[str] = []
    for idx in range(3):
        memory.save_memory(title=f"快照版本-{idx}", content=f"content-{idx}", source_ai="pytest")
        time.sleep(0.02)
        p = client.post("/api/system/snapshot/push")
        assert p.status_code == 200, p.text
        pushed_files.append(p.json()["filename"])

    snap_folder = remote_dir / "LAN-NAS-Hub-Snapshots"
    files_on_nas = sorted(p.name for p in snap_folder.glob("lan-nas-hub-snapshot-*.zip"))
    assert len(files_on_nas) == 2
    assert files_on_nas == sorted(pushed_files[-2:])

    # 4. Config endpoint lists remote snapshots
    get_cfg = client.get("/api/system/snapshot/config")
    assert get_cfg.status_code == 200
    body = get_cfg.json()
    assert body["config"]["last_status"] == "success"
    assert len(body["remote_snapshots"]) == 2
    latest_remote = body["remote_snapshots"][0]

    # 5. Mutate DB after snapshot, then restore directly from remote NAS snapshot
    memory.save_memory(title="快照之后才新增的记忆", content="should disappear after restore", source_ai="pytest")
    assert any(m["title"] == "快照之后才新增的记忆" for m in memory.list_memories())

    rr = client.post(
        "/api/system/snapshot/restore-remote",
        json={"node_id": remote_node["id"], "path": latest_remote["path"], "restore_secret_key": True},
    )
    assert rr.status_code == 200, rr.text
    assert rr.json()["ok"] is True
    titles = {m["title"] for m in memory.list_memories()}
    assert "快照版本-2" in titles
    assert "快照之后才新增的记忆" not in titles


def test_is_snapshot_due_schedules():
    tz = timezone(timedelta(hours=8))
    now_local = datetime(2026, 12, 15, 4, 0, 0, tzinfo=tz)
    now_utc = now_local.astimezone(timezone.utc)

    # Disabled -> False
    assert not snapshot.is_snapshot_due({"enabled": False, "target_node_id": "n1"}, now_utc, now_local)
    # Manual -> False
    assert not snapshot.is_snapshot_due(
        {"enabled": True, "target_node_id": "n1", "schedule_type": "manual"}, now_utc, now_local
    )
    # Daily 03:30 never run -> True
    assert snapshot.is_snapshot_due(
        {"enabled": True, "target_node_id": "n1", "schedule_type": "daily", "schedule_value": "03:30", "last_run_at": None},
        now_utc,
        now_local,
    )
    # Daily 03:30 already ran today at 03:31 -> False
    ran_today = datetime(2026, 12, 15, 3, 31, 0, tzinfo=tz).astimezone(timezone.utc).isoformat()
    assert not snapshot.is_snapshot_due(
        {"enabled": True, "target_node_id": "n1", "schedule_type": "daily", "schedule_value": "03:30", "last_run_at": ran_today},
        now_utc,
        now_local,
    )
    # Daily 03:30 last ran yesterday -> True
    ran_yest = datetime(2026, 12, 14, 3, 31, 0, tzinfo=tz).astimezone(timezone.utc).isoformat()
    assert snapshot.is_snapshot_due(
        {"enabled": True, "target_node_id": "n1", "schedule_type": "daily", "schedule_value": "03:30", "last_run_at": ran_yest},
        now_utc,
        now_local,
    )
    # Interval 60 min: ran 30 min ago -> False; 90 min ago -> True
    ran_30m = (now_utc - timedelta(minutes=30)).isoformat()
    ran_90m = (now_utc - timedelta(minutes=90)).isoformat()
    assert not snapshot.is_snapshot_due(
        {"enabled": True, "target_node_id": "n1", "schedule_type": "interval", "schedule_value": "60", "last_run_at": ran_30m},
        now_utc,
        now_local,
    )
    assert snapshot.is_snapshot_due(
        {"enabled": True, "target_node_id": "n1", "schedule_type": "interval", "schedule_value": "60", "last_run_at": ran_90m},
        now_utc,
        now_local,
    )
