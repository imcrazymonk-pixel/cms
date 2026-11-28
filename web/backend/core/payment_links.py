"""Link finance payment rows to Bedolaga customers via provider external ids.

Join key is `transactions.external_id` from the bot database. YooKassa rows
keep the CMS prefix (`record_id = 'yk_' + payment_id`) and must be stripped
before the lookup; Platega UUIDs are used as-is. The resolver is soft-failing:
when the bot DB is unavailable nothing is updated and the finance page keeps
showing `customer_id: null`.
"""
import logging
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from web.backend.core import bot_db

logger = logging.getLogger(__name__)

YK_PREFIX = "yk_"


def payment_join_key(record_id: str) -> str:
    """Provider payment id used by `transactions.external_id`."""
    value = str(record_id or "").strip()
    if value.startswith(YK_PREFIX):
        return value[len(YK_PREFIX):]
    return value


def provider_of(record_id: str, current: Optional[str] = None) -> Optional[str]:
    """Provider hint for a payment row (never overwrites a stored value)."""
    if current:
        return current
    if str(record_id or "").startswith(YK_PREFIX):
        return "yookassa"
    return "platega" if str(record_id or "").strip() else None


async def link_pending(db: AsyncSession, limit: int = 500) -> dict:
    """Resolve pending payment rows and store customer snapshots.

    Selects up to `limit` finance rows that carry a `record_id` but no
    `customer_id`, resolves them in one bot-DB round trip and updates matches.
    The caller owns the transaction (commit/rollback).
    """
    limit = max(1, int(limit))
    rows = (await db.execute(text(
        "SELECT id, record_id, provider, amount FROM fin_transactions "
        "WHERE record_id IS NOT NULL AND record_id <> '' "
        "AND (customer_id IS NULL OR gross_amount IS NULL) "
        "ORDER BY id ASC LIMIT :limit"
    ), {"limit": limit})).fetchall()

    if not rows:
        return {"checked": 0, "linked": 0, "unresolved": 0}

    key_by_id: dict[int, str] = {}
    for row in rows:
        key = payment_join_key(row.record_id)
        if key:
            key_by_id[int(row.id)] = key

    resolved = await bot_db.resolve_payments(list(dict.fromkeys(key_by_id.values())))

    linked = 0
    for row in rows:
        row_id = int(row.id)
        key = key_by_id.get(row_id)
        info = resolved.get(key) if key else None
        if not info:
            continue
        gross = info.get("gross_amount")
        fee = None
        if gross is not None:
            try:
                net = float(row.amount or 0)
                gross = float(gross)
            except (TypeError, ValueError):
                gross = None
            else:
                if gross + 0.005 >= net:
                    fee = round(gross - net, 2)
                else:
                    gross = None
        result = await db.execute(text(
            "UPDATE fin_transactions SET "
            "customer_id = :customer_id, "
            "customer_name = :customer_name, "
            "customer_telegram_id = :customer_telegram_id, "
            "provider = COALESCE(provider, :provider), "
            "gross_amount = COALESCE(gross_amount, :gross), "
            "fee_amount = COALESCE(fee_amount, :fee), "
            "link_method = 'external_id' "
            "WHERE id = :id AND (customer_id IS NULL OR gross_amount IS NULL)"
        ), {
            "id": row_id,
            "customer_id": info.get("customer_id"),
            "customer_name": info.get("customer_name"),
            "customer_telegram_id": info.get("customer_telegram_id"),
            "provider": provider_of(str(row.record_id or ""), getattr(row, "provider", None)),
            "gross": gross,
            "fee": fee,
        })
        linked += int(result.rowcount or 0)

    return {
        "checked": len(rows),
        "linked": linked,
        "unresolved": len(rows) - linked,
    }
