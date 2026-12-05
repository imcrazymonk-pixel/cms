"""Медиатека: переименование файла (``POST /api/media/rename``)."""
from __future__ import annotations

import pytest
from httpx import AsyncClient

from web.backend.api.deps import AdminUser, get_current_admin
from web.backend.core.config import get_cms_settings
from web.backend.core.database import get_db
from web.backend.main import app

_ADMIN = AdminUser(id=1, username="admin", role="admin", email="")


class _AsyncNullContext:
    async def __aenter__(self):
        return None

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    """Минимальная async-заглушка AsyncSession для каскада ссылок."""

    def __init__(self) -> None:
        self.executed: list[tuple[str, dict | None]] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, stmt, params=None):
        self.executed.append((str(stmt), params))
        return None

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    def begin_nested(self):
        return _AsyncNullContext()


@pytest.fixture
def media_rename_env(tmp_path, monkeypatch):
    upload_root = tmp_path / "uploads"
    upload_root.mkdir()
    cms = get_cms_settings()
    monkeypatch.setattr(cms, "upload_dir", str(upload_root))
    session = _FakeSession()

    async def _override_get_db():
        yield session

    app.dependency_overrides[get_current_admin] = lambda: _ADMIN
    app.dependency_overrides[get_db] = _override_get_db
    app.state.media_rename_session = session
    yield upload_root
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_rename_sanitizes_name_and_moves_file(
    client: AsyncClient, media_rename_env
):
    upload_root = media_rename_env
    (upload_root / "a.jpg").write_bytes(b"jpeg-data")

    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/a.jpg", "name": "Баннер главный"},
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["name"] == "Баннер-главный.jpg"
    assert data["path"] == "/public/uploads/Баннер-главный.jpg"
    assert data["url"] == data["path"]
    assert data["size"] == len(b"jpeg-data")
    assert data["mime_type"] == "image/jpeg"
    assert not (upload_root / "a.jpg").exists()
    assert (upload_root / "Баннер-главный.jpg").read_bytes() == b"jpeg-data"


@pytest.mark.asyncio
async def test_rename_keeps_source_extension(client: AsyncClient, media_rename_env):
    upload_root = media_rename_env
    (upload_root / "a.jpg").write_bytes(b"jpeg-data")

    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/a.jpg", "name": "renamed.png"},
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["name"] == "renamed.jpg"
    assert (upload_root / "renamed.jpg").is_file()


@pytest.mark.asyncio
async def test_rename_collision_returns_409(client: AsyncClient, media_rename_env):
    upload_root = media_rename_env
    (upload_root / "a.jpg").write_bytes(b"a")
    (upload_root / "b.jpg").write_bytes(b"b")

    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/a.jpg", "name": "b.jpg"},
    )

    assert resp.status_code == 409
    payload = resp.json()
    assert payload["success"] is False
    assert payload["code"] == "ALREADY_EXISTS"
    assert (upload_root / "a.jpg").read_bytes() == b"a"
    assert (upload_root / "b.jpg").read_bytes() == b"b"


@pytest.mark.asyncio
async def test_rename_rejects_traversal(client: AsyncClient, media_rename_env):
    resp = await client.post(
        "/api/media/rename",
        json={"path": "../../etc/passwd", "name": "hacked"},
    )

    assert resp.status_code == 400
    payload = resp.json()
    assert payload["success"] is False
    assert payload["code"] == "INVALID_INPUT"


@pytest.mark.asyncio
async def test_rename_rejects_empty_name(client: AsyncClient, media_rename_env):
    upload_root = media_rename_env
    (upload_root / "a.jpg").write_bytes(b"a")

    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/a.jpg", "name": "   "},
    )

    assert resp.status_code == 400
    payload = resp.json()
    assert payload["success"] is False
    assert payload["code"] == "INVALID_INPUT"
    assert (upload_root / "a.jpg").is_file()


@pytest.mark.asyncio
async def test_rename_missing_file_returns_404(client: AsyncClient, media_rename_env):
    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/missing.jpg", "name": "renamed"},
    )

    assert resp.status_code == 404
    payload = resp.json()
    assert payload["success"] is False
    assert payload["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_rename_dotted_stem_is_not_an_extension(
    client: AsyncClient, media_rename_env
):
    upload_root = media_rename_env
    (upload_root / "a.jpg").write_bytes(b"jpeg-data")

    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/a.jpg", "name": "v1.2"},
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["name"] == "v1.2.jpg"
    assert (upload_root / "v1.2.jpg").is_file()


@pytest.mark.asyncio
async def test_rename_rejects_slash_in_name(client: AsyncClient, media_rename_env):
    upload_root = media_rename_env
    (upload_root / "a.jpg").write_bytes(b"a")

    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/a.jpg", "name": "foo/bar"},
    )

    assert resp.status_code == 400
    payload = resp.json()
    assert payload["success"] is False
    assert payload["code"] == "INVALID_INPUT"
    assert (upload_root / "a.jpg").read_bytes() == b"a"
    assert not (upload_root / "foo").exists()


@pytest.mark.asyncio
async def test_cascade_posts_uses_public_url_only(
    client: AsyncClient, media_rename_env
):
    upload_root = media_rename_env
    (upload_root / "a.jpg").write_bytes(b"a")

    resp = await client.post(
        "/api/media/rename",
        json={"path": "/public/uploads/a.jpg", "name": "banner"},
    )

    assert resp.status_code == 200
    session = app.state.media_rename_session
    posts_statements = [
        (sql, params)
        for sql, params in session.executed
        if "UPDATE posts" in sql
    ]
    assert posts_statements, "posts cascade was not executed"
    for sql, params in posts_statements:
        assert ":old_rel" not in sql
        assert ":old_pub" in sql
        assert ":old_pub_enc" in sql
        assert params["old_pub"] == "/public/uploads/a.jpg"
        assert params["new_pub"] == "/public/uploads/banner.jpg"
