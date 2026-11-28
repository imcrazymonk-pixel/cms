"""Unit tests for payment rows: gross/fee/net, resolver, finance filters."""
import pytest
from types import SimpleNamespace

from web.backend.api.v1 import finance, finance_payments as fp
from web.backend.core import bot_db


@pytest.mark.asyncio
async def test_commit_platega_writes_gross_fee_provider(monkeypatch):
    inserted = {}

    async def fake_keys(db, participant):
        return []

    async def fake_ids(db, participant):
        return []

    async def fake_orphan(*args, **kwargs):
        return None

    async def fake_create(db, d, type_, category, participant, amount,
                          description, record_id="", **kwargs):
        inserted.update({
            "amount": amount, "record_id": record_id,
            "gross_amount": kwargs.get("gross_amount"),
            "fee_amount": kwargs.get("fee_amount"),
            "provider": kwargs.get("provider"),
        })
        return 1

    monkeypatch.setattr(fp, "_existing_keys", fake_keys)
    monkeypatch.setattr(fp, "_existing_record_ids", fake_ids)
    monkeypatch.setattr(fp, "_find_orphan", fake_orphan)
    monkeypatch.setattr(fp, "_create_tx", fake_create)

    row = {
        "record_id": "uuid-1", "date": "2026-11-20", "type": "Доход",
        "participant": fp.PLATEGA_PARTICIPANT, "category": "Прибыль",
        "amount": 280.8, "gross": 300.0, "description": "Пополнение", "status": "new",
    }
    result = await fp._commit_platega(object(), [row], ["uuid-1"])

    assert result == {"added": 1, "skipped": 0}
    assert inserted["amount"] == 280.8
    assert inserted["provider"] == "platega"
    assert inserted["gross_amount"] == 300.0
    assert inserted["fee_amount"] == 19.2
    assert round(inserted["gross_amount"] - inserted["fee_amount"], 2) == inserted["amount"]


@pytest.mark.asyncio
async def test_commit_platega_keeps_record_id_dedup(monkeypatch):
    async def fake_keys(db, participant):
        return []

    async def fake_ids(db, participant):
        return ["uuid-1"]

    async def fake_orphan(*args, **kwargs):
        return None

    async def fake_create(*args, **kwargs):
        raise AssertionError("duplicate must not be inserted")

    monkeypatch.setattr(fp, "_existing_keys", fake_keys)
    monkeypatch.setattr(fp, "_existing_record_ids", fake_ids)
    monkeypatch.setattr(fp, "_find_orphan", fake_orphan)
    monkeypatch.setattr(fp, "_create_tx", fake_create)

    row = {
        "record_id": "uuid-1", "date": "2026-11-20", "type": "Доход",
        "participant": fp.PLATEGA_PARTICIPANT, "category": "Прибыль",
        "amount": 280.8, "gross": 300.0, "description": "Пополнение", "status": "new",
    }
    result = await fp._commit_platega(object(), [row], ["uuid-1"])
    assert result == {"added": 0, "skipped": 1}


@pytest.mark.asyncio
async def test_commit_yookassa_writes_gross_fee_provider(monkeypatch):
    inserted = {}

    async def fake_keys(db, participant):
        return []

    async def fake_ids(db, participant):
        return []

    async def fake_orphan(*args, **kwargs):
        return None

    async def fake_create(db, d, type_, category, participant, amount,
                          description, record_id="", **kwargs):
        inserted.update({
            "amount": amount, "record_id": record_id,
            "gross_amount": kwargs.get("gross_amount"),
            "fee_amount": kwargs.get("fee_amount"),
            "provider": kwargs.get("provider"),
        })
        return 1

    monkeypatch.setattr(fp, "_existing_keys", fake_keys)
    monkeypatch.setattr(fp, "_existing_record_ids", fake_ids)
    monkeypatch.setattr(fp, "_find_orphan", fake_orphan)
    monkeypatch.setattr(fp, "_create_tx", fake_create)

    row = {
        "record_id": "yk_pay-1", "date": "2026-11-20", "type": "Доход",
        "participant": fp.YOOKASSA_PARTICIPANT, "category": "Прибыль",
        "amount": 970.0, "gross": 1000.0, "description": "Пополнение", "status": "new",
    }
    result = await fp._commit_yk(object(), [row], ["yk_pay-1"])

    assert result == {"added": 1, "skipped": 0}
    assert inserted["provider"] == "yookassa"
    assert inserted["gross_amount"] == 1000.0
    assert inserted["fee_amount"] == 30.0


@pytest.mark.asyncio
async def test_resolve_payments_maps_customer(monkeypatch):
    bot_db.clear_cache()

    async def fake_read(engine, record_ids):
        return {
            "pay-1": {
                "customer_id": 189,
                "customer_name": "Armen",
                "customer_telegram_id": 515449275,
            }
        }

    monkeypatch.setattr(bot_db, "_config", SimpleNamespace(url="x"))
    monkeypatch.setattr(bot_db, "_get_engine", lambda: object())
    monkeypatch.setattr(bot_db, "_read_payments", fake_read)

    resolved = await bot_db.resolve_payments(["pay-1", "missing"])
    assert resolved["pay-1"]["customer_id"] == 189
    assert "missing" not in resolved
    bot_db.clear_cache()


@pytest.mark.asyncio
async def test_resolve_payments_disabled_returns_empty(monkeypatch):
    bot_db.clear_cache()

    async def fake_ensure():
        return False

    monkeypatch.setattr(bot_db, "_config", None)
    monkeypatch.setattr(bot_db, "ensure_config", fake_ensure)
    monkeypatch.setattr(bot_db, "env_config", lambda: None)
    monkeypatch.setattr(bot_db, "_get_engine", lambda: None)

    assert await bot_db.resolve_payments(["pay-1"]) == {}
    bot_db.clear_cache()


def test_finance_filters_customer_and_date():
    where, params = finance._build_filters({"customer_id": "189", "date": "2026-11-20"})
    assert "customer_id = :fcustomer_id" in where
    assert "date = :fdate" in where
    assert params == {"fcustomer_id": 189, "fdate": "2026-11-20"}


@pytest.mark.asyncio
async def test_summary_adds_turnover_fees_partial(monkeypatch):
    rows = [
        SimpleNamespace(type="income", category="Прибыль", participant="Platega",
                        description="", amount=280.80, gross_amount=300.0, fee_amount=19.2),
        SimpleNamespace(type="income", category="Прибыль", participant="YooKassa",
                        description="", amount=100.0, gross_amount=None, fee_amount=None),
        SimpleNamespace(type="expense", category="Сервер", participant="Host",
                        description="", amount=50.0, gross_amount=None, fee_amount=None),
    ]

    class Session:
        async def execute(self, statement, params=None):
            if "fin_settings" in str(statement):
                return Result()
            return Result(rows)

    class Result:
        def __init__(self, values=None):
            self.values = values or []

        def fetchall(self):
            return self.values

    summary = await finance._summary(Session())
    assert summary["income"] == 380.8
    assert summary["expense"] == 50.0
    assert summary["turnover"] == 400.0
    assert summary["fees"] == 19.2
    assert summary["gross_partial"] is True
    assert summary["balance"] == 330.8

# ── Bedolaga acquiring fee estimate ─────────────────────────────────────

from web.backend.core import bedolaga_analytics as ba


def test_fee_rates_from_settings_parse_defaults_and_overrides():
    rates = ba._fee_rates_from_settings({
        "platega_fee_percent": "8",
        "yookassa_commissions": '{"bank_card":4,"sbp":0}',
    })
    assert rates["platega_fee_percent"] == 8.0
    # Missing methods keep registry defaults: (4+0+3+3+3+6+3+3) / 8.
    assert rates["yookassa_fee_percent"] == 3.125
    assert rates["fee_basis"] == "settings"


def test_fees_estimate_uses_payment_method_rates():
    now = ba.now_msk()
    raw = ba.RawData(
        users=ba.PageResult(items=[], total=0, pages_loaded=1),
        transactions=ba.PageResult(items=[
            {
                "type": "subscription_payment", "amount_kopeks": -100000,
                "payment_method": "platega", "created_at": now.isoformat(),
                "is_completed": True,
            },
            {
                "type": "subscription_payment", "amount_kopeks": -100000,
                "payment_method": "yookassa", "created_at": now.isoformat(),
                "is_completed": True,
            },
        ], total=2, pages_loaded=1),
        bot_db={"status": "disabled", "tariffs": []},
        full_stats=None,
        fetched_at=now,
        fee_rates={
            "platega_fee_percent": 10.0,
            "yookassa_fee_percent": 3.0,
            "fee_basis": "settings",
        },
    )
    engine = ba.AnalyticsEngine(raw, now=now)
    start, end = ba.parse_month(ba.month_key(now))
    assert engine._fees_estimate(start, end) == 13000
