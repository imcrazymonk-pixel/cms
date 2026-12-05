"""Валидация файлов медиатеки для саппорта.

Общий модуль для ``api/v1/support/attachments.py`` (импорт файла медиатеки в
support-вложение) и ``api/v1/support/templates.py`` (медиа шаблона ответа):
единый allowlist расширений, защита от path traversal/symlink и вычисление
``media_type`` по расширению.

Ошибки — :class:`MediaRefError` с машинным ``code``:
``invalid_path``, ``not_found``, ``unsupported``, ``too_large``.
"""
from __future__ import annotations

import mimetypes
from dataclasses import dataclass
from pathlib import Path

# Telegram Bot API: фото/GIF/видео. svg/webp/аудио/документы шаблонам не нужны.
TEMPLATE_MEDIA_EXT = frozenset({"jpg", "jpeg", "png", "gif", "mp4"})
# Чат: allowlist совпадает с POST /api/support/attachments (svg намеренно нет).
SUPPORT_MEDIA_EXT = frozenset({
    "jpg", "jpeg", "png", "webp", "gif",
    "ogg", "mp3", "mp4",
    "pdf", "doc", "docx", "txt",
})

INVALID_PATH = "invalid_path"
NOT_FOUND = "not_found"
UNSUPPORTED = "unsupported"
TOO_LARGE = "too_large"

_MAX_PATH_LEN = 1024

# GET /api/media отдаёт публичные URL вида ``/public/uploads/<rel>``; принимаем
# и их, и «голый» относительный путь (внутри settings.upload_dir).
_PUBLIC_UPLOAD_PREFIXES = ("/public/uploads/", "public/uploads/")

# mimetypes на Windows не знает часть расширений (например .ogg) — держим
# детерминированный fallback, чтобы ответы API не зависели от реестра ОС.
_FALLBACK_MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "svg": "image/svg+xml",
    "mp4": "video/mp4",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "pdf": "application/pdf",
    "txt": "text/plain",
}

_PHOTO_EXT = frozenset({"jpg", "jpeg", "png", "webp"})
_AUDIO_EXT = frozenset({"mp3", "ogg"})
_VIDEO_EXT = frozenset({"mp4"})
_TEMPLATE_MEDIA_TYPES = frozenset({"photo", "animation", "video"})


class MediaRefError(ValueError):
    """Некорректная ссылка на файл медиатеки (код — в :attr:`code`)."""

    code: str

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class MediaRef:
    """Проверенная ссылка на файл внутри media root."""

    path: Path          # абсолютный путь к файлу
    rel_path: str       # нормализованный относительный путь через "/"
    ext: str            # расширение без точки
    mime_type: str
    media_type: str     # photo | animation | video | audio | document
    name: str           # имя файла
    size: int


def guess_mime(name: str) -> str:
    """MIME по имени файла с детерминированным fallback (не зависит от ОС)."""
    guessed = mimetypes.guess_type(name)[0]
    if guessed:
        return guessed
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return _FALLBACK_MIME.get(ext, "application/octet-stream")


def media_type_for_ext(ext: str) -> str:
    """``media_type`` по расширению (без точки, lower-case)."""
    if ext in _PHOTO_EXT:
        return "photo"
    if ext == "gif":
        return "animation"
    if ext in _VIDEO_EXT:
        return "video"
    if ext in _AUDIO_EXT:
        return "audio"
    return "document"


def _normalize_rel_path(rel_path: str) -> str:
    """Проверить относительный путь; вернуть его без обрезки пробелов внутри."""
    if not isinstance(rel_path, str):
        raise MediaRefError(INVALID_PATH)
    value = rel_path.strip()
    if not value or len(value) > _MAX_PATH_LEN:
        raise MediaRefError(INVALID_PATH)
    if "\x00" in value or "\\" in value:
        raise MediaRefError(INVALID_PATH)

    # Медиатека отдаёт ``/public/uploads/<rel>``: снимаем префикс до проверки
    # на абсолютный путь. ``..`` после префикса всё равно отсекается ниже.
    for prefix in _PUBLIC_UPLOAD_PREFIXES:
        if value.startswith(prefix):
            value = value[len(prefix):]
            break

    if not value or len(value) > _MAX_PATH_LEN:
        raise MediaRefError(INVALID_PATH)

    candidate_path = Path(value)
    # Абсолютный путь / Windows-drive ("C:foo") наружу не пускаем.
    if candidate_path.is_absolute() or candidate_path.drive:
        raise MediaRefError(INVALID_PATH)
    if value.startswith("/"):
        raise MediaRefError(INVALID_PATH)
    if any(part == ".." for part in value.split("/")):
        raise MediaRefError(INVALID_PATH)
    return value


def resolve_media_ref(
    media_root: str | Path,
    rel_path: str,
    *,
    max_bytes: int,
    for_template: bool = False,
) -> MediaRef:
    """Проверить ``rel_path`` внутри ``media_root`` и вернуть :class:`MediaRef`.

    Защита от обхода каталога (``..``), абсолютных путей, NUL, обратных
    слэшей и symlink-выхода за media root. Расширение проверяется по
    ``TEMPLATE_MEDIA_EXT`` (``for_template=True``) либо ``SUPPORT_MEDIA_EXT``.
    """
    value = _normalize_rel_path(rel_path)
    try:
        root = Path(media_root).resolve()
        candidate = (root / value).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise MediaRefError(INVALID_PATH) from exc

    try:
        relative = candidate.relative_to(root)
    except ValueError as exc:
        raise MediaRefError(INVALID_PATH) from exc

    if not candidate.is_file():
        raise MediaRefError(NOT_FOUND)

    ext = candidate.suffix.lower().lstrip(".")
    allowed = TEMPLATE_MEDIA_EXT if for_template else SUPPORT_MEDIA_EXT
    if not ext or ext not in allowed:
        raise MediaRefError(UNSUPPORTED)

    media_type = media_type_for_ext(ext)
    if for_template and media_type not in _TEMPLATE_MEDIA_TYPES:
        raise MediaRefError(UNSUPPORTED)

    try:
        size = candidate.stat().st_size
    except OSError as exc:
        raise MediaRefError(NOT_FOUND) from exc
    if size > max_bytes:
        raise MediaRefError(TOO_LARGE)

    mime_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    return MediaRef(
        path=candidate,
        rel_path=relative.as_posix(),
        ext=ext,
        mime_type=mime_type,
        media_type=media_type,
        name=candidate.name,
        size=size,
    )
