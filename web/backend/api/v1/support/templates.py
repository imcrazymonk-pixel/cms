"""Шаблоны ответов оператора (Этап C, C1).

Контракт: ``{success, data}``; ошибки — ``HTTPException`` с
``detail={success, error, code}`` и кодами из ``core/errors.py``.

* ``shortcut`` — ``^[a-z0-9][a-z0-9_-]{0,31}$``, уникален;
* дубль → ``409 TEMPLATE_EXISTS``;
* аудит ``template.create|template.update|template.delete`` пишет только
  ``shortcut`` (тело шаблона в журнал не попадает).
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from web.backend.api.deps import AdminUser, get_current_admin
from web.backend.core.errors import E
from web.backend.core.support import SupportService
from web.backend.core.support.audit import record as record_audit
from web.backend.core.support.deps import get_support_service
from web.backend.core.support.media_files import MediaRefError, resolve_media_ref
from web.backend.core.support.store import templates as templates_store

router = APIRouter()

_SHORTCUT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_RESOURCE = "support_template"
_DEFAULT_MAX_UPLOAD_SIZE = 8 * 1024 * 1024
_MEDIA_ERROR_MESSAGES = {
    "invalid_path": "недопустимый путь к файлу",
    "not_found": "файл не найден",
    "unsupported": "тип файла не поддерживается (jpg, jpeg, png, gif, mp4)",
    "too_large": "файл слишком большой",
}


class TemplateIn(BaseModel):
    """Поля создания/обновления шаблона."""

    shortcut: str = Field(..., min_length=1, max_length=32)
    title: str = Field(..., min_length=1, max_length=120)
    body: str = Field(..., min_length=1, max_length=4000)
    category: str | None = Field(None, max_length=64)
    media_path: str | None = Field(None, max_length=1024)


def _error(status_code: int, code: E, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"success": False, "error": message, "code": code.value},
    )


def _not_found() -> HTTPException:
    return _error(404, E.NOT_FOUND, "Template not found")


def _invalid(message: str) -> HTTPException:
    return _error(400, E.INVALID_INPUT, message)


def _conflict() -> HTTPException:
    return _error(409, E.TEMPLATE_EXISTS, "Template shortcut already exists")


def _validate_shortcut(shortcut: str) -> str:
    value = str(shortcut or "").strip()
    if not _SHORTCUT_RE.match(value):
        raise _invalid(
            "shortcut must match ^[a-z0-9][a-z0-9_-]{0,31}$"
        )
    return value


def _media_fields(media_path: str | None, service: SupportService) -> dict[str, Any]:
    """Вычислить ``media_*`` на сервере по файлу медиатеки.

    ``None`` очищает медиа; иначе файл проверяется через
    :func:`resolve_media_ref` (allowlist шаблонов, размер, traversal).
    """
    if media_path is None:
        return {
            "media_path": None,
            "media_mime": None,
            "media_name": None,
            "media_type": None,
            "media_size": None,
        }

    from web.backend.core.config import get_cms_settings

    max_bytes = service.upload_max_size or _DEFAULT_MAX_UPLOAD_SIZE
    ref = resolve_media_ref(
        get_cms_settings().upload_dir,
        media_path,
        max_bytes=max_bytes,
        for_template=True,
    )
    return {
        "media_path": ref.rel_path,
        "media_mime": ref.mime_type,
        "media_name": ref.name,
        "media_type": ref.media_type,
        "media_size": ref.size,
    }


def _media_error(exc: MediaRefError) -> HTTPException:
    message = _MEDIA_ERROR_MESSAGES.get(exc.code, "недопустимый файл")
    return _invalid(f"Медиа шаблона: {message}")


def _serialize(template: dict[str, Any]) -> dict[str, Any]:
    """Добавить публичный ``media_url`` к строке шаблона."""
    data = dict(template)
    media_path = data.get("media_path")
    data["media_url"] = (
        f"/public/uploads/{quote(str(media_path), safe='/')}" if media_path else None
    )
    return data


@router.get("/templates")
async def list_templates(
    q: str | None = Query(None, max_length=200),
    category: str | None = Query(None, max_length=64),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    admin: AdminUser = Depends(get_current_admin),
    service: SupportService = Depends(get_support_service),
):
    """Список шаблонов с поиском по shortcut/title/body и категорией."""
    try:
        data = await service.store.list_templates(
            q=q,
            category=category,
            limit=per_page,
            offset=(page - 1) * per_page,
        )
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    items = [_serialize(item) for item in data.get("items", [])]
    return {
        "success": True,
        "data": {**data, "items": items, "page": page, "per_page": per_page},
    }


@router.post("/templates")
async def create_template(
    payload: TemplateIn,
    admin: AdminUser = Depends(get_current_admin),
    service: SupportService = Depends(get_support_service),
):
    """Создать шаблон; дубль shortcut → 409."""
    shortcut = _validate_shortcut(payload.shortcut)
    media_fields: dict[str, Any] = {}
    if "media_path" in payload.model_fields_set:
        try:
            media_fields = _media_fields(payload.media_path, service)
        except MediaRefError as exc:
            raise _media_error(exc) from exc
    try:
        data = await service.store.create_template(
            shortcut=shortcut,
            title=payload.title,
            body=payload.body,
            category=payload.category,
            created_by=admin.id,
            **media_fields,
        )
    except templates_store.TemplateExists as exc:
        raise _conflict() from exc
    except ValueError as exc:
        raise _invalid(str(exc)) from exc

    await record_audit(
        service,
        actor_id=admin.id,
        action="template.create",
        resource=_RESOURCE,
        resource_id=str(data["id"]),
        payload={"shortcut": data.get("shortcut", shortcut)},
    )
    return {"success": True, "data": _serialize(data)}


@router.put("/templates/{template_id}")
async def update_template(
    template_id: int,
    payload: TemplateIn,
    admin: AdminUser = Depends(get_current_admin),
    service: SupportService = Depends(get_support_service),
):
    """Обновить шаблон целиком; отсутствие → 404, дубль shortcut → 409."""
    shortcut = _validate_shortcut(payload.shortcut)
    media_fields: dict[str, Any] = {}
    if "media_path" in payload.model_fields_set:
        try:
            media_fields = _media_fields(payload.media_path, service)
        except MediaRefError as exc:
            raise _media_error(exc) from exc
    try:
        data = await service.store.update_template(
            template_id,
            shortcut=shortcut,
            title=payload.title,
            body=payload.body,
            category=payload.category,
            **media_fields,
        )
    except templates_store.TemplateExists as exc:
        raise _conflict() from exc
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    if data is None:
        raise _not_found()

    await record_audit(
        service,
        actor_id=admin.id,
        action="template.update",
        resource=_RESOURCE,
        resource_id=str(template_id),
        payload={"shortcut": data.get("shortcut", shortcut)},
    )
    return {"success": True, "data": _serialize(data)}


@router.delete("/templates/{template_id}")
async def delete_template(
    template_id: int,
    admin: AdminUser = Depends(get_current_admin),
    service: SupportService = Depends(get_support_service),
):
    """Удалить шаблон; отсутствие → 404."""
    existing = await service.store.get_template(template_id)
    if existing is None:
        raise _not_found()
    deleted = await service.store.delete_template(template_id)
    if not deleted:
        raise _not_found()

    await record_audit(
        service,
        actor_id=admin.id,
        action="template.delete",
        resource=_RESOURCE,
        resource_id=str(template_id),
        payload={"shortcut": existing.get("shortcut")},
    )
    return {"success": True, "data": {"deleted": True}}


@router.post("/templates/{template_id}/use")
async def use_template(
    template_id: int,
    admin: AdminUser = Depends(get_current_admin),
    service: SupportService = Depends(get_support_service),
):
    """Отметить применение шаблона: ``uses = uses + 1``."""
    data = await service.store.bump_template_use(template_id)
    if data is None:
        raise _not_found()
    return {"success": True, "data": data}
