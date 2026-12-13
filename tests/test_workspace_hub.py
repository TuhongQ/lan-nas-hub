"""Tests for Distributed Workspace Hub federation: push-index, Union Tree, diff, search, safe copy, and MCP."""

from __future__ import annotations

import asyncio
import gzip
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import config, db
from app.main import app
from app.mcp_server import mcp_server


@pytest.fixture()
def isolated_ws_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    node_a_dir = tmp_path / "node_a"
    node_b_dir = tmp_path / "node_b"
    (node_a_dir / "Workspace" / "01_Projects" / "Work" / "Active" / "Alpha").mkdir(parents=True)
    (node_b_dir / "Workspace").mkdir(parents=True)

    (node_a_dir / "Workspace" / "01_Projects" / "Work" / "Active" / "Alpha" / "spec.md").write_text(
        "Alpha specification v1", encoding="utf-8"
    )

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "nas_hub.db")
    monkeypatch.setattr(config, "KEY_PATH", data_dir / ".secret.key")
    monkeypatch.setattr(config, "FNOS_MOUNT_ROOT", tmp_path / "mnt_empty")

    db.init_db()
    n_a = db.create_node(
        {
            "name": "节点A",
            "protocol": "local",
            "nas_brand": "fnos",
            "share_or_path": str(node_a_dir),
            "ai_access": "full",
        }
    )
    n_b = db.create_node(
        {
            "name": "节点B",
            "protocol": "local",
            "nas_brand": "synology",
            "share_or_path": str(node_b_dir),
            "ai_access": "full",
        }
    )
    return {"n_a": n_a, "n_b": n_b, "dir_a": node_a_dir, "dir_b": node_b_dir}


def test_distributed_workspace_push_union_diff_sync_and_mcp(isolated_ws_env):
    client = TestClient(app)

    # 1. Invalid Bearer token rejected on push-index
    bad_push = client.post(
        "/api/workspace/push-index",
        headers={"Authorization": "Bearer wrong-token"},
        json={"device_name": "Bad", "files": []},
    )
    assert bad_push.status_code == 401

    token = client.get("/api/system/ai-config").json()["token"]

    # 2. Gzip-compressed push from Laptop-A & NAS-B
    payload_a = {
        "schema_version": "2.0",
        "member_id": "laptop-a",
        "device_name": "Laptop-A",
        "platform": "Windows",
        "workspace_root": "D:\\Workspace",
        "directories": [
            {"path": "01_Projects", "name": "01_Projects", "category": "01_Projects"},
            {"path": "01_Projects/Work", "name": "Work", "category": "01_Projects"},
            {"path": "02_Knowledge", "name": "02_Knowledge", "category": "02_Knowledge"},
        ],
        "files": [
            {
                "path": "01_Projects/Work/shared.txt",
                "name": "shared.txt",
                "size": 100,
                "mtime_ts": 1700000000.0,
                "modified_time": "2026-12-01T00:00:00+00:00",
                "sha256": "aaa111",
            },
            {
                "path": "01_Projects/Work/draft.docx",
                "name": "draft.docx",
                "size": 250,
                "mtime_ts": 1700000200.0,
                "modified_time": "2026-12-02T00:00:00+00:00",
                "sha256": "bbb222",
            },
            {
                "path": "02_Knowledge/设计方案.md",
                "name": "设计方案.md",
                "size": 512,
                "mtime_ts": 1700000100.0,
                "modified_time": "2026-12-01T12:00:00+00:00",
            },
        ],
    }
    gz_a = gzip.compress(json.dumps(payload_a).encode("utf-8"))
    r_pa = client.post(
        "/api/workspace/push-index",
        content=gz_a,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Encoding": "gzip",
            "Content-Type": "application/json",
        },
    )
    assert r_pa.status_code == 200
    assert r_pa.json()["indexed_files"] == 3

    payload_b = {
        "schema_version": "2.0",
        "member_id": "nas-b",
        "device_name": "NAS-B",
        "platform": "Linux",
        "workspace_root": "/vol1/Workspace",
        "files": [
            {
                "path": "01_Projects/Work/shared.txt",
                "name": "shared.txt",
                "size": 100,
                "mtime_ts": 1700000000.0,
                "modified_time": "2026-12-01T00:00:00+00:00",
                "sha256": "aaa111",
            },
            {
                "path": "01_Projects/Work/draft.docx",
                "name": "draft.docx",
                "size": 180,
                "mtime_ts": 1700000050.0,
                "modified_time": "2026-12-01T01:00:00+00:00",
                "sha256": "old999",
            },
            {
                "path": "05_Media/promo.mp4",
                "name": "promo.mp4",
                "size": 4096,
                "mtime_ts": 1700000300.0,
                "modified_time": "2026-12-03T00:00:00+00:00",
            },
        ],
    }
    r_pb = client.post("/api/workspace/push-index", json=payload_b)
    assert r_pb.status_code == 200
    assert r_pb.json()["indexed_files"] == 3

    # 3. Union Tree merges root categories and nested files with sync states
    r_root = client.get("/api/workspace/tree")
    assert r_root.status_code == 200
    root_names = {i["name"] for i in r_root.json()["items"]}
    assert {"01_Projects", "02_Knowledge", "05_Media"} <= root_names

    r_work = client.get("/api/workspace/tree", params={"path": "01_Projects/Work"})
    assert r_work.status_code == 200
    work_map = {i["name"]: i for i in r_work.json()["items"]}
    assert work_map["shared.txt"]["sync_state"] == "synced"
    assert work_map["draft.docx"]["sync_state"] == "diff"
    assert work_map["draft.docx"]["latest_member_id"] == "laptop-a"

    # Single-copy filter on root returns 02_Knowledge (only Laptop-A) & 05_Media (only NAS-B)
    r_single = client.get("/api/workspace/tree", params={"path": "", "filter_mode": "single"})
    single_names = {i["name"] for i in r_single.json()["items"]}
    assert "02_Knowledge" in single_names and "05_Media" in single_names
    assert "01_Projects" not in single_names

    # Diff filter inside 01_Projects/Work returns only draft.docx
    r_diff_tree = client.get("/api/workspace/tree", params={"path": "01_Projects/Work", "filter_mode": "diff"})
    assert [i["name"] for i in r_diff_tree.json()["items"]] == ["draft.docx"]

    # 4. Search (Chinese & English)
    r_zh = client.get("/api/workspace/search", params={"q": "设计方案"})
    assert r_zh.status_code == 200
    assert r_zh.json()["count"] == 1
    assert r_zh.json()["results"][0]["device_name"] == "Laptop-A"

    # 5. Pair Diff API
    r_pair = client.get("/api/workspace/diff", params={"left": "laptop-a", "right": "nas-b"})
    assert r_pair.status_code == 200
    pair_counts = r_pair.json()["counts"]
    assert pair_counts == {"left_only": 1, "right_only": 1, "diff": 1, "synced": 1}

    # 6. Register live node members, init skeleton, scan, and safe copy (non-overwriting!)
    n_a, n_b = isolated_ws_env["n_a"], isolated_ws_env["n_b"]
    res_ma = client.post(
        "/api/workspace/members/node",
        json={
            "node_id": n_a["id"],
            "sub_path": "Workspace",
            "device_name": "Live-A",
            "init_skeleton": True,
            "scan_now": True,
        },
    )
    assert res_ma.status_code == 200
    ma_id = res_ma.json()["member"]["member_id"]
    assert res_ma.json()["init_result"]["created_count"] > 10
    assert res_ma.json()["scan_result"]["indexed_files"] == 1
    assert (isolated_ws_env["dir_a"] / "Workspace" / "00_Inbox" / "Downloads").is_dir()

    res_mb = client.post(
        "/api/workspace/members/node",
        json={
            "node_id": n_b["id"],
            "sub_path": "Workspace",
            "device_name": "Live-B",
            "init_skeleton": True,
            "scan_now": True,
        },
    )
    assert res_mb.status_code == 200
    mb_id = res_mb.json()["member"]["member_id"]

    # Copy spec.md from Live-A -> Live-B
    rel_spec = "01_Projects/Work/Active/Alpha/spec.md"
    r_cp = client.post(
        "/api/workspace/sync-file",
        json={"rel_path": rel_spec, "source_member_id": ma_id, "target_member_id": mb_id},
    )
    assert r_cp.status_code == 200
    assert (isolated_ws_env["dir_b"] / "Workspace" / rel_spec).read_text(encoding="utf-8") == "Alpha specification v1"

    # Second copy without allow_overwrite fails with 409
    r_cp_conflict = client.post(
        "/api/workspace/sync-file",
        json={"rel_path": rel_spec, "source_member_id": ma_id, "target_member_id": mb_id},
    )
    assert r_cp_conflict.status_code == 409

    # Overwrite with allow_overwrite=True succeeds
    r_cp_force = client.post(
        "/api/workspace/sync-file",
        json={
            "rel_path": rel_spec,
            "source_member_id": ma_id,
            "target_member_id": mb_id,
            "allow_overwrite": True,
        },
    )
    assert r_cp_force.status_code == 200

    # 7. MCP workspace tools
    async def _call_mcp():
        res_mem = await mcp_server.call_tool("workspace_list_members", {})
        res_loc = await mcp_server.call_tool("workspace_locate", {"query": "Alpha/spec.md"})
        return json.loads(res_mem.content[0].text), json.loads(res_loc.content[0].text)

    mem_res, loc_res = asyncio.run(_call_mcp())
    assert mem_res["count"] == 4
    assert loc_res["count"] == 1
    assert loc_res["items"][0]["sync_state"] == "synced"

    # 8. Delete member
    assert client.delete("/api/workspace/members/nas-b").status_code == 200
    assert client.delete("/api/workspace/members/nas-b").status_code == 404
