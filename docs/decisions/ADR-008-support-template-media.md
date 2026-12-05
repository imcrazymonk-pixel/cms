# ADR-008: Медиа в шаблонах ответов саппорта и общий MediaPicker

## Status

Accepted

## Date

2026-12-05

## Context

1. В `/admin/support` при прикреплении файла приходила ошибка `file: Field required`.
   Причина: axios-инстанс по умолчанию ставит `Content-Type: application/json`,
   а axios 1.20 при `FormData` + JSON-content-type сериализует FormData в JSON,
   поэтому FastAPI не видел multipart-поле `file`.
2. Владелец попросил, чтобы шаблоны ответов могли содержать медиа (картинка/GIF/видео),
   например стандартный шаблон «обновление подписки» с картинкой.
3. Медиа нужно выбирать из общей медиатеки CMS (`/admin/media`), а не только
   загружать с компьютера.

Ограничения: `support_attachment` привязан к `message_id` (`NOT NULL`), а upload-токен
живёт 24 ч и создаётся под конкретную отправку — хранить его в шаблоне нельзя.
Медиатека в CMS — файловая система без таблицы БД.

## Decision

### 1. Multipart — точечно

На каждом запросе с `FormData` явно указывать
`headers: { 'Content-Type': 'multipart/form-data' }`, не убирая глобальный
JSON-заголовок. Исправлены `support.ts:uploadAttachment` и `users.ts:uploadAvatar`;
`docs.ts`/`media.ts` уже были корректны.

### 2. Медиа шаблона хранится путём в медиатеке

В `support_template` добавлены nullable-колонки:
`media_path, media_mime, media_name, media_type, media_size`.
`media_path` — относительный путь внутри `settings.upload_dir`, стабильный
источник правды. `media_type` ограничен `photo|animation|video`.

DDL применяется inline в `core/support/schema.py` (`_TEMPLATE_MEDIA_SQL`), потому что
каталог `db/postgres/*` закрыт для записи агентам; DDL идемпотентен и выполняется
при каждом старте.

### 3. Импорт медиатеки в support-вложение

Новый `POST /api/support/attachments/from-media` принимает `{path}` (относительный
путь или `/public/uploads/<rel>`), проверяет traversal/symlink, allowlist и размер,
потоково копирует файл в `{upload_dir}/support/up_<token><ext>` + JSON-мету и
возвращает свежий `token`. Reply уже умеет `attachment_ids`, Outbox не менялся.

### 4. MediaPicker

Переиспользуемый `web/frontend/src/components/MediaPicker.tsx`: грид по
`mediaApi.list()`, фильтр по расширениям, загрузка с компьютера через
`mediaApi.upload`. Используется в редакторе шаблонов и композере чата.

### 5. Allowlist

- шаблоны: `jpg/jpeg/png` → photo, `gif` → animation, `mp4` → video;
- чат: существующий allowlist без `svg` (svg в медиатеке остаётся для сайта);
- медиатека расширена на `mp4/mp3/ogg`, лимит `MEDIA_MAX_MB` (default 50), потоковая запись.

## Alternatives Considered

### Хранить в шаблоне `support_attachment`/upload-токен
Rejected: токен одноразовый и живёт 24 ч; `support_attachment.message_id NOT NULL`.

### Копировать файл в support-storage при сохранении шаблона
Rejected: дублирование файлов, расход диска, рассинхронизация с медиатекой.

### Хранить BLOB в PostgreSQL
Rejected: медиатека уже файловая, большие видео, лишняя нагрузка на БД.

### Несколько медиа на шаблон в v1
Rejected для v1: один файл закрывает сценарий; при необходимости — отдельная
таблица `support_template_media(template_id, position, media_*)`.

## Consequences

- Шаблон хранит только путь: удаление файла из медиатеки даёт «медиа недоступно»,
  текст шаблона продолжает работать.
- При применении шаблона медиа импортируется в свежий upload-токен; при ошибке
  текст всё равно вставляется, показывается toast.
- Видео в шаблонах ограничено `SUPPORT_MEDIA_MAX_MB` (1..50, default 8);
  для видео на проде лимит нужно поднять до ~50 MB.
- SVG/WEBP не отправляются в Telegram как медиа шаблона (WEBP остаётся в чате).
- Контракты зафиксированы в `docs/CODEBASE_INDEX.md` (§1.14, §1.26, §3.8, §3.16, §3.16a).

## Ссылки

- План: `TASK.md`
- Индекс: `docs/CODEBASE_INDEX.md`
- Код: `web/backend/core/support/media_files.py`, `web/backend/api/v1/support/attachments.py`,
  `web/backend/api/v1/support/templates.py`, `web/frontend/src/components/MediaPicker.tsx`
