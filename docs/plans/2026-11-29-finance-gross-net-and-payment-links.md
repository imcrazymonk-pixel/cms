# TASK: финансы — честный gross/fee/net + привязка платежа к пользователю

Дата: 2026-11-29. Основание: диагностика финансов + уточнение владельца.

## Постановка

1. **Комиссия эквайринга.** Владелец уточнил: деньги, удержанные Platega/YooKassa, он никогда не получал.
   Поэтому нетто в `fin_transactions.amount` — **правильная касса**, а не «заниженная выручка».
   Дефект в другом: Bedolaga считает **гросс** (сумма, зачисленная пользователю) и не знает про комиссию.
   Из-за этого «Доход» в Финансах и «Получено» в Доходе по тарифам расходятся ровно на комиссию, и цифры несопоставимы.
   Нужно: хранить `gross` и `fee` рядом с `amount`, показывать три величины явно, а в аналитике Bedolaga отделить «начислено» от «чистой кассы».

2. **Платёж ↔ пользователь.** В Финансах вместо «Platega пополнение» должен быть человек, кликабельный в его карточку.
   В карточке клиента строка транзакции должна стать ссылкой на этот платёж. **Карточку не переделывать** — только надпись становится ссылкой.

## Проверенные факты (не перепроверять)

- `fin_transactions` (live, 461 строка): `record_id` заполнен у 355 строк, дублей нет, `fin_transactions_id_seq` = 463 = max(id). Проблема дампа `db/prod_data.sql` — артефакт импорта, не боевой баг.
- «Дубль» id 258/259 — **не дубль**: две разные успешные оплаты YooKassa (transactions 713 и 716), удалять нечего.
- В БД бота (`transactions`): `external_id` = **номер платежа провайдера**.
  - Platega: `platega_payments.platega_transaction_id` = `fin_transactions.record_id` (UUID как есть), 175/175 джойнятся.
  - YooKassa: `record_id` = `'yk_' || yookassa_payments.yookassa_payment_id` → для джойна снять префикс `yk_`.
  - `transactions.amount_kopeks` — **гросс** (что зачислено юзеру). `transactions.user_id` — `users.id` Bedolaga.
- `(U189)` в описании YooKassa = `users.id` (проверено: 189 = Armen). `(ID 515449275)` = `telegram_id` (проверено: user 27, Sergey). Формат неоднородный — парсить не надо, есть точный джойн.
- Комиссия по факту **не однородна**: строка id 255 (Platega, 300 ₽ → 280.80 ₽) = 6.4%, а не 10%. Значит хранить фактический `fee` по строке, а не считать оценку.
- `cms_ro` имеет SELECT только на `tariffs`. Нужен грант на `transactions`, `users`, `platega_payments`, `yookassa_payments` (только SELECT) — **владелец выполняет сам**, см. «Ops».

## Изменения

### 1. Миграция БД (CMS)
Новый файл `db/migrations/2026-11-29-finance-payment-link.sql`, идемпотентный (`IF NOT EXISTS`).
Добавить в `fin_transactions`:
- `gross_amount DECIMAL(15,2) NULL` — сколько заплатил клиент
- `fee_amount DECIMAL(15,2) NULL` — удержано провайдером
- `currency VARCHAR(3) NOT NULL DEFAULT 'RUB'`
- `provider VARCHAR(16) NULL` — 'platega' | 'yookassa'
- `customer_id INTEGER NULL` — `users.id` Bedolaga
- `customer_name VARCHAR(120) NULL` — снапшот имени для отображения
- `customer_telegram_id BIGINT NULL`
- `link_method VARCHAR(16) NULL` — 'external_id' | 'manual' | NULL
- `CREATE UNIQUE INDEX IF NOT EXISTS uq_fin_record_id ON fin_transactions(record_id) WHERE record_id IS NOT NULL;`
Инвариант: `amount` остаётся **нетто**, `amount = gross_amount - fee_amount` для новых платёжных строк.

### 2. Импорт платёжных выписок
`web/backend/api/v1/finance_payments.py`:
- Platega: писать `gross_amount` = `Amount` из CSV, `fee_amount` = `gross - net`, `provider='platega'`.
- YooKassa: `gross_amount` = `amount.value`, `fee_amount` = `gross - net`, `provider='yookassa'`.
- Старые строки не бэкфилить gross (номинал только в тексте) — оставить `NULL`, UI обязан это учитывать.
- Не менять формат `record_id` (на нём держится дедуп и будущий джойн).

### 3. Резолвер «платёж → пользователь»
`web/backend/core/bot_db.py`: добавить read-only функцию `resolve_payments(record_ids: list[str]) -> dict[str, dict]`
- один SELECT: `SELECT external_id, user_id FROM transactions WHERE external_id = ANY($1)`
- один SELECT по `users` для имён: `first_name`, `last_name`, `username`, `telegram_id`
- `customer_name`: `first_name last_name`, иначе `@username`, иначе `telegram_id`, иначе `#user_id`
- устойчивость как у `get_tariffs_result`: таймаут 2 с, кэш 60 с, при ошибке — пустой результат (платежи не ломаются).
Новый модуль `web/backend/core/payment_links.py`: `link_pending(db, limit=500)` — берёт строки с `record_id`, без `customer_id`, проставляет найденное.
Backfill: вызывать из CLI-скрипта `web/backend/scripts/backfill_payment_links.py` (запуск вручную на сервере), не из старта приложения.

### 4. API финансов
`web/backend/api/v1/finance.py`:
- `/data`: в каждой транзакции отдавать `provider`, `gross_amount`, `fee_amount`, `customer_id`, `customer_name`, `customer_telegram_id`.
- `/data`: новые query-фильтры `customer_id: int | None`, `date: str | None` (равенство даты).
- `/data`: в `summary` добавить `turnover` (Σ gross, где NULL → fallback на amount), `fees` (Σ fee), оставить `income/expense/balance` на нетто.
- Pydantic не подключать в этом этапе (отдельная задача), контракт не ломать.

### 5. Аналитика Bedolaga — отделить начислено от кассы
`web/backend/core/bedolaga_analytics.py` + `api/v1/bedolaga/analytics.py`:
- Не менять существующие поля (контракт).
- Добавить в `kpis`: `gross_received_kopeks`, `fees_estimate_kopeks`, `net_received_kopeks`.
- Ставки брать из `fin_settings`: новая настройка `platega_fee_percent` (default 10), существующие `yookassa_commissions` (средневзвешенная). Источник помечать `fee_basis: 'settings'`.
- Явно назвать в ответе `mrr_basis: 'accrued'` не нужно — не ломать; вместо этого в UI подписать MRR как «начислено».

### 6. Frontend
`web/frontend/src/pages/Finance.tsx`:
- Колонка «Участник»: если `customer_id` — `<Link to={'/bedolaga/customers/' + customer_id} className="text-primary-400 hover:underline">{customer_name}</Link>`; иначе текущий текст.
- KPI: добавить «Оборот» и «Комиссия», «Касса (нетто)» сделать главной. При наличии NULL в gross — подпись «частично».
- Читать `useSearchParams`: `customer_id`, `date`, `record` при монтировании → в фильтры; показывать чип «Фильтр: клиент #N» с кнопкой сброса. Запись фильтров в URL не обязательна.
`web/frontend/src/pages/bedolaga/BedolagaCustomerDetail.tsx`:
- Блок транзакций (`~:779-805`): обернуть существующий `<div>` строки в `<Link to={'/finance?customer_id=' + id}>`, стиль `hover:bg-[var(--glass-bg)] transition-colors`. Разметку/поля не менять.
`web/frontend/src/pages/bedolaga/BedolagaRevenue.tsx`:
- В KPI-блоке подписать MRR как «начислено» и добавить строку «Комиссия эквайринга ≈» / «Чистыми ≈» из новых полей, с пометкой «оценка по ставкам».

### 7. Документация (обязательно, иначе задача не закрыта)
- `docs/CODEBASE_INDEX.md`: новые поля `fin_transactions`, новые query-параметры `/admin/finance/api/data`, поля `kpis` аналитики, новые настройки `platega_fee_percent`.
- `PROJECT.md`: раздел про финансы — инвариант «amount = нетто», различие «оборот / комиссия / касса», джойн через `transactions.external_id`.

## Границы

- НЕ трогать прод-БД, НЕ выполнять SQL на живых серверах, НЕ удалять транзакции.
- НЕ переделывать карточку клиента: только ссылка.
- НЕ менять существующие имена полей API/схемы (только добавлять).
- НЕ трогать `db/prod_data.sql` (отдельная задача — гигиена секретов).

## Ops (владелец, вручную)

1. Грант на панели: `GRANT SELECT ON transactions, users, platega_payments, yookassa_payments TO cms_ro;`
2. Применить миграцию: `db/migrations/2026-11-29-finance-payment-link.sql`.
3. Бэкфилл: `python -m scripts.backfill_payment_links` в контейнере API.
4. Сверка: сумма `gross_amount` по платежам ≈ 82 470 ₽ (гросс депозитов бота).

## Проверка (definition of done)

- `backend`: импорт тестового CSV Platega пишет `gross/fee/net` и `provider`; существующий дедуп не сломан.
- Резолвер: для известного `record_id` возвращает `customer_id`; при недоступной БД бота `/data` работает без 500.
- `/data?customer_id=N` возвращает только платежи клиента; `summary.fees` = Σ fee.
- Frontend: ссылка «Финансы → клиент» и «клиент → финансы» работает; сборка/тайпчек проходит.
- Индекс и PROJECT.md обновлены.
