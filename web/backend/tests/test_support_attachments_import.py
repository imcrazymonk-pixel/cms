"""Импорт файла медиатеки в support-вложение (``POST /attachments/from-media``).

Без БД и сети: ``tmp_path`` как media root + fake SupportService, dependency
overrides по образцу ``test_support_tg_endpoints.py``.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from web.backend.api.deps import AdminUser, get_current_admin
from web.backend.core.config import get_cms_settings
from web.backend.core.support.deps import get_support_service
from web.backend.main import app

_ADMIN = AdminUser(id=1, username="admin", role="admin", email="")
_PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
def media_env(tmp_path, monkeypatch):
    media_root = tmp_path / "uploads"
    media_root.mkdir()
    support_dir = media_root / "support"
    cms = get_cms_settings()
    monkeypatch.setattr(cms, "upload_dir", str(media_root))

    service = SimpleNamespace(upload_dir=support_dir, upload_max_size=1024 * 1024)
    app.dependency_overrides[get_current_admin] = lambda: _ADMIN
    app.dependency_overrides[get_support_service] = lambda: service
    yield media_root, service
    app.dependency_overrides.clear()


def _write_media(root, rel_path: str, data: bytes = _PNG):
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


@pytest.mark.asyncio
async def test_import_png_creates_token_file_and_meta(client: AsyncClient, media_env):
    media_root, service = media_env
    _write_media(media_root, "2026/12/update.png")

    resp = await client.post(
        "/api/support/attachments/from-media",
        json={"path": "2026/12/update.png"},
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["token"]
    assert data["media_type"] == "photo"
    assert data["mime_type"] == "image/png"
    assert data["original_name"] == "update.png"
    assert data["bytes"] == len(_PNG)
    assert len(data["sha256"]) == 64
    assert data["url"] == "/public/uploads/2026/12/update.png"

    token = data["token"]
    assert (service.upload_dir / f"up_{token}.png").is_file()
    meta = json.loads((service.upload_dir / f"up_{token}.json").read_text("utf-8"))
    assert meta["original_name"] == "update.png"
    assert meta["media_type"] == "photo"
    assert meta["mime_type"] == "image/png"
    assert meta["bytes"] == len(_PNG)


@pytest.mark.asyncio
async def test_import_accepts_public_upload_url(client: AsyncClient, media_env):
    """Фронт присылает path из GET /api/media — с префиксом /public/uploads/."""
    media_root, _service = media_env
    _write_media(media_root, "2026/12/update.png")

    resp = await client.post(
        "/api/support/attachments/from-media",
        json={"path": "/public/uploads/2026/12/update.png"},
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["url"] == "/public/uploads/2026/12/update.png"


@pytest.mark.asyncio
async def test_import_traversal_after_prefix_rejected(client: AsyncClient, media_env):
    media_root, service = media_env
    _write_media(media_root, "2026/12/update.png")

    resp = await client.post(
        "/api/support/attachments/from-media",
        json={"path": "/public/uploads/../../etc/passwd"},
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_MEDIA_PATH"
    assert not service.upload_dir.exists()


@pytest.mark.asyncio
async def test_import_traversal_rejected(client: AsyncClient, media_env):
    media_root, service = media_env

    resp = await client.post(
        "/api/support/attachments/from-media",
        json={"path": "../../etc/passwd"},
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_MEDIA_PATH"
    assert not service.upload_dir.exists()


@pytest.mark.asyncio
async def test_import_svg_unsupported(client: AsyncClient, media_env):
    media_root, _service = media_env
    _write_media(media_root, "bad.svg", b"<svg/>")

    resp = await client.post(
        "/api/support/attachments/from-media",
        json={"path": "bad.svg"},
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "UNSUPPORTED_MEDIA"


@pytest.mark.asyncio
async def test_import_missing_file_returns_404(client: AsyncClient, media_env):
    resp = await client.post(
        "/api/support/attachments/from-media",
        json={"path": "2026/12/missing.png"},
    )

    assert resp.status_code == 404
    assert resp.json()["code"] == "MEDIA_NOT_FOUND"


@pytest.mark.asyncio
async def test_import_too_large_returns_413(client: AsyncClient, media_env):
    media_root, service = media_env
    service.upload_max_size = 4
    _write_media(media_root, "big.png", b"0123456789")

    resp = await client.post(
        "/api/support/attachments/from-media",
        json={"path": "big.png"},
    )

    assert resp.status_code == 413
    assert resp.json()["code"] == "MEDIA_TOO_LARGE"
    assert not service.upload_dir.exists()
