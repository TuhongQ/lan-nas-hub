"""Tests for Unified Cross-AI / Cross-Device Memory Hub (FTS5 CJK search, REST API, and MCP tools)."""

from __future__ import annotations

import asyncio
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
from app.services import memory


@pytest.fixture()
def mem_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "nas_hub.db")
    monkeypatch.setattr(config, "KEY_PATH", data_dir / ".secret.key")
    db.init_db()
    return data_dir


def test_memory_crud_dedup_and_cjk_fts_search(mem_env):
    m1 = memory.save_memory(
        title="飞牛 fnOS 存储拓扑",
        content="飞牛位于 192.168.1.98，小米 NAS 位于 192.168.1.99。",
        category="device",
        tags=["fnos", "xiaomi"],
        source_ai="antigravity",
        device_name="TUHOME",
        project_name="lan-nas-hub",
        pinned=True,
        importance=5,
    )
    # Saving again with same title & category deduplicates/updates instead of duplicating
    m1_dup = memory.save_memory(
        title="飞牛 fnOS 存储拓扑",
        content="飞牛位于 192.168.1.98，小米 NAS 位于 192.168.1.99，蒲公英位于 192.168.1.100。",
        category="device",
        tags=["fnos", "xiaomi", "pgy"],
        source_ai="codex",
        device_name="MacBook",
        project_name="lan-nas-hub",
        pinned=True,
        importance=5,
    )
    assert m1_dup["id"] == m1["id"]
    assert "蒲公英" in m1_dup["content"]

    a1 = memory.log_activity(
        title="Codex 修复前端样式",
        summary="在 MacBook 上用 Codex 优化了登录页面 CSS。",
        source_ai="codex",
        device_name="MacBook",
        project_name="my-web",
        tags=["css"],
    )
    assert a1["source_ai"] == "codex"

    # CJK 2-char queries
    hits_fn = memory.search_all("飞牛")
    assert len(hits_fn) == 1 and hits_fn[0]["id"] == m1["id"]

    hits_xm = memory.search_all("小米")
    assert len(hits_xm) == 1

    # English query + source filter
    hits_codex = memory.search_all("codex", kind="activity", source_ai="codex")
    assert len(hits_codex) == 1 and hits_codex[0]["id"] == a1["id"]

    # Context helper
    ctx = memory.get_context(query="蒲公英")
    assert ctx["overview"]["memory_count"] == 1
    assert ctx["overview"]["activity_count"] == 1
    assert len(ctx["pinned_memories"]) == 1
    assert len(ctx["recent_activities"]) == 1


def test_memory_rest_api_and_mcp_tools(mem_env):
    client = TestClient(app)

    r_create = client.post(
        "/api/memory/items",
        json={
            "title": "开发偏好",
            "content": "优先使用中文回复，项目使用 Python 3.12 + FastAPI。",
            "category": "profile",
            "tags": ["python", "偏好"],
            "source_ai": "antigravity",
            "device_name": "TUHOME",
            "pinned": True,
            "importance": 5,
        },
    )
    assert r_create.status_code == 200
    mem_id = r_create.json()["item"]["id"]

    r_upd = client.put(f"/api/memory/items/{mem_id}", json={"pinned": False})
    assert r_upd.status_code == 200 and r_upd.json()["item"]["pinned"] is False

    r_act = client.post(
        "/api/memory/activities",
        json={
            "title": "部署统一记忆中枢",
            "summary": "成功接入飞牛 MCP 服务",
            "source_ai": "codex",
            "device_name": "TUHOME",
            "project_name": "lan-nas-hub",
        },
    )
    assert r_act.status_code == 200
    act_id = r_act.json()["item"]["id"]

    r_search = client.get("/api/memory/search", params={"q": "飞牛"})
    assert r_search.status_code == 200 and r_search.json()["count"] == 1

    r_rules = client.get("/api/memory/rules-snippet", params={"source_ai": "codex", "device_name": "TUHOME"})
    assert r_rules.status_code == 200 and "memory_log_activity" in r_rules.json()["markdown"]

    # Verify MCP server exposes all 24 tools (18 file/path + 6 memory) and executes memory + path tools cleanly
    vol_dir = mem_env.parent / "sample_vol"
    (vol_dir / "Movies").mkdir(parents=True)
    (vol_dir / "Docs").mkdir(parents=True)
    vol_node = db.create_node(
        {
            "name": "测试飞牛卷",
            "protocol": "local",
            "nas_brand": "fnos",
            "host": "localhost",
            "share_or_path": str(vol_dir),
            "ai_access": "full",
        }
    )

    r_sync = client.post("/api/memory/sync-storage-map")
    assert r_sync.status_code == 200
    assert r_sync.json()["node_count"] == 1
    assert "Movies" in r_sync.json()["item"]["content"]

    r_rules2 = client.get("/api/memory/rules-snippet", params={"source_ai": "antigravity", "device_name": "TUHOME"})
    assert r_rules2.status_code == 200 and vol_node["id"] in r_rules2.json()["markdown"]

    async def _check_mcp():
        tools = await mcp_server.list_tools()
        names = {t.name for t in tools}
        assert len(names) >= 24
        assert {
            "get_all_storage_paths",
            "memory_get_context",
            "memory_search",
            "memory_save",
            "memory_delete",
            "memory_log_activity",
            "memory_get_timeline",
        } <= names

        res_paths = await mcp_server.call_tool("get_all_storage_paths", {"include_top_folders": True})
        paths_payload = json.loads(res_paths.content[0].text)
        assert paths_payload["count"] == 1
        top_names = {t["name"] for t in paths_payload["nodes"][0]["top_folders"]}
        assert {"Movies", "Docs"} <= top_names

        res_save = await mcp_server.call_tool(
            "memory_save",
            {
                "title": "MCP 写入测试",
                "content": "通过 MCP 工具写入的跨端笔记",
                "category": "note",
                "source_ai": "codex",
                "device_name": "Laptop",
            },
        )
        saved_payload = json.loads(res_save.content[0].text)
        assert saved_payload["ok"] is True
        saved_id = saved_payload["item"]["id"]

        res_ctx = await mcp_server.call_tool("memory_get_context", {"query": "笔记"})
        ctx_payload = json.loads(res_ctx.content[0].text)
        assert any(m["id"] == saved_id for m in ctx_payload["relevant_memories"])
        assert any(n["node_id"] == vol_node["id"] for n in ctx_payload["storage_nodes"])

        res_del = await mcp_server.call_tool("memory_delete", {"memory_id": saved_id})
        assert json.loads(res_del.content[0].text)["ok"] is True

    asyncio.run(_check_mcp())

    assert client.delete(f"/api/memory/activities/{act_id}").status_code == 200
    assert client.delete(f"/api/memory/items/{mem_id}").status_code == 200
