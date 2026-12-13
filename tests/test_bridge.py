"""Unit and integration tests for Windows Multi-Drive WebDAV Bridge."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services import storage_webdav
from bridge import win_drive_bridge


@pytest.fixture()
def bridge_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    c_dir = tmp_path / "drive_c"
    d_dir = tmp_path / "drive_d"
    c_dir.mkdir()
    d_dir.mkdir()
    (c_dir / "WindowsFile.txt").write_text("c-content", encoding="utf-8")

    auth_file = tmp_path / "bridge_auth.json"
    monkeypatch.setattr(win_drive_bridge, "AUTH_PATH", auth_file)
    monkeypatch.setattr(win_drive_bridge, "_DRIVE_ROOT_OVERRIDES", {"C": c_dir, "D": d_dir})

    user, pwd = win_drive_bridge.load_or_create_auth()
    token = base64.b64encode(f"{user}:{pwd}".encode()).decode()
    headers = {"Authorization": f"Basic {token}"}
    client = TestClient(win_drive_bridge.app)
    return client, headers, c_dir, d_dir


def test_bridge_auth_and_propfind_root(bridge_client):
    client, headers, _, _ = bridge_client

    # Unauthorized without Basic Auth
    assert client.request("PROPFIND", "/", headers={"Depth": "1"}).status_code == 401
    assert client.request("PROPFIND", "/", headers={"Authorization": "Basic bad", "Depth": "1"}).status_code == 401

    # Depth 0 returns aggregated quota
    r0 = client.request("PROPFIND", "/", headers={**headers, "Depth": "0"})
    assert r0.status_code == 207
    entries0, quota = storage_webdav.parse_propfind_xml(r0.text, base_path="/", target_rel="")
    assert entries0 == []
    assert quota["total"] > 0 and quota["free"] >= 0

    # Depth 1 returns C and D drives compatible with storage_webdav parser
    r1 = client.request("PROPFIND", "/", headers={**headers, "Depth": "1"})
    assert r1.status_code == 207
    entries1, _ = storage_webdav.parse_propfind_xml(r1.text, base_path="/", target_rel="")
    assert [e["path"] for e in entries1] == ["C", "D"]
    assert all(e["is_dir"] for e in entries1)


def test_bridge_crud_range_and_security(bridge_client):
    client, headers, c_dir, d_dir = bridge_client

    # MKCOL + PUT + PROPFIND subdir
    assert client.request("MKCOL", "/D/文档测试", headers=headers).status_code == 201
    assert client.put("/D/文档测试/hello.txt", headers=headers, content=b"0123456789ABCDEF").status_code == 201

    r_list = client.request("PROPFIND", "/D/%E6%96%87%E6%A1%A3%E6%B5%8B%E8%AF%95/", headers={**headers, "Depth": "1"})
    assert r_list.status_code == 207
    items, _ = storage_webdav.parse_propfind_xml(r_list.text, base_path="/", target_rel="D/文档测试")
    assert len(items) == 1
    assert items[0]["name"] == "hello.txt" and items[0]["size"] == 16

    # GET + Range 206
    r_get = client.get("/D/文档测试/hello.txt", headers=headers)
    assert r_get.status_code == 200 and r_get.content == b"0123456789ABCDEF"
    r_rng = client.get("/D/文档测试/hello.txt", headers={**headers, "Range": "bytes=4-9"})
    assert r_rng.status_code == 206 and r_rng.content == b"456789"

    # Cross-drive COPY & MOVE
    assert (
        client.request(
            "COPY",
            "/D/文档测试/hello.txt",
            headers={**headers, "Destination": "http://testserver/C/copied.txt"},
        ).status_code
        == 201
    )
    assert (c_dir / "copied.txt").read_bytes() == b"0123456789ABCDEF"

    assert (
        client.request(
            "MOVE",
            "/C/copied.txt",
            headers={**headers, "Destination": "http://testserver/D/moved.txt"},
        ).status_code
        == 201
    )
    assert not (c_dir / "copied.txt").exists()
    assert (d_dir / "moved.txt").read_bytes() == b"0123456789ABCDEF"

    # DELETE file
    assert client.delete("/D/moved.txt", headers=headers).status_code == 204
    assert not (d_dir / "moved.txt").exists()

    # Protect drive roots and prevent traversal
    assert client.delete("/C", headers=headers).status_code == 403
    assert client.request("PROPFIND", "/C/%2e%2e/secret", headers={**headers, "Depth": "1"}).status_code == 400
