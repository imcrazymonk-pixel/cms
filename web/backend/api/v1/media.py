"""Media API — list + upload + delete endpoints.

  GET  /api/media        → { success, data: [...] }  (walks uploads dir)
  POST /api/media/upload → { success, data: { path, url, name } }  (multipart)
  POST /api/media/delete → { success }
"""
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Request, UploadFile

from web.backend.api.deps import AdminUser, get_current_admin
from web.backend.core.config import get_cms_settings
from web.backend.core.errors import E, api_error
from web.backend.core.request_utils import json_body
from web.backend.core.support.media_files import guess_mime

router = APIRouter()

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
