"""Медиатека: расширенный allowlist (видео/аудио), отказ exe и лимит ``MEDIA_MAX_MB``."""
from __future__ import annotations

import pytest
from httpx import AsyncClient

from web.backend.api.deps import AdminUser, get_current_admin
from web.backend.core.config import get_cms_settings
from web.backend.main import app

_ADMIN = AdminUser(id=1, username="admin", role="admin", email="")


@pytest.fixture
def media_upload_env(tmp_path, monkeypatch):
    upload_root = tmp_path / "uploads"
    upload_root.mkdir()
    cms = get_cms_settings()
    monkeypatch.setattr(cms, "upload_dir", str(upload_root))
    app.dependency_overrides[get_current_admin] = lambda: _ADMIN
    yield upload_root
    app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("clip.mp4", b"\x00\x00\x00\x18ftypmp42"),
        ("track.mp3", b"ID3\x04\x00\x00"),
        ("voice.ogg", b"OggS\x00\x02"),
    ],
)
async def test_video_and_audio_allowed(
    client: AsyncClient, media_upload_env, filename, content
):
    resp = await client.post(
        "/api/media/upload",
        files={"file": (filename, content, "application/octet-stream")},
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["name"].endswith(filename.rsplit(".", 1)[-1])
    assert data["mime_type"]
    assert data["size"] == len(content)


@pytest.mark.asyncio
async def test_exe_rejected(client: AsyncClient, media_upload_env):
    resp = await client.post(
        "/api/media/upload",
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )

    assert resp.status_code == 400
    assert resp.json()["success"] is False


@pytest.mark.asyncio
async def test_media_too_large_returns_413_and_removes_partial(
    client: AsyncClient, media_upload_env, monkeypatch
):
    upload_root = media_upload_env
    monkeypatch.setenv("MEDIA_MAX_MB", "1")
    payload = b"a" * (1024 * 1024 + 1)

    resp = await client.post(
        "/api/media/upload",
        files={"file": ("big.mp4", payload, "application/octet-stream")},
    )

    assert resp.status_code == 413
    assert resp.json()["success"] is False
    assert list(upload_root.iterdir()) == []
