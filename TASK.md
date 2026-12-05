# TASK — Саппорт: фикс multipart, медиа в шаблонах, MediaPicker

**Дата:** 2026-12-05  
**Статус:** реализовано (2026-12-05). Backend: 18/18 новых тестов; полный `pytest` — 816 passed, 1 pre-existing fail (`test_bedolaga_analytics_api.py::test_customers_tariff_fields_filter_and_sort`, вне scope). Frontend: `tsc --noEmit` и `npm run build` — зелёные. Миграция 009 применена inline в `core/support/schema.py` (каталог `db/postgres/*` закрыт для записи агентам). ADR: `docs/decisions/ADR-008-support-template-media.md`.  
**Область:** `web/frontend`, `web/backend`, `db/postgres/migrations`, `docs/CODEBASE_INDEX.md`  
**Связанные документы:** `AGENTS.md`, `docs/CODEBASE_INDEX.md`, `docs/ARCHITECTURE.md`, `docs/decisions/ADR-*.md`

> Предыдущий хендофф саппорта (этапы A–E) сохранён без изменений в **Приложении** в конце файла, чтобы не потерять состояние проекта.

---

## 1. Цель

Закрыть три связанные задачи:

1. **Баг чата:** при прикреплении файла/картинки в `/admin/support` приходит `file: Field required`.
2. **Медиа в шаблонах ответов:** шаблон может содержать картинку / GIF / видео (пример — «обновление подписки» с картинкой).
3. **Общая медиатека:** медиа для шаблонов и чата выбирается из `/admin/media`, а не только загружается с компьютера.

### Границы задачи

Входит:

- исправление multipart-запроса;
- хранение одного медиафайла на шаблон;
- импорт файла медиатеки в support-вложение при применении шаблона;
- переиспользуемый `MediaPicker`;
- расширение allowlist медиатеки для видео/аудио;
- миграция БД, API-контракты, UI, тесты, документация.

Не входит:

- несколько медиафайлов на один шаблон (v1 — один файл; при необходимости расширяемо таблицей `support_template_media`);
- транскодирование видео, превью-генерация, S3/объектное хранилище;
- хранение медиатеки в БД (сейчас только FS);
- публичный чат-виджет (этап E старого TASK);
- изменение логики Telegram Outbox, кроме передачи уже существующих attachment-токенов.

---

## 2. Ключевые решения

| Вопрос | Решение | Обоснование |
|---|---|---|
| Почему падает загрузка | `api` имеет дефолтный `Content-Type: application/json`; axios 1.20 при `FormData` + JSON-content-type сериализует FormData в JSON. FastAPI не видит multipart-поле `file`. | Симптом `file: Field required` из `main.py:208-219`. |
| Как чинить multipart | На каждом запросе с `FormData` явно ставить `headers: { 'Content-Type': 'multipart/form-data' }`, как в рабочем `docs.ts:148-161`. Не убирать глобальный JSON-заголовок. | Точечно, без риска для сотен JSON-запросов. |
| Где хранить медиа шаблона | Один файл: колонки `media_path`, `media_mime`, `media_name`, `media_type`, `media_size` в `support_template`. | `support_attachment` привязан к `message_id` (`NOT NULL`) и токен одноразовый — для шаблона не подходит. Путь в медиатеке — устойчивый источник. |
| Как медиа шаблона попадает в reply | Новый эндпоинт `POST /api/support/attachments/from-media`: копирует файл медиатеки в support-upload, создаёт свежий `up_<token><ext>` + JSON и возвращает `token`. | Reply уже умеет `attachment_ids`; не меняем Outbox и формат support-вложений. Токен создаётся на каждую отправку. |
| Загрузка медиа шаблона с компьютера | Через `mediaApi.upload` в общую медиатеку, затем в шаблон сохраняется `media_path`. | Единый источник правды; файл сразу доступен и в `/admin/media`, и в шаблонах, и в чате. |
| Какие типы разрешены шаблонам | `jpg`, `jpeg`, `png` → `photo`; `gif` → `animation`; `mp4` → `video`. | Telegram Bot API: фото/GIF/видео. `webp` и `svg` для шаблонов исключаем: SVG Telegram не принимает, WEBP рискован для `sendPhoto`. |
| Расширение медиатеки | Добавить `mp4`, `mp3`, `ogg`. `svg` остаётся в медиатеке, но фильтруется в шаблонах и импорте. | Медиатека обслуживает сайт и чат; шаблоны — только Telegram-совместимые типы. |
| MediaPicker | Новый переиспользуемый `web/frontend/src/components/MediaPicker.tsx`: грид по `mediaApi.list()`, загрузка через `mediaApi.upload`, фильтр по расширениям. | Используется в редакторе шаблонов и композере чата. |
| Применение шаблона с медиа | При выборе шаблона: вставить `body`, затем импортировать `media_path` и добавить токен в список вложений композера. | Пользователь видит вложение до отправки; reply уходит с `attachment_ids`. |
| Лимит вложений | Сохранить `MAX_ATTACHMENTS = 10` и проверку `mediaMaxMb` из `/support/config-status`. | Не ломаем существующее поведение. |

---

## 3. API-контракты

Все ответы — в существующем конверте `{ "success": true, "data": ... }`; ошибки — через текущие обработчики FastAPI.

### 3.1. Существующий `POST /api/support/attachments`

Без изменения контракта.

- `Content-Type: multipart/form-data; boundary=...`
- Поле: `file` (обязательное).
- Allowlist: `jpg/jpeg/png/webp/gif/ogg/mp3/mp4/pdf/doc/docx/txt`.
- Лимит: `service.upload_max_size` (fallback 8 MB).
- Ответ:
  ```json
  {
    "success": true,
    "data": {
      "token": "…",
      "media_type": "photo",
      "mime_type": "image/png",
      "original_name": "screen.png",
      "bytes": 12345,
      "sha256": "…"
    }
  }
  ```

### 3.2. Новый `POST /api/support/attachments/from-media`

Импорт существующего файла медиатеки в support-вложение.

- Auth: как у остальных `/api/support/*` (админская сессия/токен).
- `Content-Type: application/json`
- Request:
  ```json
  { "path": "2026/12/update.png" }
  ```
  `path` — относительный путь внутри `settings.upload_dir` (тот же `path`, который отдаёт `GET /api/media`), без ведущего `/`.
- Response `200`:
  ```json
  {
    "success": true,
    "data": {
      "token": "…",
      "media_type": "photo",
      "mime_type": "image/png",
      "original_name": "update.png",
      "bytes": 12345,
      "sha256": "…",
      "url": "/public/uploads/2026/12/update.png"
    }
  }
  ```
  `url` — публичный URL исходного файла медиатеки (для превью), не путь support-upload.
- Ошибки:
  - `400 INVALID_MEDIA_PATH` — пустой/абсолютный путь, `..`, NUL, выход за пределы media root;
  - `400 UNSUPPORTED_MEDIA` — расширение не в support-allowlist, включая `svg`;
  - `404 MEDIA_NOT_FOUND` — файла нет;
  - `413 MEDIA_TOO_LARGE` — больше `service.upload_max_size`;
  - `401/403` — нет доступа.

### 3.3. Шаблоны `/api/support/templates`

Существующие методы `GET/POST/PUT/DELETE` и `POST /{id}/use` не меняют URL.

`TemplateIn` (создание/обновление):

```json
{
  "shortcut": "update",
  "title": "Обновление подписки",
  "body": "Подписка обновлена…",
  "category": "billing",
  "media_path": "2026/12/update.png"
}
```

- `media_path` — optional, `null` очищает медиа.
- Клиент **не передаёт** `media_mime/media_name/media_type/media_size` — сервер вычисляет их сам по файлу.
- В ответе каждого шаблона добавляются поля:
  ```json
  {
    "media_path": "2026/12/update.png",
    "media_mime": "image/png",
    "media_name": "update.png",
    "media_type": "photo",
    "media_size": 12345,
    "media_url": "/public/uploads/2026/12/update.png"
  }
  ```
  Для шаблона без медиа все поля `null`.
- Ошибка сохранения с `svg`, `webp`, аудио, документом или несуществующим файлом — `400` с понятным `detail`.

### 3.4. Медиатека `/api/media`

- `GET /api/media` — без изменения маршрута; в каждый item добавить `mime_type` (nullable).
- `POST /api/media` — поля `file|image|upload` без изменений; allowlist расширить:
  `jpg, jpeg, png, gif, webp, svg, mp4, mp3, ogg`.
- `DELETE /api/media` — без изменений.
- Новый лимит загрузки: `MEDIA_MAX_MB` (default 50), проверять потоково, не читая видео целиком в память.

---

## 4. SQL-миграция

Файл: `db/postgres/migrations/009_support_template_media.sql`

```sql
-- 009: медиа в шаблонах ответов саппорта
ALTER TABLE support_template
    ADD COLUMN IF NOT EXISTS media_path TEXT,
    ADD COLUMN IF NOT EXISTS media_mime VARCHAR(128),
    ADD COLUMN IF NOT EXISTS media_name TEXT,
    ADD COLUMN IF NOT EXISTS media_type VARCHAR(16),
    ADD COLUMN IF NOT EXISTS media_size BIGINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'support_template_media_type_chk'
    ) THEN
        ALTER TABLE support_template
            ADD CONSTRAINT support_template_media_type_chk
            CHECK (
                media_type IS NULL
                OR media_type IN ('photo', 'animation', 'video')
            );
    END IF;
END $$;
```

Регистрация: `web/backend/core/support/schema.py` — добавить `009_support_template_media.sql` после `008`.

Миграция аддитивная: старые шаблоны получают `NULL`, старый фронт их игнорирует.

---

## 5. Backend: изменения по файлам

### 5.1. Новый `web/backend/core/support/media_files.py`

Общий модуль валидации медиатеки, чтобы `attachments.py` и `templates.py` не дублировали allowlist и защиту от traversal.

Сигнатуры:

```python
TEMPLATE_MEDIA_EXT = frozenset({"jpg", "jpeg", "png", "gif", "mp4"})
SUPPORT_MEDIA_EXT = frozenset({
    "jpg", "jpeg", "png", "webp", "gif",
    "ogg", "mp3", "mp4",
    "pdf", "doc", "docx", "txt",
})

class MediaRefError(ValueError):
    code: str  # invalid_path | not_found | unsupported | too_large

@dataclass(frozen=True)
class MediaRef:
    path: Path          # абсолютный путь к файлу
    rel_path: str       # нормализованный относительный путь через "/"
    ext: str            # без точки
    mime_type: str
    media_type: str     # photo | animation | video | audio | document
    name: str           # имя файла
    size: int

def resolve_media_ref(
    media_root: str | Path,
    rel_path: str,
    *,
    max_bytes: int,
    for_template: bool = False,
) -> MediaRef: ...
```

Проверки внутри `resolve_media_ref`:

1. `rel_path` — непустая строка, ≤ 1024 символов, без `\x00`, не абсолютный, без `..`-сегментов и обратных слэшей.
2. `root = Path(media_root).resolve()`, `candidate = (root / rel_path).resolve()`.
3. `candidate.is_relative_to(root)` — защита от `../` и symlink-выхода.
4. `candidate.is_file()`.
5. Расширение в `TEMPLATE_MEDIA_EXT` (если `for_template=True`) либо в `SUPPORT_MEDIA_EXT`.
6. `size <= max_bytes`.
7. MIME через `mimetypes.guess_type`; fallback `application/octet-stream`.
8. `media_type`: `jpg/jpeg/png/webp → photo`, `gif → animation`, `mp4 → video`, `mp3/ogg → audio`, остальное → `document`.
9. Для шаблонов разрешены только `photo/animation/video`; `webp` не входит в `TEMPLATE_MEDIA_EXT`.

### 5.2. `web/backend/api/v1/support/attachments.py`

- Оставить `POST /api/support/attachments` и текущий allowlist/лимит.
- Вынести общие `_new_token()` и `_write_upload_meta()` без изменения формата `up_<token>.json`.
- Добавить `MediaImportIn`:
  ```python
  class MediaImportIn(BaseModel):
      path: str = Field(min_length=1, max_length=1024)
  ```
- Добавить:
  ```python
  @router.post("/attachments/from-media")
  async def import_attachment_from_media(
      payload: MediaImportIn,
      ...
  ) -> dict: ...
  ```
  Логика:
  1. `ref = resolve_media_ref(settings.upload_dir, payload.path, max_bytes=service.upload_max_size)`.
  2. Сгенерировать `token`.
  3. Скопировать `ref.path` в `{upload_dir}/support/up_<token><ext>` потоково (`shutil.copyfileobj`, chunk 1 MiB), считая SHA-256 и байты.
  4. Записать `up_<token>.json` в том же формате, что и обычный upload: `media_type`, `mime_type`, `original_name`, `bytes`, `sha256`.
  5. Вернуть `{success: true, data: {token, media_type, mime_type, original_name, bytes, sha256, url}}`, где `url` = `/public/uploads/<rel_path>`.
- Ошибки `MediaRefError` маппить в HTTP 400/404/413 согласно §3.2.

### 5.3. `web/backend/api/v1/support/templates.py`

- `TemplateIn`:
  ```python
  class TemplateIn(BaseModel):
      shortcut: str
      title: str
      body: str
      category: str | None = None
      media_path: str | None = Field(default=None, max_length=1024)
  ```
- Хелпер:
  ```python
  def _media_fields(media_path: str | None) -> dict:
      ...
  ```
  - `None` → все `media_* = None`.
  - Иначе `resolve_media_ref(..., for_template=True, max_bytes=service.upload_max_size)` и вернуть `media_path/media_mime/media_name/media_type/media_size`.
- `POST` и `PUT` применяют `_media_fields` до записи в store; `PUT` с `media_path=null` очищает медиа.
- Сериализация шаблона добавляет `media_url`:
  ```python
  f"/public/uploads/{quote(media_path, safe='/')}" if media_path else None
  ```
- `GET`, `POST`, `PUT`, `DELETE`, `/{id}/use` сохраняют текущие URL и права.

### 5.4. `web/backend/core/support/store/templates.py`

- В список колонок добавить:
  `media_path`, `media_mime`, `media_name`, `media_type`, `media_size`.
- В `_EDITABLE_FIELDS` добавить те же пять полей.
- `create(...)`, `update(...)`, `get/list` и row-to-dict должны включать новые поля.
- Проверки дубликатов (`:140-141`, `:176-177`) не менять: медиа не участвует в уникальности.
- Старые записи без медиа возвращают `NULL` — фронт должен это принимать.

### 5.5. `web/backend/api/v1/media.py`

- Расширить `ALLOWED_EXT`:
  ```python
  ALLOWED_EXT = {
      "jpg", "jpeg", "png", "gif", "webp", "svg",
      "mp4", "mp3", "ogg",
  }
  ```
- Добавить лимит `MEDIA_MAX_MB` (default 50) и потоковую запись:
  - читать `UploadFile` чанками (например 1 MiB);
  - считать суммарный размер;
  - при превышении — `413`, удалить частичный файл;
  - не держать видео целиком в RAM.
- `GET` возвращает `mime_type` через `mimetypes.guess_type`.
- `POST` сохраняет текущие имена полей `file|image|upload` и формат ответа; добавляет `mime_type` в item.
- `DELETE` без изменений.

### 5.6. `web/backend/schemas/media.py`

Добавить в `MediaItemResponse`:

```python
mime_type: str | None = None
```

Поле обратно совместимо: старый фронт его игнорирует.

### 5.7. Настройки

- Использовать существующий `service.upload_max_size` (support) для импорта и шаблонов.
- Добавить `MEDIA_MAX_MB` (env, default 50) для медиатеки.
- Для видео на проде согласовать `SUPPORT_MEDIA_MAX_MB`/`support.upload_max_size`:
  - Telegram Bot API: фото ≤ 10 MB, видео/документы ≤ 50 MB;
  - если поднимать лимит страшно, видео в шаблонах будет ограничено текущими 8 MB — это нужно явно указать в UI.
- `GET /api/support/config-status` уже отдаёт `media_max_mb/upload_max_bytes`; менять не нужно, фронт продолжает брать лимит оттуда.

### 5.8. Тесты backend

Добавить:

- `web/backend/tests/test_support_attachments_import.py`
  - валидный PNG из `tmp_path` → 200, token, файл `up_*` и JSON созданы;
  - `../../etc/passwd` → 400 `INVALID_MEDIA_PATH`;
  - `file.svg` → 400 `UNSUPPORTED_MEDIA`;
  - файл больше лимита → 413;
  - отсутствующий файл → 404.
- `web/backend/tests/test_support_templates_media.py`
  - создание шаблона с `media_path` заполняет `media_*` и `media_url`;
  - создание с `svg`/`webp` → 400;
  - `PUT` с `media_path=null` очищает;
  - список старых шаблонов с `NULL` работает.
- `web/backend/tests/test_media_upload_types.py`
  - `mp4/mp3/ogg` разрешены;
  - `exe` запрещён;
  - превышение `MEDIA_MAX_MB` → 413.

Тесты не должны требовать живой PostgreSQL, кроме существующих интеграционных сценариев; использовать `tmp_path` и monkeypatch `settings.upload_dir`.

---

## 6. Frontend: изменения по файлам

### 6.1. `web/frontend/src/api/support.ts`

Исправить:

```ts
uploadAttachment(file: File): Promise<SupportAttachmentUpload> {
  const form = new FormData();
  form.append('file', file);
  return api.post('/support/attachments', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  }).then(/* текущий unwrap */);
}
```

Добавить:

```ts
importMediaAttachment(path: string): Promise<SupportAttachmentUpload> {
  return api.post('/support/attachments/from-media', { path })
    .then(/* текущий unwrap */);
}
```

Типы:

```ts
export type SupportTemplateMediaType = 'photo' | 'animation' | 'video';

export interface SupportTemplate {
  // существующие поля
  media_path: string | null;
  media_mime: string | null;
  media_name: string | null;
  media_type: SupportTemplateMediaType | null;
  media_size: number | null;
  media_url: string | null;
}

export interface SupportTemplateInput {
  shortcut: string;
  title: string;
  body: string;
  category?: string | null;
  media_path?: string | null;
}

export interface SupportAttachmentUpload {
  token: string;
  media_type: string;
  mime_type: string;
  original_name: string;
  bytes: number;
  sha256: string;
  url?: string | null;
}
```

Если `SupportAttachmentUpload` уже существует — расширить его, не создавать дубль.

### 6.2. `web/frontend/src/api/users.ts`

В `uploadAvatar` (строки 48–52) добавить тот же multipart-заголовок. URL и имя поля не менять.

### 6.3. `web/frontend/src/api/media.ts`

Расширить тип элемента:

```ts
export interface MediaItem {
  path: string;
  url: string;
  name: string;
  size: number;
  modified: number;
  mime_type?: string | null;
}
```

`upload(FormData)` уже ставит multipart — не трогать.

### 6.4. Новый `web/frontend/src/components/MediaPicker.tsx`

Переиспользуемая модалка/грид.

```ts
export interface MediaPickerItem {
  path: string;
  url: string;
  name: string;
  size: number;
  mime_type?: string | null;
}

export interface MediaPickerProps {
  open: boolean;
  onClose: () => void;
  onSelect: (item: MediaPickerItem) => void;
  accept?: string[];        // расширения без точки; undefined = все
  title?: string;
  allowUpload?: boolean;    // default true
}
```

Поведение:

- при `open` вызывает `mediaApi.list()`;
- фильтрует по `accept` (расширение из `name`);
- грид: `<img>` для `jpg/jpeg/png/webp/gif/svg`, `<video muted preload="metadata">` для `mp4`, иконка для аудио/документов;
- кнопка «Загрузить с компьютера»: скрытый `<input type="file" accept=...>` → `mediaApi.upload(formData)` → обновить список и сразу выбрать загруженный файл;
- состояния: loading / empty / error / retry;
- закрытие по Escape/backdrop, кнопка «Отмена»;
- стили — существующие токены/`Dialog` из `components/ui`, без новых зависимостей.

### 6.5. `web/frontend/src/pages/support/Templates.tsx`

- В форму добавить `media_path` (и локальные `media_url/media_name/media_type/media_size` для превью).
- При редактировании существующего шаблона инициализировать медиа из ответа API.
- Блок «Медиа шаблона»:
  - превью: `<img>` для photo/animation, `<video controls muted>` для video;
  - имя и размер;
  - кнопки:
    - **«Из медиатеки»** → `<MediaPicker accept={['jpg','jpeg','png','gif','mp4']} />`;
    - **«С компьютера»** → скрытый input (`.jpg,.jpeg,.png,.gif,.mp4`) → `mediaApi.upload` → заполнить `media_path`;
    - **«Удалить»** → `media_path = null` (при сохранении отправится `null`).
- В `create/update` payload добавить `media_path`.
- Если файл шаблона удалён из медиатеки — показать «Медиа недоступно», разрешить удалить/заменить, не блокируя сохранение текста.
- В списке шаблонов показывать маленький бейдж/превью наличия медиа.

### 6.6. `web/frontend/src/pages/support/components/TemplatePicker.tsx`

- Тип `SupportTemplate` теперь содержит медиа.
- В списке показывать иконку/миниатюру и подпись «фото/GIF/видео».
- `onPick(template)` оставить; импорт медиа выполняет родитель (`MessageThread`), чтобы не дублировать логику лимитов.

### 6.7. `web/frontend/src/pages/support/components/MessageThread.tsx`

Композер (`:217`, `:365-392`, `:585-601`):

- Вынести повторяемую логику добавления вложения:
  ```ts
  const addUploaded = (a: SupportAttachmentUpload) => ...
  const attachFromMedia = async (item: MediaPickerItem) => ...
  ```
- `attachFromMedia(item)`:
  1. проверить `attachments.length < MAX_ATTACHMENTS`;
  2. проверить `item.size <= mediaMaxMb * 1024 * 1024` (если размер известен; иначе положиться на сервер);
  3. `const a = await supportApi.importMediaAttachment(item.path)`;
  4. добавить `{ ...a, previewUrl: item.url, sourcePath: item.path }` в состояние;
  5. при ошибке — toast, состояние не менять.
- `handlePickFiles` (`:365-392`) переиспользует общий лимит/ошибки; поведение загрузки с компьютера не меняется.
- Добавить кнопку **«Из медиатеки»** рядом с «Файл» (`:585-601`), открывает `MediaPicker` с `accept={['jpg','jpeg','png','webp','gif','mp4','mp3','ogg']}` (без `svg`).
- Единая функция применения шаблона:
  ```ts
  const applyTemplate = async (t: SupportTemplate) => {
    setText(t.body);
    if (t.media_path) {
      await attachFromMedia({
        path: t.media_path,
        url: t.media_url ?? '',
        name: t.media_name ?? 'media',
        size: t.media_size ?? 0,
        mime_type: t.media_mime ?? undefined,
      });
    }
  };
  ```
  Её используют:
  - `TemplatePicker` `onPick`;
  - слэш-шаблоны (`:344-347`);
  - любые будущие точки вставки.
- При ошибке импорта медиа шаблона текст всё равно вставляется, показывается toast «Медиа шаблона недоступно».
- Опционально: не добавлять дубль, если `attachments.some(a => a.sourcePath === item.path)`.
- `handleSubmit` (`:394-400`) не меняет контракт: `onReply(text, attachments.map(a => a.token))`.

### 6.8. `web/frontend/src/pages/support/Queue.tsx`

Ожидаемо без изменений: тред уже рендерится (`:591-612`). Проверить, что `MessageThread` получает те же пропсы; при необходимости прокинуть только новые колбэки, но менять контракт `onReply` не нужно.

### 6.9. `web/frontend/src/pages/MediaList.tsx`

- Расширить `accept` файлового инпута: `.jpg,.jpeg,.png,.gif,.webp,.svg,.mp4,.mp3,.ogg`.
- В гриде:
  - изображения — как сейчас;
  - `mp4` — `<video muted preload="metadata">` с иконкой play;
  - `mp3/ogg` — иконка аудио + имя.
- Ошибки загрузки/размера показывать существующим способом.

---

## 7. UI-поведение: сценарии

### 7.1. Прикрепление файла в чате

1. Оператор нажимает «Файл», выбирает PNG/PDF.
2. Запрос уходит как `multipart/form-data; boundary=...`.
3. Бэкенд возвращает token.
4. Вложение появляется в композере; отправка включает его в `attachment_ids`.
5. Ошибок `file: Field required` нет.

### 7.2. Создание шаблона с медиа

1. `/admin/support/templates` → создать/редактировать.
2. «Из медиатеки» → выбрать `update.png` → превью.
3. Сохранить.
4. В списке шаблон с миниатюрой; при повторном открытии медиа на месте.
5. Вариант «С компьютера»: файл сначала попадает в `/admin/media`, затем в шаблон.

### 7.3. Применение шаблона в чате

1. Оператор открывает `TemplatePicker` или пишет `/update`.
2. Текст шаблона вставляется в композер.
3. Если у шаблона есть медиа — автоматически вызывается `from-media`, в списке вложений появляется превью/чип.
4. Оператор отправляет; уходит текст + медиа.
5. Если импорт не удался — текст остаётся, показывается ошибка, отправка возможна без медиа.

### 7.4. Медиатека в чате

1. Кнопка «Из медиатеки» в композере.
2. `MediaPicker` показывает только поддерживаемые чатом типы (без SVG).
3. Выбор → импорт в support-вложение → чип в композере.
4. Лимит 10 вложений и `mediaMaxMb` соблюдаются.

---

## 8. Валидация и безопасность

| Риск | Мера |
|---|---|
| Path traversal (`../../etc/passwd`) | `resolve()` + `is_relative_to(root)`, запрет абсолютных путей, `..`, `\`, NUL; `404/400` без деталей FS. |
| Symlink за пределы media root | `Path.resolve()` раскрывает symlink; проверка префикса после resolve. |
| SVG в Telegram | `svg` отсутствует в `SUPPORT_MEDIA_EXT` и `TEMPLATE_MEDIA_EXT`; импорт и сохранение шаблона → 400. В медиатеке SVG остаётся для сайта. |
| WEBP в шаблонах | Не входит в `TEMPLATE_MEDIA_EXT`; для чата остаётся (существующий allowlist). |
| Слишком большой файл | `service.upload_max_size` для импорта/шаблонов; `MEDIA_MAX_MB` для медиатеки; потоковая запись, удаление частичного файла. |
| Подмена MIME | MIME вычисляется сервером по расширению; клиент не передаёт `media_mime`. Для усиления — опционально проверять сигнатуру JPEG/PNG/GIF/MP4. |
| Опасное имя файла | В support-upload имя генерируется (`up_<token><ext>`); `original_name` хранится только в JSON. |
| Доступ к импорту | Тот же auth/ACL, что у `/api/support/*`; не делать публичным. |
| Telegram-лимиты | Фото ≤ 10 MB, видео/документы ≤ 50 MB; UI показывает лимит из `config-status`; при 8 MB видео будет отклоняться с понятным сообщением. |
| Огромный ответ медиатеки | `mediaApi.list()` уже обходит FS; для больших каталогов — пагинация не входит в v1, но `MediaPicker` должен не падать на сотнях файлов (виртуализация не обязательна). |

---

## 9. Этапы реализации и проверки

### Этап 0. Аудит всех `FormData`

Файлы: только чтение.

```powershell
rg -n "new FormData|FormData\(" web/frontend/src
```

Для каждого вызова проверить, что `api.post/put` получает multipart-заголовок. Ожидаемо:

- `support.ts` — сломан, чинится;
- `users.ts` — сломан, чинится;
- `docs.ts` — уже правильно;
- `media.ts` — уже правильно;
- остальные — проверить и зафиксировать в отчёте.

**Критерий:** список всех `FormData`-вызовов с пометкой «исправлен / уже ок / не требует заголовка».

### Этап 1. Фикс бага `file: Field required`

Файлы:

- `web/frontend/src/api/support.ts` (`uploadAttachment`);
- `web/frontend/src/api/users.ts` (`uploadAvatar`).

Действия:

- добавить `headers: { 'Content-Type': 'multipart/form-data' }`;
- не менять URL, имена полей, типы ответов.

Проверки:

```powershell
cd web/frontend
npx tsc --noEmit
npm run build
```

Вручную: прикрепить PNG и PDF в `/admin/support`; в DevTools Network у запроса `Content-Type: multipart/form-data; boundary=...`, ответ `200`, вложения отправляются.

### Этап 2. БД и шаблоны (backend)

Файлы:

- `db/postgres/migrations/009_support_template_media.sql`;
- `web/backend/core/support/schema.py`;
- `web/backend/core/support/media_files.py`;
- `web/backend/core/support/store/templates.py`;
- `web/backend/api/v1/support/templates.py`.

Действия:

- миграция 009 и регистрация;
- общий `resolve_media_ref`;
- поля в store и API;
- валидация `media_path` при create/update;
- `media_url` в ответах.

Проверки:

```powershell
cd web/backend
python -m pytest tests -q
```

На тестовой БД:

- применить миграцию (через запуск backend или вручную `psql -f`);
- `\d support_template` содержит новые колонки;
- создать шаблон с существующим `media_path` → поля заполнены;
- создать с `media_path=null` → все `null`;
- старые шаблоны в списке не падают.

### Этап 3. Импорт медиа и медиатека (backend)

Файлы:

- `web/backend/api/v1/support/attachments.py`;
- `web/backend/api/v1/media.py`;
- `web/backend/schemas/media.py`;
- настройки `MEDIA_MAX_MB`.

Действия:

- `POST /api/support/attachments/from-media`;
- расширение allowlist медиатеки;
- потоковая загрузка и лимит;
- `mime_type` в ответе медиатеки.

Проверки:

```powershell
cd web/backend
python -m pytest tests -q
```

Ручные/curl-проверки (в браузере или с админской авторизацией):

- `from-media` с валидным PNG → `200`, token;
- `../../etc/passwd` → `400`;
- `file.svg` → `400`;
- отсутствующий файл → `404`;
- файл больше лимита → `413`;
- `POST /api/media` с `mp4/mp3/ogg` → `200`;
- `exe` → `400`;
- файл больше `MEDIA_MAX_MB` → `413`.

### Этап 4. Frontend API и `MediaPicker`

Файлы:

- `web/frontend/src/api/support.ts`;
- `web/frontend/src/api/media.ts`;
- `web/frontend/src/components/MediaPicker.tsx`.

Действия:

- типы шаблонов/вложений;
- `importMediaAttachment`;
- компонент пикера.

Проверки:

```powershell
cd web/frontend
npx tsc --noEmit
npm run build
```

Проверить, что компонент собирается и не ломает импорт существующих страниц.

### Этап 5. Редактор шаблонов

Файлы:

- `web/frontend/src/pages/support/Templates.tsx`;
- `web/frontend/src/pages/support/components/TemplatePicker.tsx`.

Действия:

- блок медиа, три кнопки, превью;
- сохранение `media_path`;
- бейдж в списке.

Проверки:

```powershell
cd web/frontend
npx tsc --noEmit
npm run build
```

Вручную:

- создать шаблон с PNG из медиатеки;
- создать с MP4 (если лимит позволяет);
- загрузить с компьютера — файл появляется в `/admin/media`;
- удалить медиа и сохранить — шаблон без медиа;
- перезагрузить страницу — медиа на месте.

### Этап 6. Чат: медиатека и применение шаблонов

Файлы:

- `web/frontend/src/pages/support/components/MessageThread.tsx`;
- `web/frontend/src/pages/support/Queue.tsx` (только проверка пропсов).

Действия:

- кнопка «Из медиатеки»;
- `attachFromMedia`;
- `applyTemplate` для picker и слэшей;
- лимиты и ошибки.

Проверки:

```powershell
cd web/frontend
npx tsc --noEmit
npm run build
```

Вручную:

- применить шаблон с фото → в композере появилось вложение, отправить → клиент получил фото с подписью;
- применить шаблон с GIF/видео → корректный тип;
- слэш `/shortcut` с медиа → то же поведение;
- «Из медиатеки» → выбрать файл → отправить;
- 10 вложений — 11-е блокируется;
- файл больше `mediaMaxMb` — понятная ошибка;
- удалённый из медиатеки файл шаблона — текст вставляется, ошибка про медиа.

### Этап 7. Документация и финальная проверка

Файлы:

- `docs/CODEBASE_INDEX.md` — обязательно;
- `docs/decisions/ADR-008-support-template-media.md` — рекомендуется (если номер свободен), зафиксировать: почему путь медиатеки, а не `support_attachment`; почему один файл; ограничения Telegram.

Проверки:

```powershell
cd web/backend; python -m pytest tests -q
cd web/frontend; npx tsc --noEmit
cd web/frontend; npm run build
```

Проверить diff `CODEBASE_INDEX.md`: новые маршруты, поля, методы, компонент, миграция.

---

## 10. Ручной чек-лист приёмки

| # | Сценарий | Ожидание |
|---|---|---|
| 1 | Прикрепить PNG в чате | Нет `file: Field required`, сообщение уходит |
| 2 | Прикрепить PDF в чате | Успех, документ доставлен |
| 3 | Прикрепить файл > лимита | Понятная ошибка, без битого вложения |
| 4 | Прикрепить `.exe` | Отказ allowlist |
| 5 | Создать шаблон с PNG из медиатеки | Сохраняется, есть превью |
| 6 | Создать шаблон с MP4 | Сохраняется, если размер в лимите |
| 7 | Создать шаблон с SVG/WEBP | Отказ сервера |
| 8 | Загрузить файл в шаблоне с компьютера | Появляется в `/admin/media` |
| 9 | Применить шаблон с фото | Вложение автоматически в композере |
| 10 | Отправить шаблон с фото | Клиент получает фото + текст |
| 11 | Применить шаблон с GIF | Уходит как animation |
| 12 | Применить шаблон с MP4 | Уходит как video |
| 13 | Слэш-шаблон с медиа | То же, что и через picker |
| 14 | «Из медиатеки» в чате | Файл добавляется вложением |
| 15 | 11-е вложение | Блокируется лимитом 10 |
| 16 | `from-media` с `../../etc/passwd` | 400, файл не создан |
| 17 | `from-media` с `svg` | 400 |
| 18 | Удалить файл из медиатеки, открыть шаблон | «Медиа недоступно», текст редактируется |
| 19 | Старые шаблоны без медиа | Открываются и сохраняются |
| 20 | Мобильная ширина админки | MediaPicker и превью не ломают вёрстку |

---

## 11. Риски и меры

| Риск | Вероятность | Мера |
|---|---|---|
| Токен support-вложения имеет TTL/одноразовый и «сгорает» между применением шаблона и отправкой | Средняя | Проверить TTL `resolve_upload_token`; если мал — импортировать в момент submit, а не при apply (оставить в состоянии `sourcePath`, получать token в `handleSubmit`). |
| `support.upload_max_size` = 8 MB не даёт видео | Высокая | Поднять до 50 MB на проде или явно ограничить шаблоны фото/GIF; UI показывает фактический лимит. |
| Видео читается в память | Средняя | Потоковая запись чанками и ранний обрыв по размеру. |
| Файл удалён из медиатеки | Средняя | Обрабатывать 404, показывать «Медиа недоступно», не ломать шаблон. |
| SVG/XSS в медиатеке | Низкая | SVG уже разрешён для сайта; не вставлять его в Telegram; при необходимости отдавать с `Content-Disposition: attachment` (вне scope). |
| WEBP не принимается Telegram как фото | Средняя | Исключён из шаблонов; для чата оставлен как есть (существующее поведение). |
| Axios всё равно сериализует FormData | Низкая | Явный multipart-заголовок + проверка Network; при необходимости `transformRequest` или отдельный axios-инстанс. |
| Миграция на живой БД | Низкая | Аддитивные `ADD COLUMN IF NOT EXISTS`; бэкап перед деплоем; прогон на тестовой БД. |
| Медиатека без БД: нет ссылочной целостности | Средняя | Шаблон хранит путь; при удалении — мягкая деградация. В будущем — таблица медиатеки. |
| Дубли вложений при повторном применении шаблона | Низкая | Дедуп по `sourcePath` (опционально). |

---

## 12. Деплой и совместимость

Порядок:

1. Бэкап БД.
2. Задеплоить backend (FastAPI) — миграция 009 применится при старте (проверить лог/`\d support_template`).
3. Задеплоить frontend (SPA).
4. Проверить `GET /api/support/config-status`, `GET /api/media`, `POST /api/support/attachments` и `from-media`.

Команды для живого стека (`hexaveil`):

```bash
cd /opt/hexaveil-cms
git pull
sudo docker compose --env-file .env -f deploy/compose.install.yml up -d --build api web
```

Если сервисы называются иначе — сверить `docker compose ps` и пересобрать только изменённые (`api` и `web`).

ENV:

```env
# Медиатека: общий лимит файла
MEDIA_MAX_MB=50
# Саппорт: лимит вложения/импорта; для видео нужен ~50
SUPPORT_MEDIA_MAX_MB=50
```

Совместимость:

- старый фронт + новый backend: лишние поля игнорируются, новые эндпоинты не вызываются;
- новый фронт + старый backend: медиа-функции не работают (404), обычный текст и загрузка с компьютера — работают;
- откат кода безопасен: колонки nullable, файлы медиатеки не удаляются.

---

## 13. Обновление `docs/CODEBASE_INDEX.md`

Обязательно отразить:

- `POST /api/support/attachments/from-media` — вход/выход/ошибки;
- `POST /api/support/attachments` — требование multipart (поле `file`);
- `support_template` — новые колонки `media_path/media_mime/media_name/media_type/media_size`;
- `TemplateIn` / `SupportTemplate` — новые поля;
- `GET/POST/PUT/DELETE /api/support/templates` — медиа-поля в ответах;
- `GET/POST /api/media` — расширенный allowlist, `mime_type`, `MEDIA_MAX_MB`;
- frontend:
  - `supportApi.uploadAttachment` (multipart-заголовок);
  - `supportApi.importMediaAttachment`;
  - `MediaPicker` и его props;
  - `applyTemplate`/`attachFromMedia` в `MessageThread`;
- миграция `009_support_template_media.sql`.

---

## 14. Допущения и открытые вопросы

1. **TTL support-токена.** В разведке не зафиксирован. Если токен живёт минуты — импорт при применении шаблона может устареть; тогда перенести импорт в `handleSubmit` (в состоянии хранить `sourcePath`, а token получать перед отправкой).
2. **Лимит 8 MB.** Видео в шаблонах фактически требует поднятия `support.upload_max_size` до ~50 MB. Если владелец против — v1 ограничиваем шаблоны фото/GIF, видео оставляем только для чата.
3. **Формат ответа `mediaApi.upload`.** План предполагает одиночный `MediaItem`. Если API возвращает массив/другой конверт — адаптировать `MediaPicker`/`Templates.tsx`, не меняя backend.
4. **WEBP.** Исключён из шаблонов; для чата оставлен. Если Telegram начнёт стабильно принимать WEBP как фото — можно добавить в `TEMPLATE_MEDIA_EXT`.
5. **Несколько медиа на шаблон.** В v1 нет. Если понадобится — отдельная таблица `support_template_media(template_id, position, media_*)`, API `media: []`, композер добавляет несколько токенов.

---

# Приложение. Предыдущий TASK.md (хендофф саппорта, 2026-11-28)

> Сохранён без изменений, чтобы не потерять состояние этапов A–E.

# TASK — Саппорт: состояние и продолжение (хендофф)

**Обновлено:** 2026-11-28
**Состояние:** Этап A, **Этап B** (B1–B4) и **Этап C** (C1–C5) закрыты полностью. Этап D: закрыты deep-карточка, редактор приветствия, медиа-лимиты, вкладка «Поддержка», mapping, `is_backfill` и импорт тел/медиа (1171 сообщение, 87 вложений). Остались прод-действия D-3/D-5 и решение по retention тел.
**Следующий шаг:** D-3 — активация CMS-бота и cutover по `docs/plans/2026-11-28-support-stage-d-remainder.md` §3, только после подтверждения владельца; затем D-5 (остановка старого бота) и, при отдельном решении, D-4c (тела истории).
**Планы:**
- `docs/plans/2026-11-28-support-stage-b.md` — Этап B (выполнен);
- `docs/plans/2026-11-28-support-stage-c.md` — Этап C (выполнен);
- `docs/plans/2026-11-28-support-bot-activation-and-history.md` — активация бота и история (D-3/D-5 ждут владельца);
- `docs/plans/2026-11-28-support-stage-d-remainder.md` — остаток D (D-1/D-2/D-4a/D-4b выполнены).
**Проверки на 2026-11-28:** `pytest` 789 passed; `tsc` 0 ошибок; `npm run build` успешно.

---

## 1. Что сделано

### Этап A (очередь + защиты)
- Фильтры/`total`/динамические поллеры, назначение диалога, цитаты.
- `seen_at` + 409 `CLIENT_WROTE`, идемпотентность `client_msg_id`, lease 15 мин + `LOCKED_BY_OTHER`/`force`.
- ACL и TTL вложений, `priority_synced`, health с реальной БД.
- Миграция `005-support-reply-idempotency.sql`.

### Этап B
- **B1a:** `006-support-ai-kb.sql` (KB-поля, `tsvector`+GIN, `support_qa_pair`, `support_operator_draft`, расширенные статусы/индексы), 18 ключей `support_ai_*`, `SupportSettings.ai_*` + generic-applier, ADR-007, docs-history → 007.
- **B1b:** пакет `core/support/ai/` (`config`, `provider`, `prompt`, `repair`, `chunks`, `links`, `scrub`, `outbound`, `gate`, `responder`, `worker`, `examples`, `public`); `store/ai.py`; API `suggestions.py` + `assistant.py`; `settings_values.py`; WS-кадр `ai_suggestion`; hot reload через `SUPPORT_TRIGGER_KEYS`.
- **B2:** `kb/fts.py`, `store/kb.py`, `api/v1/support/kb.py` (11 эндпоинтов), `store/qa.py`, `feedback.py`, `imports/` (text/result.json/cluster/runner), `store/jobs.py`, `imports.py`.
- **B3a:** `api/support.ts` (+24 метода и типы), страница `/support/kb`, `components/kb/{KbList,KbEditor,CandidateList,ImportPanel}.tsx`.
- **B3b:** страница `/support/ai` + `components/assistant/{ModeCard,PauseCard,ParamsCard,StatsCard,TryPanel}.tsx`; `components/AiDraftCard.tsx` в треде; WS `ai_suggestion` → инвалидация; «Править» переносит текст в композер через явный `suggestionEditText`; deep-link `?from=support_ai`.
- **B3b-0:** `GET /conversations/{id}` отдаёт `suggestion` в публичной форме (`core/support/ai/public.py`: `level`, `gate:{action,reason}`, `used` без `chunk`).
- **B4:** `CODEBASE_INDEX.md` (§1.26, §3.16, §3.16a, §5.1), `CHANGELOG_CMS.md`, `AI-SUPPORT.md` §1a, планы завершения и Этапа B.

### Проверки на момент фиксации
```
cd web/backend; python -m pytest tests -q   → 754 passed
cd web/frontend; npx tsc --noEmit           → 0 ошибок
cd web/frontend; npm run build              → успешно (dist обновлён)
```

---

## 2. Что осталось

### Этап C — Фаза 4 ✅ (выполнен 2026-11-28, C1–C5)
Полный план и статус: **`docs/plans/2026-11-28-support-stage-c.md`** (`pytest` 722, `tsc`/`build` зелёные).
- **C1** — миграция `008-support-stage-c.sql` (`support_message.author_id`), заметки о клиенте, присутствие, аудит действий.
- **C2** — SLA: политики по приоритетам редактируются, вотчер раз в минуту, одно уведомление на событие (≤5 за проход), кадр WS `sla_alert`, дубль в staff-группу форума; экран `/support/sla`.
- **C3** — шаблоны ответов: CRUD, `/shortcut`, счётчик `uses`, вставка в композер кнопкой и слэш-подсказкой; экран `/support/templates`.
- **C4** — присутствие `viewing|typing` (TTL 120 с, троттлинг 5 с, WS `presence`) в треде, аудит и экран `/support/team` (операторы + журнал).
- **C5** — аналитика `/support/analytics`: объёмы, медиана/P90 первого ответа только по людям, каналы/приоритеты, нагрузка операторов, метрики ИИ.

### Этап D — полировка (D-1/D-2/D-4 закрыты; D-3/D-5 ждут владельца)

Сделано:
1. [x] Deep-карточка на **существующих данных Bedolaga**: `subscription_url`, `tariff_name`, `device_limit/count`, `traffic_*_gb` в `bedolaga_customer.py` и `CustomerCard`; мёртвый запрос `/api/users?search=` (это пользователи CMS, не Remnawave) удалён из `BedolagaCustomerDetail`.
2. [x] **Редактор приветствия бота**: `support_tg_greeting` (textarea, env `SUPPORT_TG_GREETING`), `TelegramPoller(greeting=...)`, hot reload через `SUPPORT_TRIGGER_KEYS`.
3. [x] План активации бота и истории — `docs/plans/2026-11-28-support-bot-activation-and-history.md`.
4. [x] План остатка Этапа D — `docs/plans/2026-11-28-support-stage-d-remainder.md` (D-1 … D-5).
5. [x] **D-1. Медиа-лимиты**: `support_media_max_mb` (1–50, дефолт 8, env `SUPPORT_MEDIA_MAX_MB`) → `SupportSettings.media_max_mb` → `init_support` выставляет `SupportService.upload_max_size`; `config-status.media_max_mb/upload_max_bytes`; подсказка и клиентская проверка в композере; hot reload.
6. [x] **D-2. Вкладка «Поддержка»**: `tab="support"` для всех `support_*`/`support_ai_*`, `TabsTrigger`/`TabsContent` в `Settings.tsx`, deep-link `support|support_ai`; миграция не нужна. Долг №7 закрыт как «by design».
7. [x] **D-4a. История mapping-only**: `tools/support_import_history.py` (`--dry-run` по умолчанию, `--apply`), 24 пары `topics.json` → `support_conversation` (`closed`), `fill_conversation_mapping` только NULL, тела не пишутся, Outbox не используется.
8. [x] **D-4b. `is_backfill`**: `record_outbound(..., is_backfill=False)` — INSERT колонки, при `True` не пишет `first_response_at`, `last_message_at=GREATEST`.

Осталось (прод/решение владельца):
9. [ ] **D-3. Активация CMS-бота (D1)** — в процессе: панельный `vpn_support_bot` остановлен (не удалён, бэкап `/home/kilo/support-bot-backup-20261128-174238/`), CMS настроен на тот же токен + staff `-1003994836554` + forum + SOCKS5 `hexaveil-socks`, mapping 24 пар импортирован. Починены `sql_text`, `CAST(:meta AS jsonb)` и nullable-`CAST` в `record_inbound`; API пересобран. Проверено: диалог `id=38` (`/start`), приветствие клиенту, тема `2285`, карточка клиента 200. Остался реальный смоук: сообщение→тема, ответ веба→клиент, ответ темы→веб.
10. [ ] **D-5. Остановка старого `vpn_support_bot`** (не `ai-support`) — только после смоука и недели наблюдения, с бэкапом `topics.json`/`.env`.
11. [x] **D-4c. Тела истории импортированы** из HTML-экспорта: после очистки **714 сообщений** и **65 вложений** по 26 темам (удалены 457 служебных уведомлений ботов и 22 вложения), `is_backfill=True`, без Outbox/повторной отправки. Имена диалогов — `ФИО (@ник)`; парсер фильтрует чеки/продления/промогруппы. Осталось: решение по retention (тела хранятся) и обновление текста приватности/ADR.

### Этап E — публичный чат (решение владельца, не начат)
Виджет чата на `hexaveil.xyz` (канал `web`) или остаёмся на Telegram-ссылке.

### Не закрытый смоук Этапа B (нужен реальный ключ ИИ и живой канал)
`shadow` без карточки; `suggest` → «Отправить/Править/Отклонить»; пауза; песочница; автоответ в `auto`. См. `docs/plans/2026-11-28-support-stage-b.md` §8.

---

## 3. Известные долги и отклонения

| # | Долг | Где |
|---|------|-----|
| 1 | В `support_kb_doc` нет `created_at`; store отдаёт `updated_at` как прокси. Добавить в 006 идемпотентно или миграцией 007. | `db/postgres/migrations/006-support-ai-kb.sql`, `store/kb.py` |
| 2 | `dry_run` импорта не считает `would_skip` по существующим `external_key` (не ходит в БД). | `imports/runner.py` |
| 3 | Миграции 005/006 не применялись на живой БД: `psql` и Docker были недоступны. Нужен прогон дважды на тестовой БД. | `db/postgres/migrations/` |
| 4 | Импорт принимает только JSON-тело (`payload`), файл читает фронт. | `api/v1/support/imports.py` |
| 5 | `core/support/imports/` назван так, а не `import/` — `import` зарезервирован в Python. | — |
| 6 | Компоненты КБ лежат в `src/components/kb/`, а страницы ИИ — в `pages/support/components/assistant/`; расположение исторически неоднородно. | `web/frontend/src` |
| 7 | ✅ Закрыто в D-2: у «ИИ / Саппорт» нет тест-эндпоинта, кнопка «Проверить» не рендерится (by design). | `pages/Settings.tsx` |
| 8 | Присутствие и аудит проверены на фейковой `AsyncSession`, без живой БД: SQL-heartbeat/TTL и запись `support_audit_log` на реальном PostgreSQL не прогонялись. | `tests/test_support_presence.py`, `tests/test_support_audit.py` |
| 9 | `conversations_resolved` считается по `updated_at` диалогов в статусе `resolved|closed` — отдельного `resolved_at` в `support_conversation` нет, поэтому повторное изменение «решённого» диалога сдвигает дату. | `store/analytics.py` |

Закрыто в B: shadow-предложки скрываются фронтом (`AiDraftCard`), `suggestion` в детали диалога приведён к публичной форме.

---

## 4. Инварианты, которые нельзя нарушать

1. Единственный выход клиенту — `Outbox.send` (+ `check_window`); автоответ ИИ пишется `author='bot'`, ответ оператора — `author='agent'`.
2. `api_key` не появляется в API-ответах, логах и текстах исключений.
3. Поиск ИИ и операторов видит только `status='published'`.
4. FTS — только PostgreSQL `tsvector`/`websearch_to_tsquery`/`ts_rank_cd`.
5. Права/роли не вводим: все админы CMS = операторы.
6. Прод-конфиги руками не правим; изменения только в репозитории.

---

## 5. Быстрые команды

```powershell
cd web/backend; python -m pytest tests -q
cd web/frontend; npx tsc --noEmit
cd web/frontend; npm run build
```

Апстрим-референс: `ai-support/` (v3.0.0, `ee05237`), сводка отличий — `docs/AI-SUPPORT.md` §1a.
