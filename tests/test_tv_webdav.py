"""Tests for the unified read-only TV / Media WebDAV gateway (/dav) and /api/tv endpoints."""

from __future__ import annotations

import base64
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import config, db
from app.main import app


@pytest.fixture()
def isolated_tv_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    vol1 = tmp_path / "vol1"
    vol2 = tmp_path / "vol2"
    (vol1 / "Movie").mkdir(parents=True)
    (vol1 / "music").mkdir(parents=True)
    vol2.mkdir(parents=True)

    (vol1 / "Movie" / "demo.mkv").write_bytes(b"0123456789ABCDEF")
    (vol1 / "Movie" / "demo.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    (vol1 / "Movie" / "._junk.mkv").write_bytes(b"junk")
    (vol1 / "Movie" / ".DS_Store").write_bytes(b"ds")
    (vol1 / "Movie" / "readme.txt").write_text("notes", encoding="utf-8")
    (vol1 / "music" / "song.flac").write_bytes(b"fLaC0001")

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "nas_hub.db")
    monkeypatch.setattr(config, "KEY_PATH", data_dir / ".secret.key")
    monkeypatch.setattr(config, "FNOS_MOUNT_ROOT", tmp_path / "mnt_empty")

    db.init_db()
    n1 = db.create_node(
        {
            "name": "测试影视盘",
            "protocol": "local",
            "nas_brand": "fnos",
            "share_or_path": str(vol1),
            "ai_access": "full",
        }
    )
    # Deliberately create a duplicate display name to verify mount deduplication
    n2 = db.create_node(
        {
            "name": "测试影视盘",
            "protocol": "local",
            "nas_brand": "fnos",
            "share_or_path": str(vol2),
            "ai_access": "full",
        }
    )
    return {"n1": n1, "n2": n2, "vol1": vol1, "vol2": vol2}


def _propfind_hrefs(xml_text: str) -> list[str]:
    root = ET.fromstring(xml_text)
    ns = {"D": "DAV:"}
    return [el.text or "" for el in root.findall(".//D:response/D:href", ns)]


def test_tv_webdav_gateway_and_config(isolated_tv_env):
    client = TestClient(app)
    n1 = isolated_tv_env["n1"]

    # 1. OPTIONS /dav advertises read-only WebDAV support
    r_opt = client.options("/dav")
    assert r_opt.status_code == 200
    assert r_opt.headers.get("dav") == "1"
    assert "PROPFIND" in r_opt.headers.get("allow", "")
    assert "PUT" not in r_opt.headers.get("allow", "")

    # 2. PROPFIND /dav returns deduplicated root mounts
    r_root = client.request("PROPFIND", "/dav", headers={"Depth": "1"})
    assert r_root.status_code == 207
    hrefs = _propfind_hrefs(r_root.text)
    assert hrefs[0] == "/dav/"
    assert len(hrefs) == 3
    assert len(set(hrefs)) == 3  # deduplicated duplicate node names

    mount1_enc = urllib.parse.quote("测试影视盘", safe="")
    assert f"/dav/{mount1_enc}/" in hrefs

    # 3. PROPFIND subdirectory hides ._* and .DS_Store
    r_movie = client.request("PROPFIND", f"/dav/{mount1_enc}/Movie/", headers={"Depth": "1"})
    assert r_movie.status_code == 207
    movie_hrefs = _propfind_hrefs(r_movie.text)
    assert any(h.endswith("/demo.mkv") for h in movie_hrefs)
    assert any(h.endswith("/demo.srt") for h in movie_hrefs)
    assert any(h.endswith("/readme.txt") for h in movie_hrefs)
    assert not any("._junk" in h or ".DS_Store" in h for h in movie_hrefs)

    # 4. HEAD & Range 206 streaming for 4K/player seeking
    r_head = client.head(f"/dav/{mount1_enc}/Movie/demo.mkv")
    assert r_head.status_code == 200
    assert r_head.headers.get("accept-ranges") == "bytes"
    assert r_head.headers.get("content-type") == "video/x-matroska"
    assert r_head.headers.get("content-length") == "16"

    r_range = client.get(f"/dav/{mount1_enc}/Movie/demo.mkv", headers={"Range": "bytes=2-7"})
    assert r_range.status_code == 206
    assert r_range.content == b"234567"
    assert r_range.headers.get("content-range") == "bytes 2-7/16"

    # 5. Browser HTML index works
    r_html = client.get("/dav/")
    assert r_html.status_code == 200
    assert "测试影视盘" in r_html.text

    # 6. Write methods blocked (read-only guarantee)
    for m in ("PUT", "DELETE", "MKCOL"):
        r_ro = client.request(m, f"/dav/{mount1_enc}/Movie/demo.mkv")
        assert r_ro.status_code == 405

    # 7. Auto-detect media folders
    r_detect = client.post("/api/tv/auto-detect")
    assert r_detect.status_code == 200
    detected = r_detect.json()["shares"]
    detected_paths = {s["sub_path"] for s in detected}
    assert {"Movie", "music"} <= detected_paths

    # 8. Custom shares + media_only_filter + Basic Auth
    r_put = client.put(
        "/api/tv/config",
        json={
            "enabled": True,
            "mode": "custom",
            "auth_enabled": True,
            "username": "tvuser",
            "password": "tvsecret123",
            "hide_system_files": True,
            "media_only_filter": True,
            "shares": [
                {"name": "精选电影", "node_id": n1["id"], "sub_path": "Movie", "enabled": True},
                {"name": "无损音乐", "node_id": n1["id"], "sub_path": "music", "enabled": True},
            ],
        },
    )
    assert r_put.status_code == 200
    assert r_put.json()["config"]["has_password"] is True

    # Unauthenticated fails with 401
    r_unauth = client.request("PROPFIND", "/dav", headers={"Depth": "1"})
    assert r_unauth.status_code == 401
    assert "Basic" in r_unauth.headers.get("www-authenticate", "")

    auth_hdr = {
        "Authorization": "Basic " + base64.b64encode(b"tvuser:tvsecret123").decode("ascii"),
        "Depth": "1",
    }
    r_custom_root = client.request("PROPFIND", "/dav", headers=auth_hdr)
    assert r_custom_root.status_code == 207
    custom_hrefs = _propfind_hrefs(r_custom_root.text)
    movie_mount_enc = urllib.parse.quote("精选电影", safe="")
    music_mount_enc = urllib.parse.quote("无损音乐", safe="")
    assert f"/dav/{movie_mount_enc}/" in custom_hrefs
    assert f"/dav/{music_mount_enc}/" in custom_hrefs
    assert len(custom_hrefs) == 3

    # media_only_filter excludes readme.txt but keeps demo.mkv & demo.srt
    r_custom_movie = client.request("PROPFIND", f"/dav/{movie_mount_enc}/", headers=auth_hdr)
    assert r_custom_movie.status_code == 207
    cm_hrefs = _propfind_hrefs(r_custom_movie.text)
    assert any(h.endswith("/demo.mkv") for h in cm_hrefs)
    assert any(h.endswith("/demo.srt") for h in cm_hrefs)
    assert not any(h.endswith("/readme.txt") for h in cm_hrefs)

    r_play = client.get(f"/dav/{movie_mount_enc}/demo.mkv", headers={"Authorization": auth_hdr["Authorization"]})
    assert r_play.status_code == 200
    assert r_play.content == b"0123456789ABCDEF"

    # 9. /api/tv/test & /api/tv/config report mounts and recent player hits
    r_test = client.post("/api/tv/test")
    assert r_test.status_code == 200
    assert r_test.json()["ok"] is True
    assert r_test.json()["mount_count"] == 2

    r_cfg = client.get("/api/tv/config")
    assert r_cfg.status_code == 200
    assert len(r_cfg.json()["recent_clients"]) >= 1

    # 10. Disabling TV WebDAV gateway returns 503
    assert client.put("/api/tv/config", json={"enabled": False}).status_code == 200
    assert client.request("PROPFIND", "/dav", headers=auth_hdr).status_code == 503
