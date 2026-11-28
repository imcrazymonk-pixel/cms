# HexaVeil CMS — Архитектура и история

> **Единый документ архитектуры.** Заменяет устаревшие `docs/MIGRATION_*.md`, которые описывали процесс миграции (все фазы выполнены).

---

## 1. Что это

Сайт VPN-сервиса **HexaVeil**. Состоит из двух независимых частей:

| Часть | Технологии | Назначение |
|-------|-----------|-----------|
| **Публичный сайт** | PHP 8.1 (vanilla) + PostgreSQL | Лендинг + блог |
| **Админ-панель** | React SPA (Vite + TypeScript + shadcn/ui) + FastAPI | Управление контентом |

Обе части работают под одним доменом `hexaveil.xyz`, через один nginx.

---

## 2. Как к этому пришли (эволюция)

```
Фаза 0     PHP JSON API для React
Фаза 1     React SPA-админка (копия Remnawave 1:1)
Фаза 2     FastAPI вместо PHP-API (M0→M8)
Вариант C  Структурный паритет с Remnawave (schemas/, lib/, store/, types/)
Вариант B  Стандартный layout Remnawave: web/frontend + web/backend
```

Все этапы **выполнены**. PHP в админке больше не используется — только для публичного сайта.

---

## 3. Архитектура (текущая)

```
NewWeb/
├── index.php                  # Front-controller публичного сайта (PHP)
│
├── web/
│   ├── frontend/              # React SPA админки
│   │   ├── src/               # Исходники (TypeScript + компоненты)
│   │   │   ├── App.tsx        # Роутинг
│   │   │   ├── main.tsx       # Entry point
│   │   │   ├── index.css      # Дизайн-система Remnawave
│   │   │   ├── api/           # API-клиенты (auth, posts, pages, ...)
│   │   │   ├── components/    # layout/ + ui/ (23 shadcn компонента)
│   │   │   ├── pages/         # Все страницы админки
│   │   │   ├── store/         # Zustand (auth, appearance, filters)
│   │   │   └── lib/           # Утилиты (useTabParam, mutationToast, ...)
│   │   ├── public/            # config.js, favicon, logo
│   │   ├── dist/              # Сборка (коммитится в репо)
│   │   └── vite.config.ts     # Прокси /api → FastAPI
│   │
│   └── backend/               # FastAPI (JSON API)
│       ├── main.py            # FastAPI app + CORS + middleware
│       ├── api/v1/            # Роутеры (auth, posts, pages, users, ...)
│       ├── core/              # config, security, database, errors
│       ├── schemas/           # Pydantic-модели per-domain
│       └── tests/             # 47 unit + 25 e2e smoke
│
├── core/                      # PHP-ядро публичного сайта
│   ├── Router.php             # Маршрутизация
│   ├── routes.php             # Все маршруты публичного сайта
│   ├── TemplateEngine.php     # Шаблонизатор
│   ├── Database.php           # PDO-обёртка
│   ├── models/                # Post, Category, Page, User, ...
│   ├── helpers.php            # Утилиты
│   └── helpers_icons.php      # Inline Lucide SVG-иконки
│
├── templates/themes/          # PHP-темы (hexaveil — активная)
├── public/                    # Ассеты тем, uploads, дизайн-система
├── config/config.php          # PHP-конфиг (env-aware)
├── db/                        # Схема PostgreSQL, миграции, дампы
├── docs/                      # Документация
├── plugins/                   # PHP-плагины
├── .docker/                   # Nginx + PHP конфиги
├── Dockerfile                 # PHP 8.1-FPM
├── docker-compose.yml         # dev
├── docker-compose.prod.yml    # prod
└── docker-entrypoint.sh       # Инициализация при старте
```

---

## 4. Потоки запросов (прод)

```
браузер → hexaveil.xyz (46.160.217.79 — HomeServ01, публичный IP CMS)
  │
  ├── /, /blog, /*           → PHP (core/ + templates/) — публичный сайт
  │
  ├── /admin/*               → React SPA (web/frontend/dist/)
  │     └── API calls        → /api/* → FastAPI
  │
  └── /api/*                 → FastAPI (web/backend/)
        ├── /api/auth/*       — JWT логин / me
        ├── /api/posts/*      — CRUD постов
        ├── /api/pages/*      — CRUD страниц
        ├── /api/users/*      — CRUD пользователей
        ├── /api/categories/* — CRUD категорий
        ├── /api/media/*      — Список/загрузка/удаление медиа
        ├── /api/menus/*      — CRUD меню
        ├── /api/widgets/*    — CRUD виджетов
        ├── /api/themes/*     — Настройки темы
        ├── /api/settings     — Настройки CMS
        ├── /api/logs/*       — Системные логи
        ├── /api/dashboard/*  — Статистика
        ├── /api/notifications/* — Уведомления
        ├── /api/bedolaga/*    — Прокси Bedolaga Bot Web API (overview, customers,
        │                         promo, marketing, referrals, support)
        ├── /api/bedolaga/tariffs — Каталог тарифов из БД бота (read-only)
        └── bridge:
            /admin/finance/api/*     → PHP (Finance)
            /admin/diagnostics/api/* → PHP
            /admin/settings/save-*   → PHP
```

**Архитектура сервера (публичный стек `hexaveil`):**
- `hexaveil-caddy-1` (порты 80/443, авто-TLS) → `hexaveil-web`
- `hexaveil-web` (Nginx) → PHP-FPM / FastAPI / статика SPA
- `hexaveil-app-1` (PHP 8.1-FPM)
- `hexaveil-api-1` (FastAPI + uvicorn)
- `hexaveil-db-1` (PostgreSQL 16)

Legacy-стек `hexacms_*` (корневой `docker-compose.yml`, `web` на :3000) остался
на том же сервере, но публично не отдаётся.

### Хранилище документации

Документация админки (`/changelog`) хранится в PostgreSQL, а файлы `docs/*.md` —
только seed при первом старте и цель экспорта:

| Таблица | Назначение |
|---------|-----------|
| `docs_documents` | Базовый markdown технической истории (`name` PK, `content`, `updated_at`). Редактируется целиком через `PUT /api/docs/history`. |
| `history_entries` | Блоки-дополнения технической истории: ручные (`origin='manual'`) и копии записей ленты (`origin='changelog'`, `source_changelog_id`). |
| `changelog_entries` | Лента изменений (`/api/docs/changelog/*`). |

После первой правки источник истины — БД; `HISTORY_TECHNICAL.md` и `CHANGELOG_CMS.md`
загружаются один раз (`seed_history_document`, `migrate_file_to_db`) и выгружаются
эндпоинтами `/api/docs/history/export` и `/api/docs/changelog/export`.
DDL дублируется в `ensure_docs_tables()` (идемпотентно при старте); SQL-файл
`005-docs-history.sql` применяется вручную из плана §4.

---

## 5. Стек

| Компонент | Технология | Версия |
|-----------|-----------|--------|
| Публичный сайт | PHP (vanilla) | 8.1+ |
| Фронтенд админки | React + TypeScript + Vite + Tailwind | 18 / 5 / 6 / 3 |
| UI-библиотека | shadcn/ui (Radix UI + Lucide) | — |
| Бэкенд админки | FastAPI + SQLAlchemy async + PyJWT + Pydantic v2 + structlog | — |
| База данных | PostgreSQL | 16 |
| Веб-сервер (внешний) | nginx + njs (selfsteal) | — |
| Веб-сервер (CMS) | nginx (alpine) | — |
| Инфраструктура | Docker Compose | — |

---

## 6. Что откуда берется (паритет с Remnawave)

### Из `remnawave-admin-main` скопировано 1:1

| Компонент | Путь в эталоне | Путь в CMS |
|-----------|---------------|-----------|
| Layout (Header + Sidebar) | `web/frontend/src/components/layout/` | `web/frontend/src/components/layout/` |
| 23 UI-компонента | `web/frontend/src/components/ui/` | `web/frontend/src/components/ui/` |
| Глобальные компоненты | CommandPalette, ConfirmDialog, AppearancePanel, EmptyState, ErrorBoundary, ExportDropdown | То же |
| Zustand store | `useAppearanceStore`, `useFiltersStore` | То же |
| lib/ | `utils`, `useFormatters`, `export`, `useTabParam`, `mutationToast` и др. | То же |
| Backend-структура | `web/backend/` (api, core, schemas, tests) | То же |

### Осознанные отклонения (см. ADR-002)

| Аспект | В Remnawave | В CMS | Причина |
|--------|-------------|-------|---------|
| Формат ответа | `{data}` / `{detail}` | `{success, data}` / `{success, error}` | PHP-совместимость, React depends |
| Версия API | `/api/v2`, `/api/v3` | `/api/v1` | Независимое версионирование |
| models/ | нет (control-plane) | удалена (data-access в `core/db_helpers.py`) |
| RBAC | rbac.py + permissionStore | задел (только role) |
| auth | access+refresh токены | один JWT |

---

## 7. Эталон Remnawave

`C:\Users\Andre\Desktop\VPN\remnawave-admin-main` — копия оригинального репозитория `github.com/Case211/remnawave-admin`, синхронизирована через upstream (ветка `main`, 2150 коммитов, v5.2.0).

Используется как:
- Источник для копирования компонентов, layout, lib, store
- Референс для структуры backend (api + core + schemas)
- Канон визуального стиля

**Обновление:** `git pull upstream main` (если нужно подтянуть свежие изменения оригинала).

---

## 8. Ключевые файлы

### CMS — публичный сайт
| Файл | Назначение |
|------|-----------|
| `index.php` | Front-controller (маршрутизация на PHP) |
| `core/routes.php` | Все маршруты публичного сайта |
| `core/models/Post.php` | Модель постов |
| `templates/themes/hexaveil/theme.php` | Конфиг темы (настройки, виджеты) |
| `templates/themes/hexaveil/` | Шаблоны лендинга и блога |
| `public/hexaveil/css/style.css` | Стили темы |
| `public/css/panel/*.css` | Дизайн-система админки (исторический, не используется) |

### CMS — админка (React SPA)
| Файл | Назначение |
|------|-----------|
| `web/frontend/src/App.tsx` | Роутинг React SPA |
| `web/frontend/src/pages/*.tsx` | Все страницы админки |
| `web/frontend/src/api/*.ts` | API-клиенты |
| `web/frontend/src/components/layout/Sidebar.tsx` | Навигация |
| `web/frontend/src/index.css` | Дизайн-система Remnawave |
| `web/frontend/vite.config.ts` | Прокси `/api` → FastAPI |

### CMS — бэкенд (FastAPI)
| Файл | Назначение |
|------|-----------|
| `web/backend/main.py` | FastAPI app + CORS + middleware |
| `web/backend/api/v1/*.py` | 15 роутеров (все API-эндпоинты) |
| `web/backend/api/v1/bedolaga/` | Прокси Bedolaga Bot Web API (dashboard, customers, promo, marketing, referrals) |
| `web/backend/core/bedolaga_client.py` | HTTP-клиент Bedolaga Bot API |
| `web/backend/core/bot_db.py` | Read-only доступ к БД бота (тарифы) |
| `web/backend/core/config.py` | Pydantic-настройки (.env) |
| `web/backend/core/security.py` | JWT (совместим с PHP) |
| `web/backend/schemas/*.py` | 13 per-domain Pydantic-схем |
| `web/backend/requirements.txt` | Зависимости |

---

## 9. Известные ограничения / TODO

| Проблема | Описание |
|----------|---------|
| `notifications.ts` | Рабочие только `list/unreadCount/markRead`; SMTP/alert-rules/channels — задел без backend |
| `clientLogger.init()` | Не вызывается (нет эндпоинта `/api/logs/frontend`) |
| `response_model=` | Не включён для `schemas/*` (конфликт с PHP-конвертом `{success, data}`) |
| RBAC | `permissionStore` есть, матрицы прав нет |
| Сбор нод Diagnostics | Не настроен (`nodes: []`) |
| PHP bridge | Finance / Diagnostics / Preferences — всё ещё на PHP (план: перенести на FastAPI) |
| `/admin/logout` | Не реализован для SPA (только PHP-сессия) |

---

## 10. Прод (HomeServ01 — 46.160.217.79)

`hexaveil.xyz` резолвится в `46.160.217.79`. Каталог `/opt/hexaveil-cms`,
публичный compose-проект `hexaveil` (`deploy/compose.install.yml`):

```
Интернет ─► hexaveil-caddy-1 (:80/:443, авто-TLS)
              └─► hexaveil-web-1 ─► hexaveil-app-1 (PHP-FPM) / hexaveil-api-1 (/api/*)
                   hexaveil-db-1 (PostgreSQL 16) · migrate (one-shot, ledger)
```

**Важные особенности:**
- SPA админки собирается **внутри образа** `hexaveil-web` (`deploy/Dockerfile.web`,
  `npm ci && npm run build` в stage 1) и лежит в `/var/www/html/web/frontend/dist`.
  Правки `web/frontend/src` не видны на сайте до пересборки сервиса `web`;
- на том же сервере остался legacy-стек `hexacms_*` (корневой `docker-compose.yml`,
  `web` на `0.0.0.0:3000`; снаружи порт закрыт). Публично не отдаётся;
  `deploy.sh` обновляет только его — для прода не использовать;
- `docker-compose.override.yml` (gitignored) относится к legacy-стеку;
- прежний сервер Beget (`85.198.99.102` / `159.194.221.84`) для CMS больше не
  используется; `159.194.221.84` остаётся RU-нодой/decoy (`video.monolist.art`).

**Обновление:**

```bash
cd /opt/hexaveil-cms && git pull
sudo bash deploy/install.sh --non-interactive          # полный идемпотентный путь
# или только фронтенд:
sudo docker compose --env-file .env -f deploy/compose.install.yml up -d --build web
```

Проверка: `curl -s https://hexaveil.xyz/admin/ | grep -o 'assets/index-[^"]*\.js'`
— хэш бандла должен смениться; в браузере Ctrl+F5.

**Не трогать:**
- контейнеры `hexaveil-*` вручную — только `up -d --build` через compose;
- legacy `hexacms_*` без необходимости (не публичный);
- контейнеры на 144.31.156.172 (панель, бот, кабинет);
- ноды Remnawave (`remnanode`, Xray Reality).

---

## 11. Ссылки

- `docs/decisions/ADR-001-panel-design-system.md` — дизайн-система админки
- `docs/decisions/ADR-002-remnawave-structure-parity.md` — структурный паритет с Remnawave
- `CONTRIBUTING.md` — правила коммитов
- `DEPLOY.md` — инструкция по деплою
- `AGENTS.md` — инструкции для ИИ-агентов
- `PROJECT.md` — полное описание проекта (сводный)