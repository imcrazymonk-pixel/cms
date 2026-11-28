-- Finance: gross/fee рядом с нетто + привязка платежа к клиенту (idempotent).
-- amount остаётся нетто: amount = gross_amount - fee_amount для новых платёжных строк.
-- Исторический гросс/фи дозаполняются бэкфиллом из БД бота (transactions.amount_kopeks).

ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS gross_amount DECIMAL(15,2) NULL;
ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS fee_amount DECIMAL(15,2) NULL;
ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'RUB';
ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS provider VARCHAR(16) NULL;
ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS customer_id INTEGER NULL;
ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS customer_name VARCHAR(120) NULL;
ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS customer_telegram_id BIGINT NULL;
ALTER TABLE fin_transactions ADD COLUMN IF NOT EXISTS link_method VARCHAR(16) NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_fin_record_id
    ON fin_transactions(record_id)
    WHERE record_id IS NOT NULL;
