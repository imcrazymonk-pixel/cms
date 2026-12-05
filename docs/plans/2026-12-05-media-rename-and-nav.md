# План: переименование медиафайлов + вынос «Медиа» в «Главное»

**Дата:** 2026-12-05
**Область:** `web/backend/api/v1/media.py`, `web/frontend/src/api/media.ts`, `web/frontend/src/pages/MediaList.tsx`, `web/frontend/src/config/navigation.ts`, `web/backend/tests`, `docs/CODEBASE_INDEX.md`

## 1. Цель

1. В медиатеке (`/admin/media`) можно изменить название (имя файла) записи.
2. Пункт «Медиа» вынесен из группы «Сайт» в секцию «Главное» верхнеуровневым пунктом после «Дашборд».

## 2. Ключевые решения

| Вопрос | Решение |
|---|---|
| Что такое «название» | Реальное имя файла на диске (медиатека хранится только в FS). Переименование меняет URL `/public/uploads/<name>`. |
| Совместимость ссылок | После успешного `rename` сервер best-effort обновляет ссылки в БД: `posts(content,image)`, `pages(content)`, `widgets(content)`, `settings(setting_value)`, `support_template(media_path)`. Ошибка каскада не отменяет переименование (лог + rollback). |
| Расширение | Сохраняется от исходного файла. Если пользователь ввёл имя с другим разрешённым расширением — оно отбрасывается. |
| Санитизация | `trim`; пробелы → `-`; разрешены Unicode-буквы/цифры/`_`/`-`/`.`; запрещены `/`, `\`, NUL, `..`, пустое имя. |
| Коллизия | `409 ALREADY_EXISTS`, файл не меняется. |
| Path traversal | Разрешаем только пути внутри `settings.upload_dir`; `/public/uploads/` — необязательный префикс. Иначе `400 INVALID_INPUT`. |

## 3. Backend

### 3.1 `web/backend/api/v1/media.py`

Добавить `POST /api/media/rename`:

```
POST /api/media/rename  req: AUTH + {"path": "/public/uploads/x.jpg", "name": "Баннер"}
 -> W<{path,url,name,size,modified,mime_type}>
```

Хелперы:

- `_media_rel_path(path) -> str` — снимает `/public/uploads/` или `public/uploads/`.
- `_resolve_media_file(rel_or_public_path) -> Path | None` — проверяет: непустой, без NUL/`\`, не абсолютный, без `..`, `resolve()` внутри `Path(settings.upload_dir)`, `is_file()`.
- `_safe_filename(raw: str, ext: str) -> str` — расширение сохраняется, имя санитизируется.
- `_rewrite_media_references(db, old_rel, new_rel)` — `UPDATE ... replace(...)` по таблицам выше; каждая таблица обёрнута в `begin_nested()` (savepoint), чтобы отсутствие таблицы не ломало остальные; в конце `db.commit()`.
- Эндпоинт берёт `db: AsyncSession = Depends(get_db)`, ловит ошибки каскада через `try/except`, `await db.rollback()` + `logger.warning`.

Импорты: `logging`, `re`, `unicodedata` (по необходимости), `sqlalchemy.text`, `get_db`.

### 3.2 Тесты `web/backend/tests/test_media_rename.py`

Фикстура: `tmp_path/uploads`, monkeypatch `cms.upload_dir`, override `get_current_admin` и `get_db` (заглушка async-session: `execute/commit/rollback` — no-op).

Кейсы:

1. `a.jpg` → `Баннер главный` → 200, создан `Баннер-главный.jpg`, исходник удалён, ответ содержит новый `path/url/name`.
2. Имя `renamed.png` для `a.jpg` → `renamed.jpg` (расширение исходника).
3. Коллизия: `b.jpg` уже есть, rename `a.jpg`→`b.jpg` → 409 `ALREADY_EXISTS`, оба файла на месте.
4. `../../etc/passwd` → 400 `INVALID_INPUT`.
5. Пустое имя → 400 `INVALID_INPUT`.
6. Несуществующий путь → 404.

## 4. Frontend

### 4.1 `web/frontend/src/api/media.ts`

```ts
rename: (path: string, name: string) =>
  api.post('/media/rename', { path, name }).then(r => r.data),
```

### 4.2 `web/frontend/src/pages/MediaList.tsx`

- Импорт `Pencil`, `Dialog*`, `Input`, `Label`.
- Состояние: `renamePath: string | null`, `renameName`, `renaming`.
- Кнопка-иконка `Pencil` в колонке «Действия» рядом с «Открыть» → открывает диалог с текущим `file.name`.
- `Dialog` «Переименовать файл»: `Label` «Название», `Input`, подсказка «Расширение сохранится автоматически».
- `onConfirm`: trim, пустое → toast/ошибка; `mediaApi.rename(renamePath, renameName)`; успех → закрыть + `load()`; ошибка → `toastMutationError`.
- `Enter` в инпуте отправляет форму; кнопки «Отмена»/«Сохранить», `disabled` пока пусто/идёт запрос.

### 4.3 `web/frontend/src/config/navigation.ts`

- Убрать `{ name: 'Медиа', href: '/media', icon: Image, ... }` из группы «Сайт».
- Добавить верхнеуровневый пункт в секцию «Главное» после «Дашборд».

## 5. Документация

`docs/CODEBASE_INDEX.md`:

- §1.14 — новый маршрут `POST /api/media/rename`, контракт и ошибки.
- §3.8 — `mediaApi.rename(path, name)`.
- §5.3 — «Медиа» в секции «Главное», удалить из «Сайт».

## 6. Проверки

```powershell
cd web/backend; python -m pytest tests/test_media_rename.py tests/test_media_upload_types.py tests/test_media_security.py -q
cd web/frontend; npx tsc --noEmit
cd web/frontend; npm run build
```

Ручной сценарий: `/admin/media` → карандаш → ввести «Баннер главный» → Сохранить → в таблице `Баннер-главный.jpg`, файл открывается по новому URL, старый URL 404. В сайдбаре «Медиа» — в «Главном», не в «Сайт».
