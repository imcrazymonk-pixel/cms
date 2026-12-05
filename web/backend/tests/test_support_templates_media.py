"""Медиа в шаблонах ответов: media_* вычисляются сервером, svg/webp → 400.

Без БД: in-memory store + dependency_overrides (образец test_support_templates.py).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from httpx import AsyncClient

from web.backend.api.deps import AdminUser, get_current_admin
from web.backend.core.config import get_cms_settings
from web.backend.core.support.deps import get_support_service
from web.backend.core.support.store import templates as templates_store
from web.backend.main import app

_ADMIN = AdminUser(id=1, username="admin", role="admin", email="")
_NOW = datetime.now(timezone.utc)
_PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class FakeStore:
    def __init__(self):
        self._next = 1
        self.templates: dict[int, dict] = {}
        self.audits: list[dict] = []

    async def list_templates(self, q=None, category=None, limit=50, offset=0):
        items = sorted(self.templates.values(), key=lambda t: t["id"], reverse=True)
        return {"items": items[offset : offset + limit], "total": len(items)}

    async def get_template(self, template_id):
        return self.templates.get(int(template_id))

    async def create_template(
        self,
        *,
        shortcut,
        title,
        body,
        category=None,
        created_by=None,
        media_path=None,
        media_mime=None,
        media_name=None,
        media_type=None,
        media_size=None,
    ):
        if any(t["shortcut"] == shortcut for t in self.templates.values()):
            raise templates_store.TemplateExists(shortcut)
        template = {
            "id": self._next,
            "shortcut": shortcut,
            "title": title,
            "body": body,
            "category": category,
            "uses": 0,
            "created_by": created_by,
            "created_at": _NOW,
            "updated_at": _NOW,
            "media_path": media_path,
            "media_mime": media_mime,
            "media_name": media_name,
            "media_type": media_type,
            "media_size": media_size,
        }
        self._next += 1
        self.templates[template["id"]] = template
        return dict(template)

    async def update_template(self, template_id, **fields):
        template = self.templates.get(int(template_id))
        if template is None:
            return None
        for key, value in fields.items():
            if key == "shortcut" and any(
                t["id"] != int(template_id) and t["shortcut"] == value
                for t in self.templates.values()
            ):
                raise templates_store.TemplateExists(value)
            template[key] = value
        template["updated_at"] = _NOW
        return dict(template)

    async def delete_template(self, template_id):
        return self.templates.pop(int(template_id), None) is not None

    async def bump_template_use(self, template_id):
        template = self.templates.get(int(template_id))
        if template is None:
            return None
        template["uses"] += 1
        return {"id": template["id"], "uses": template["uses"]}

    async def insert_audit(self, **kwargs):
        self.audits.append(kwargs)
        return len(self.audits)


class FakeService:
    def __init__(self):
        self.store = FakeStore()
        self.upload_max_size = 1024 * 1024


@pytest.fixture
def media_templates_env(tmp_path, monkeypatch):
    media_root = tmp_path / "uploads"
    media_root.mkdir()
    cms = get_cms_settings()
    monkeypatch.setattr(cms, "upload_dir", str(media_root))

    service = FakeService()
    app.dependency_overrides[get_current_admin] = lambda: _ADMIN
    app.dependency_overrides[get_support_service] = lambda: service
    yield media_root, service
    app.dependency_overrides.clear()


def _write_media(root, rel_path: str, data: bytes = _PNG):
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _payload(**overrides):
    data = {
        "shortcut": "update",
        "title": "Обновление подписки",
        "body": "Подписка обновлена",
        "category": "billing",
    }
    data.update(overrides)
    return data


@pytest.mark.asyncio
async def test_create_template_with_media_fills_fields(
    client: AsyncClient, media_templates_env
):
    media_root, _service = media_templates_env
    _write_media(media_root, "2026/12/update.png")

    resp = await client.post(
        "/api/support/templates",
        json=_payload(media_path="2026/12/update.png"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["media_path"] == "2026/12/update.png"
    assert data["media_mime"] == "image/png"
    assert data["media_name"] == "update.png"
    assert data["media_type"] == "photo"
    assert data["media_size"] == len(_PNG)
    assert data["media_url"] == "/public/uploads/2026/12/update.png"


@pytest.mark.asyncio
async def test_create_template_accepts_public_upload_url(
    client: AsyncClient, media_templates_env
):
    """MediaPicker отдаёт path с префиксом /public/uploads/ — храним rel-путь."""
    media_root, _service = media_templates_env
    _write_media(media_root, "2026/12/update.png")

    resp = await client.post(
        "/api/support/templates",
        json=_payload(media_path="/public/uploads/2026/12/update.png"),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["media_path"] == "2026/12/update.png"
    assert data["media_url"] == "/public/uploads/2026/12/update.png"


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["bad.svg", "bad.webp"])
async def test_create_template_rejects_unsupported_media(
    client: AsyncClient, media_templates_env, filename
):
    media_root, service = media_templates_env
    _write_media(media_root, filename, b"data")

    resp = await client.post(
        "/api/support/templates",
        json=_payload(media_path=filename),
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_INPUT"
    assert service.store.templates == {}


@pytest.mark.asyncio
async def test_update_template_media_path_null_clears(
    client: AsyncClient, media_templates_env
):
    media_root, _service = media_templates_env
    _write_media(media_root, "2026/12/update.png")
    created = await client.post(
        "/api/support/templates",
        json=_payload(media_path="2026/12/update.png"),
    )
    template_id = created.json()["data"]["id"]

    resp = await client.put(
        f"/api/support/templates/{template_id}",
        json=_payload(media_path=None),
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["media_path"] is None
    assert data["media_mime"] is None
    assert data["media_url"] is None


@pytest.mark.asyncio
async def test_list_legacy_templates_without_media(client: AsyncClient, media_templates_env):
    await client.post("/api/support/templates", json=_payload())

    resp = await client.get("/api/support/templates")

    assert resp.status_code == 200
    item = resp.json()["data"]["items"][0]
    assert item["media_path"] is None
    assert item["media_url"] is None
