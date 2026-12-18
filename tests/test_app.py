"""Comprehensive tests for LAN NAS Hub: security, DB, storage, WebDAV XML, sync, REST API, and MCP."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import config, db, security
from app.main import app
from app.services import storage, storage_smb, storage_webdav, sync_engine


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    fnos_mount = tmp_path / "mnt_fnos"
    vol1 = fnos_mount / "vol1"
    vol2 = fnos_mount / "vol2"
    vol1.mkdir(parents=True)
    vol2.mkdir(parents=True)

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "nas_hub.db")
    monkeypatch.setattr(config, "KEY_PATH", data_dir / ".secret.key")
    monkeypatch.setattr(config, "FNOS_MOUNT_ROOT", fnos_mount)

    db.init_db()
    return {"data_dir": data_dir, "fnos_mount": fnos_mount, "vol1": vol1, "vol2": vol2, "tmp": tmp_path}


def test_fernet_and_path_traversal(isolated_env):
    secret = "S3cr3t!密码#2026"
    enc = security.encrypt_secret(secret)
    assert enc.startswith("fernet:")
    assert secret not in enc
    assert security.decrypt_secret(enc) == secret
    assert security.encrypt_secret("") == ""
    assert security.decrypt_secret("") == ""

    root = isolated_env["vol1"]
    assert security.safe_join_root(root, "docs/hello.txt") == root.resolve() / "docs" / "hello.txt"

    for bad in ("../etc/passwd", "..\\..\\Windows\\win.ini", "a/../../escape", "bad\x00name", "C:\\Windows"):
        with pytest.raises(ValueError):
            security.safe_join_root(root, bad)


def test_db_node_crud_and_secret_masking(isolated_env):
    node = db.create_node(
        {
            "name": "测试群晖",
            "protocol": "smb",
            "nas_brand": "synology",
            "host": "192.168.1.88",
            "port": 445,
            "share_or_path": "Media",
            "username": "nasuser",
            "password": "my-secret-password",
            "ai_access": "safe_trash",
        }
    )
    assert node["has_password"] is True
    assert "password" not in node
    assert "password_enc" not in node

    full = db.get_node_with_secret(node["id"])
    assert full is not None
    assert full["password"] == "my-secret-password"

    listed = db.list_nodes()
    assert len(listed) == 1
    assert "password_enc" not in listed[0]
    assert db.delete_node(node["id"]) is True


def test_webdav_propfind_xml_parser():
    xml_sample = """<?xml version="1.0" encoding="utf-8"?>
    <D:multistatus xmlns:D="DAV:">
      <D:response>
        <D:href>/dav/</D:href>
        <D:propstat>
          <D:prop>
            <D:resourcetype><D:collection/></D:resourcetype>
            <D:quota-available-bytes>900000000</D:quota-available-bytes>
            <D:quota-used-bytes>100000000</D:quota-used-bytes>
          </D:prop>
          <D:status>HTTP/1.1 200 OK</D:status>
        </D:propstat>
      </D:response>
      <D:response>
        <D:href>/dav/Photos/</D:href>
        <D:propstat>
          <D:prop>
            <D:displayname>Photos</D:displayname>
            <D:resourcetype><D:collection/></D:resourcetype>
          </D:prop>
          <D:status>HTTP/1.1 200 OK</D:status>
        </D:propstat>
      </D:response>
      <D:response>
        <D:href>/dav/%E6%B5%8B%E8%AF%95.txt</D:href>
        <D:propstat>
          <D:prop>
            <D:getcontentlength>2048</D:getcontentlength>
            <D:getlastmodified>Sun, 13 Dec 2026 03:00:00 GMT</D:getlastmodified>
            <D:resourcetype/>
          </D:prop>
          <D:status>HTTP/1.1 200 OK</D:status>
        </D:propstat>
      </D:response>
    </D:multistatus>"""

    entries, quota = storage_webdav.parse_propfind_xml(xml_sample, base_path="/dav", target_rel="")
    assert quota["free"] == 900000000
    assert quota["used"] == 100000000
    assert quota["total"] == 1000000000
    assert len(entries) == 2
    assert entries[0]["name"] == "Photos" and entries[0]["is_dir"] is True
    assert entries[1]["name"] == "测试.txt" and entries[1]["size"] == 2048


def test_sync_engine_dry_run_incremental_and_mirror(isolated_env):
    src = isolated_env["vol1"] / "src_sync"
    dst = isolated_env["vol2"] / "dst_sync"
    src.mkdir()
    (src / "keep.txt").write_text("hello sync", encoding="utf-8")
    (src / "skip.tmp").write_text("temp data", encoding="utf-8")
    (src / "sub").mkdir()
    (src / "sub" / "nested.log").write_text("nested", encoding="utf-8")

    dst.mkdir()
    (dst / "extra.txt").write_text("should delete in mirror", encoding="utf-8")

    job = db.create_sync_job(
        {
            "name": "测试镜像同步",
            "source_type": "local",
            "source_path": str(src),
            "target_type": "local",
            "target_path": str(dst),
            "mode": "mirror",
            "exclude_patterns": ["*.tmp"],
        }
    )

    async def _run_sync(dry: bool):
        run = sync_engine.start_sync_job(job["id"], dry_run=dry)
        for _ in range(50):
            r = db.get_sync_run(run["id"])
            if r and r["status"] != "running":
                return r
            await asyncio.sleep(0.05)
        raise AssertionError("Sync timed out")

    # 1. Dry-run leaves target untouched
    dry_res = asyncio.run(_run_sync(True))
    assert dry_res["status"] == "success"
    assert dry_res["files_copied"] == 2
    assert dry_res["files_deleted"] == 1
    assert not (dst / "keep.txt").exists()
    assert (dst / "extra.txt").exists()

    # 2. Real mirror run copies non-excluded files and deletes extra.txt
    real_res = asyncio.run(_run_sync(False))
    assert real_res["status"] == "success"
    assert (dst / "keep.txt").read_text(encoding="utf-8") == "hello sync"
    assert (dst / "sub" / "nested.log").read_text(encoding="utf-8") == "nested"
    assert not (dst / "skip.tmp").exists()
    assert not (dst / "extra.txt").exists()


def test_rest_api_files_pin_and_mcp_server(isolated_env):
    with TestClient(app) as client:
        # 1. Auto-registered fnOS volumes appear in nodes
        r_nodes = client.get("/api/nodes")
        assert r_nodes.status_code == 200
        nodes = r_nodes.json()["nodes"]
        assert len(nodes) >= 2
        vol1_node = next(n for n in nodes if "vol1" in n["share_or_path"])
        vol2_node = next(n for n in nodes if "vol2" in n["share_or_path"])
        n1_id, n2_id = vol1_node["id"], vol2_node["id"]

        # 2. System info & AI config
        r_sys = client.get("/api/system/info")
        assert r_sys.status_code == 200
        assert "mcp_url" in r_sys.json()

        r_ai = client.get("/api/system/ai-config", params={"host": "192.168.191.179"})
        assert r_ai.status_code == 200
        ai_json = r_ai.json()
        token = ai_json["token"]
        assert len(token) > 10
        assert ai_json["target_host"] == "192.168.191.179"
        assert "192.168.191.179:8765/api/system/setup-script.ps1" in ai_json["win_oneline_cmd"]
        assert "192.168.191.179:8765/api/system/setup-script.sh" in ai_json["mac_oneline_cmd"]
        assert isinstance(ai_json["host_candidates"], list)

        # Setup scripts reject missing/wrong token and return valid scripts with valid token
        assert client.get("/api/system/setup-script.ps1").status_code == 401
        assert client.get("/api/system/setup-script.sh", params={"token": "bad"}).status_code == 401
        r_ps1 = client.get("/api/system/setup-script.ps1", params={"token": token, "device": "Office-PC"})
        assert r_ps1.status_code == 200
        assert "mcp_config.json" in r_ps1.text and "Office-PC" in r_ps1.text and "AGENTS.md" in r_ps1.text
        r_sh = client.get("/api/system/setup-script.sh", params={"token": token, "device": "MacBook"})
        assert r_sh.status_code == 200
        assert "#!/usr/bin/env bash" in r_sh.text and "MacBook" in r_sh.text and "GEMINI.md" in r_sh.text

        # 3. File operations: mkdir, upload, list, Range 206 download, text write/read, rename, cross-node copy/move
        assert client.post(f"/api/files/{n1_id}/mkdir", json={"path": "docs"}).status_code == 200
        up_res = client.post(
            f"/api/files/{n1_id}/upload",
            data={"path": "docs"},
            files=[("files", ("sample.bin", b"0123456789ABCDEF", "application/octet-stream"))],
        )
        assert up_res.status_code == 200

        dl_range = client.get(
            f"/api/files/{n1_id}/download?path=docs/sample.bin",
            headers={"Range": "bytes=4-9"},
        )
        assert dl_range.status_code == 206
        assert dl_range.content == b"456789"
        assert dl_range.headers["content-range"] == "bytes 4-9/16"

        # Cross-node copy & move
        cp_res = client.post(
            "/api/files/transfer",
            json={
                "source_node_id": n1_id,
                "source_path": "docs/sample.bin",
                "target_node_id": n2_id,
                "target_path": "backup/sample_copy.bin",
                "operation": "copy",
            },
        )
        assert cp_res.status_code == 200
        assert (isolated_env["vol2"] / "backup" / "sample_copy.bin").read_bytes() == b"0123456789ABCDEF"

        # 4. MCP Auth rejection without/wrong Bearer token
        mcp_headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0"},
            },
        }
        assert client.post("/mcp", headers=mcp_headers, json=init_payload, follow_redirects=False).status_code == 401
        assert (
            client.post(
                "/mcp",
                headers={**mcp_headers, "Authorization": "Bearer wrong-token"},
                json=init_payload,
                follow_redirects=False,
            ).status_code
            == 401
        )

        # 5. Valid MCP initialize + tools/list + tools/call (no 307 redirect!)
        auth_mcp = {**mcp_headers, "Authorization": f"Bearer {token}"}
        r_init = client.post("/mcp", headers=auth_mcp, json=init_payload, follow_redirects=False)
        assert r_init.status_code == 200
        assert r_init.json()["result"]["serverInfo"]["name"] == "lan-nas-hub"

        r_tools = client.post(
            "/mcp",
            headers=auth_mcp,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert r_tools.status_code == 200
        tool_names = {t["name"] for t in r_tools.json()["result"]["tools"]}
        assert {
            "ipad_status", "ipad_set_ip", "ipad_exec", "ipad_service", "ipad_chat",
            "list_video_platforms", "list_publish_tasks", "get_publish_progress",
            "get_publish_history", "check_video_duplicate", "publish_video",
            "batch_publish_videos", "retry_publish_task",
        } <= tool_names
        assert {"list_storage_nodes", "write_file_text", "find_duplicate_files", "batch_move_files"} <= tool_names

        # MCP write_file_text x2 identical files -> find_duplicate_files -> batch_move_files -> delete_path
        for fname in ("dup_a.txt", "dup_b.txt"):
            r_w = client.post(
                "/mcp",
                headers=auth_mcp,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "write_file_text",
                        "arguments": {"node_id": n1_id, "path": f"ai_work/{fname}", "content": "A" * 2048},
                    },
                },
            )
            assert r_w.status_code == 200
            assert r_w.json()["result"]["isError"] is False

        r_dup = client.post(
            "/mcp",
            headers=auth_mcp,
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "find_duplicate_files",
                    "arguments": {"node_id": n1_id, "path": "ai_work", "min_size_kb": 1},
                },
            },
        )
        assert r_dup.status_code == 200
        dup_data = json.loads(r_dup.json()["result"]["content"][0]["text"])
        assert dup_data["group_count"] == 1
        assert dup_data["reclaimable_bytes"] == 2048

        r_bm = client.post(
            "/mcp",
            headers=auth_mcp,
            json={
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "batch_move_files",
                    "arguments": {
                        "node_id": n1_id,
                        "operations": [{"source_path": "ai_work/dup_a.txt", "target_path": "ai_work/moved_a.txt"}],
                        "dry_run": False,
                    },
                },
            },
        )
        assert r_bm.status_code == 200
        assert (isolated_env["vol1"] / "ai_work" / "moved_a.txt").exists()

        # Test safe_trash & read_only enforcement via MCP
        client.patch(f"/api/nodes/{n1_id}/ai-access", json={"ai_access": "safe_trash"})
        r_del = client.post(
            "/mcp",
            headers=auth_mcp,
            json={
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "delete_path",
                    "arguments": {"node_id": n1_id, "path": "ai_work/moved_a.txt"},
                },
            },
        )
        assert r_del.status_code == 200
        del_data = json.loads(r_del.json()["result"]["content"][0]["text"])
        assert del_data["soft_trash"] is True
        trash_id = del_data["trash_id"]

        # Restore from trash via Web REST API
        assert client.post(f"/api/system/trash/{trash_id}/restore").status_code == 200
        assert (isolated_env["vol1"] / "ai_work" / "moved_a.txt").exists()

        # Read-only denies write
        client.patch(f"/api/nodes/{n1_id}/ai-access", json={"ai_access": "read_only"})
        r_ro = client.post(
            "/mcp",
            headers=auth_mcp,
            json={
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "write_file_text",
                    "arguments": {"node_id": n1_id, "path": "ai_work/blocked.txt", "content": "nope"},
                },
            },
        )
        assert r_ro.status_code == 200
        assert r_ro.json()["result"]["isError"] is True

        # Audit logs captured all operations
        audits = client.get("/api/system/audit-logs").json()["logs"]
        assert any(a["tool_name"] == "write_file_text" and a["status"] == "denied" for a in audits)
        assert any(a["tool_name"] == "batch_move_files" and a["status"] == "success" for a in audits)

        # Call memory_log_activity via MCP to verify device_name enrichment without splitting client rows
        r_mem = client.post(
            "/mcp",
            headers=auth_mcp,
            json={
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {
                    "name": "memory_log_activity",
                    "arguments": {
                        "title": "pytest client tracking check",
                        "summary": "verify mcp client tracking",
                        "source_ai": "pytest",
                        "device_name": "TEST-PC",
                    },
                },
            },
        )
        assert r_mem.status_code == 200
        assert r_mem.json()["result"]["isError"] is False

        # MCP client connection tracking & health check endpoints
        r_clients = client.get("/api/system/mcp-clients")
        assert r_clients.status_code == 200
        clients_data = r_clients.json()
        assert clients_data["summary"]["total"] == 1
        assert clients_data["summary"]["active"] == 1
        tracked = clients_data["clients"][0]
        assert tracked["client_name"] == "pytest"
        assert tracked["client_version"] == "1.0"
        assert tracked["device_name"] == "TEST-PC"
        assert tracked["call_count"] >= 7
        assert tracked["activity_status"] == "active"
        assert tracked["last_tool"] == "memory_log_activity"

        r_health = client.post("/api/system/mcp-health")
        assert r_health.status_code == 200
        health = r_health.json()
        assert health["ok"] is True
        assert health["tool_count"] == len(tool_names)
        assert health["token_configured"] is True
        assert health["client_count"] == 1

        ckey = tracked["client_key"]
        assert client.delete(f"/api/system/mcp-clients/{ckey}").status_code == 200
        assert client.delete(f"/api/system/mcp-clients/{ckey}").status_code == 404
        assert client.get("/api/system/mcp-clients").json()["summary"]["total"] == 0

        # 6. Optional PIN authentication lifecycle
        assert client.post("/api/system/auth/setup", json={"enabled": True, "pin": "2468"}).status_code == 200
        client.cookies.clear()
        assert client.get("/api/nodes").status_code == 401
        assert client.post("/api/system/auth/login", json={"pin": "0000"}).status_code == 401
        assert client.post("/api/system/auth/login", json={"pin": "2468"}).status_code == 200
        assert client.get("/api/nodes").status_code == 200


def test_smb_root_mode_and_share_parser(isolated_env, monkeypatch: pytest.MonkeyPatch):
    sample_out = """
        Sharename       Type      Comment
        ---------       ----      -------
        Xiaomi_Storage  Disk      Xiaomi NAS Disk
        Public          Disk
        IPC$            IPC       IPC Service (Xiaomi)
        ADMIN$          Disk      Remote Admin
    """
    parsed = storage_smb.parse_smbclient_shares(sample_out)
    assert [s["name"] for s in parsed] == ["Xiaomi_Storage", "Public"]
    assert parsed[0]["comment"] == "Xiaomi NAS Disk"

    root_node = {"host": "192.168.1.60", "share_or_path": ""}
    fixed_node = {"host": "192.168.1.60", "share_or_path": "Xiaomi_Storage"}
    assert storage_smb._smb_join(root_node, "Xiaomi_Storage/Photos/a.jpg") == r"\\192.168.1.60\Xiaomi_Storage\Photos\a.jpg"
    assert storage_smb._smb_join(fixed_node, "Photos/a.jpg") == r"\\192.168.1.60\Xiaomi_Storage\Photos\a.jpg"
    with pytest.raises(ValueError):
        storage_smb._smb_join(root_node, "")

    # Creating an SMB node with empty share_or_path succeeds via API
    async def _fake_check(node_id: str):
        return db.get_node(node_id)

    monkeypatch.setattr("app.routers.nodes.monitor.check_node", _fake_check)
    client = TestClient(app)
    res = client.post(
        "/api/nodes",
        json={
            "name": "小米 NAS",
            "protocol": "smb",
            "nas_brand": "xiaomi",
            "host": "192.168.1.60",
            "port": 445,
            "share_or_path": "",
            "username": "xiaomi",
            "password": "secret",
        },
    )
    assert res.status_code == 200
    created = res.json()["node"]
    assert created["nas_brand"] == "xiaomi"
    assert created["share_or_path"] == ""


def test_smb_volume_deduplication_with_live_writes():
    vol_a_total = 3_836_418_179_072  # ~3.49 TiB Synology volume
    vol_b_total = 700_000_000_000    # ~0.64 TiB second volume
    base_avail = 1_668_000_000_000

    # 1. Five shares backed by the same physical pool where active writes shift free bytes
    res_same = storage_smb.aggregate_smb_volumes(
        [
            (vol_a_total, base_avail, base_avail),
            (vol_a_total, base_avail - 4096, base_avail - 4096),
            (vol_a_total, base_avail - 2 * 1024 * 1024, base_avail - 2 * 1024 * 1024),
            (vol_a_total, base_avail - 120 * 1024 * 1024, base_avail - 120 * 1024 * 1024),
            (vol_a_total, base_avail + 8 * 1024 * 1024, base_avail + 8 * 1024 * 1024),
        ]
    )
    assert res_same["total"] == vol_a_total
    assert res_same["used"] == vol_a_total - base_avail
    assert res_same["free"] == base_avail

    # 2. Two distinct same-sized physical volumes with substantially different free space -> summed 2x
    res_two_same = storage_smb.aggregate_smb_volumes(
        [
            (vol_a_total, 1_500_000_000_000, 1_500_000_000_000),
            (vol_a_total, 3_100_000_000_000, 3_100_000_000_000),
        ]
    )
    assert res_two_same["total"] == 2 * vol_a_total

    # 3. Mixed distinct volumes
    res_mixed = storage_smb.aggregate_smb_volumes(
        [
            (vol_a_total, base_avail, base_avail),
            (vol_b_total, 500_000_000_000, 500_000_000_000),
        ]
    )
    assert res_mixed["total"] == vol_a_total + vol_b_total


def test_update_node_status_preserves_capacity_on_online_stat_miss(isolated_env):
    node = db.create_node(
        {
            "name": "蒲公英测试",
            "protocol": "smb",
            "host": "192.168.1.100",
            "share_or_path": "vol1",
        }
    )
    db.update_node_status(
        node_id=node["id"],
        status="online",
        latency_ms=4.2,
        total_bytes=256_000_000_000,
        used_bytes=1_000_000_000,
        free_bytes=255_000_000_000,
    )

    # Online probe with transient stat_volume miss (None) preserves last known capacity
    db.update_node_status(
        node_id=node["id"],
        status="online",
        latency_ms=5.1,
        total_bytes=None,
        used_bytes=None,
        free_bytes=None,
    )
    after_online = db.get_node(node["id"])
    assert after_online is not None
    assert after_online["total_bytes"] == 256_000_000_000
    assert after_online["used_bytes"] == 1_000_000_000
    assert after_online["free_bytes"] == 255_000_000_000

    # Genuinely offline clears capacity and records error as before
    db.update_node_status(
        node_id=node["id"],
        status="offline",
        latency_ms=None,
        total_bytes=None,
        used_bytes=None,
        free_bytes=None,
        last_error="连接超时",
    )
    after_offline = db.get_node(node["id"])
    assert after_offline is not None
    assert after_offline["total_bytes"] is None
    assert after_offline["last_error"] == "连接超时"
