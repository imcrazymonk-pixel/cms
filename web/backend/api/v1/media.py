"""Media API — list + upload + delete + rename endpoints.

  GET  /api/media        → { success, data: [...] }  (walks uploads dir)
  POST /api/media/upload → { success, data: { path, url, name } }  (multipart)
  POST /api/media/delete → { success }
  POST /api/media/rename → { success, data: {path,url,name,size,modified,mime_type} }
"""
import logging
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Request, UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from web.backend.api.deps import AdminUser, get_current_admin
from web.backend.core.config import get_cms_settings
from web.backend.core.database import get_db
from web.backend.core.errors import E, api_error
from web.backend.core.request_utils import json_body
from web.backend.core.support.media_files import guess_mime

logger = logging.getLogger(__name__)

router = APIRouter()

_PUBLIC_UPLOAD_PREFIXES = ("/public/uploads/", "public/uploads/")

ALLOWED_EXTS = {
    "jpg", "jpeg", "png", "gif", "webp", "svg",
    "mp4", "mp3", "ogg",
}
DEFAULT_MEDIA_MAX_MB = 50
_CHUNK_SIZE = 1024 * 1024


def _media_max_bytes() -> int:
    """Лимит файла медиатеки: env ``MEDIA_MAX_MB`` (default 50 MB)."""
    raw = os.getenv("MEDIA_MAX_MB", str(DEFAULT_MEDIA_MAX_MB))
    try:
        megabytes = int(str(raw).strip())
    except (TypeError, ValueError):
        megabytes = DEFAULT_MEDIA_MAX_MB
    if megabytes <= 0:
        megabytes = DEFAULT_MEDIA_MAX_MB
    return megabytes * 1024 * 1024


class _MediaTooLarge(Exception):
    """Файл превысил ``MEDIA_MAX_MB`` — частичный файл уже удалён."""


async def _stream_to_file(src: UploadFile, dest: Path, max_bytes: int) -> int:
    """Потоково записать upload чанками; при превышении удалить частичный файл."""
    total = 0
    try:
        with dest.open("wb") as writer:
            while True:
                chunk = await src.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise _MediaTooLarge()
                writer.write(chunk)
    except BaseException:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return total


def safe_public_path(path: str) -> Optional[Path]:
    """Resolve `path` (e.g. '/public/uploads/x.jpg') inside PUBLIC_DIR.

    Returns None if the resolved path escapes PUBLIC_DIR (path traversal).
    """
    settings = get_cms_settings()
    public_dir = Path(settings.public_dir).resolve()
    rel = path[len("/public/"):] if path.startswith("/public/") else path.lstrip("/")
    candidate = (public_dir / rel).resolve()
    if candidate == public_dir or public_dir in candidate.parents:
        return candidate
    return None


def _media_rel_path(path: str) -> str:
    """Снять необязательный префикс ``/public/uploads/`` и вернуть rel-путь."""
    value = (path or "").strip()
    for prefix in _PUBLIC_UPLOAD_PREFIXES:
        if value.startswith(prefix):
            return value[len(prefix):]
    return value


def _rel_is_invalid(rel: str) -> bool:
    """Относительный путь небезопасен (traversal/абсолютный/NUL/backslash)."""
    if not rel or len(rel) > 1024:
        return True
    if "\x00" in rel or "\\" in rel:
        return True
    if rel.startswith("/"):
        return True
    candidate = Path(rel)
    if candidate.is_absolute() or candidate.drive:
        return True
    if any(part == ".." for part in rel.split("/")):
        return True
    return False


def _resolve_media_file(rel_or_public_path: str) -> Optional[Path]:
    """Разрешить файл внутри ``settings.upload_dir``; None если небезопасно/нет."""
    rel = _media_rel_path(rel_or_public_path)
    if _rel_is_invalid(rel):
        return None
    settings = get_cms_settings()
    base = Path(settings.upload_dir).resolve()
    candidate = (base / rel).resolve()
    if candidate == base or base not in candidate.parents:
        return None
    if not candidate.is_file():
        return None
    return candidate


def _safe_filename(raw: str, ext: str) -> str:
    """Санитизировать имя: пробелы → ``-``, только буквы/цифры/``_``/``-``/``.``.

    Пользовательское расширение отбрасывается, только если оно входит в
    ``ALLOWED_EXTS`` (``v1.2`` — это стем, а ``renamed.png`` — расширение).
    Всегда сохраняется ``ext`` исходного файла. Недопустимые символы
    (``/``, ``\\``, NUL) и пустой результат возвращают ``""``.
    """
    value = unicodedata.normalize("NFC", (raw or "").strip())
    if "\x00" in value or "/" in value or "\\" in value:
        return ""
    if "." in value:
        stem, _sep, suffix = value.rpartition(".")
        if suffix.lower() in ALLOWED_EXTS:
            value = stem

    chars: list[str] = []
    for ch in value:
        if ch.isspace():
            chars.append("-")
        elif ch.isalnum() or ch in ("_", "-", "."):
            chars.append(ch)
    base = re.sub(r"-+", "-", "".join(chars)).strip(" .")
    if base in ("", ".", ".."):
        return ""
    return f"{base}.{ext}" if ext else base


_REFERENCE_UPDATES: tuple[tuple[str, str], ...] = (
    (
        "posts",
        "UPDATE posts SET "
        "content = replace(replace(content, :old_pub, :new_pub), :old_pub_enc, :new_pub_enc), "
        "image = replace(replace(image, :old_pub, :new_pub), :old_pub_enc, :new_pub_enc)",
    ),
    (
        "pages",
        "UPDATE pages SET "
        "content = replace(replace(content, :old_pub, :new_pub), :old_pub_enc, :new_pub_enc)",
    ),
    (
        "widgets",
        "UPDATE widgets SET "
        "content = replace(replace(content, :old_pub, :new_pub), :old_pub_enc, :new_pub_enc)",
    ),
    (
        "settings",
        "UPDATE settings SET "
        "setting_value = replace(replace(setting_value, :old_pub, :new_pub), :old_pub_enc, :new_pub_enc)",
    ),
    (
        "support_template",
        "UPDATE support_template SET media_path = replace(media_path, :old_rel, :new_rel)",
    ),
)


async def _rewrite_media_references(
    db: AsyncSession, old_rel: str, new_rel: str
) -> None:
    """Best-effort замена ссылок на файл в БД (каждая таблица — savepoint).

    Контент-таблицы хранят публичный URL (сырой и percent-encoded), поэтому
    заменяем только ``/public/uploads/<rel>``; ``support_template.media_path``
    хранит bare rel-путь.
    """
    params = {
        "old_rel": old_rel,
        "new_rel": new_rel,
        "old_pub": f"/public/uploads/{old_rel}",
        "new_pub": f"/public/uploads/{new_rel}",
        "old_pub_enc": f"/public/uploads/{quote(old_rel)}",
        "new_pub_enc": f"/public/uploads/{quote(new_rel)}",
    }
    for table, sql in _REFERENCE_UPDATES:
        try:
            async with db.begin_nested():
                await db.execute(text(sql), params)
        except Exception as exc:  # noqa: BLE001 — отсутствие таблицы/колонки не критично
            logger.warning(
                "media rename: failed to rewrite %s references: %s", table, exc
            )
    await db.commit()


@router.get("/media")
async def list_media(admin: AdminUser = Depends(get_current_admin)):
    settings = get_cms_settings()
    base = Path(settings.upload_dir)

    files = []
    if base.is_dir():
        for root, _dirs, filenames in os.walk(base):
            for name in filenames:
                ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
                if ext not in ALLOWED_EXTS:
                    continue
                full = Path(root) / name
                try:
                    st = full.stat()
                except OSError:
                    continue
                rel = (Path("/public/uploads") / full.relative_to(base)).as_posix()
                files.append({
                    "path": rel,
                    "url": rel,
                    "name": name,
                    "size": st.st_size,
                    "modified": int(st.st_mtime),
                    "mime_type": guess_mime(name),
                })

    return {"success": True, "data": files}


@router.post("/media/upload")
async def upload_media(
    admin: AdminUser = Depends(get_current_admin),
    file: UploadFile | None = File(None),
    image: UploadFile | None = File(None),
    upload: UploadFile | None = File(None),
):
    src = file or image or upload
    if src is None or not src.filename:
        return api_error(400, E.INVALID_INPUT, "Файл не загружен")

    settings = get_cms_settings()
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)

    ext = src.filename.rsplit(".", 1)[-1].lower() if "." in src.filename else ""
    if ext not in ALLOWED_EXTS:
        return api_error(400, E.INVALID_INPUT, "Недопустимый тип файла")

    filename = (
        datetime.now().strftime("%Y%m%d_%H%M%S")
        + "_"
        + os.urandom(4).hex()
        + "."
        + ext
    )
    dest = upload_dir / filename
    try:
        size = await _stream_to_file(src, dest, _media_max_bytes())
    except _MediaTooLarge:
        return api_error(413, E.FILE_TOO_LARGE, "Файл слишком большой")

    rel = f"/public/uploads/{filename}"
    return {
        "success": True,
        "data": {
            "path": rel,
            "url": rel,
            "name": filename,
            "size": size,
            "mime_type": guess_mime(filename),
        },
    }


@router.post("/media/delete")
async def delete_media(
    request: Request,
    admin: AdminUser = Depends(get_current_admin),
):
    body = await json_body(request)
    path = str(body.get("path") or "")

    if path != "":
        full = safe_public_path(path)
        if full is not None and full.is_file():
            try:
                full.unlink()
            except OSError:
                pass

    return {"success": True}


@router.post("/media/rename")
async def rename_media(
    request: Request,
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    body = await json_body(request)
    raw_path = str(body.get("path") or "")
    raw_name = str(body.get("name") or "")

    rel = _media_rel_path(raw_path)
    if _rel_is_invalid(rel):
        return api_error(400, E.INVALID_INPUT, "Некорректный путь к файлу")

    src = _resolve_media_file(raw_path)
    if src is None:
        return api_error(404, E.NOT_FOUND, "Файл не найден")

    ext = src.suffix[1:] if src.suffix else ""
    new_name = _safe_filename(raw_name, ext)
    if not new_name:
        return api_error(400, E.INVALID_INPUT, "Некорректное имя файла")

    dest = src.parent / new_name
    if dest != src:
        if dest.exists():
            return api_error(
                409, E.ALREADY_EXISTS, "Файл с таким именем уже существует"
            )
        try:
            src.rename(dest)
        except OSError as exc:
            logger.warning("media rename: failed %s -> %s: %s", src, dest, exc)
            return api_error(500, E.INTERNAL_ERROR, "Не удалось переименовать файл")

    settings = get_cms_settings()
    base = Path(settings.upload_dir).resolve()
    old_rel = src.relative_to(base).as_posix()
    new_rel = dest.relative_to(base).as_posix()

    if old_rel != new_rel:
        try:
            await _rewrite_media_references(db, old_rel, new_rel)
        except Exception as exc:  # noqa: BLE001 — каскад не отменяет переименование
            logger.warning("media rename: reference rewrite failed: %s", exc)
            try:
                await db.rollback()
            except Exception:
                pass

    st = dest.stat()
    public = f"/public/uploads/{new_rel}"
    return {
        "success": True,
        "data": {
            "path": public,
            "url": public,
            "name": new_name,
            "size": st.st_size,
            "modified": int(st.st_mtime),
            "mime_type": guess_mime(new_name),
        },
    }
