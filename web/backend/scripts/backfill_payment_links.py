"""Backfill `fin_transactions` customer snapshots from the bot database.

Manual run (inside the API container):

    python -m scripts.backfill_payment_links [--limit 500]

Joins `fin_transactions.record_id` to `transactions.external_id` (YooKassa
prefix `yk_` stripped) and fills `customer_id`, `customer_name`,
`customer_telegram_id`, `provider`, `link_method`. Idempotent: only rows with
`customer_id IS NULL` are touched, and a missing bot DB is a no-op.
"""
import argparse
import asyncio
import json
import logging
import sys

from web.backend.core import bot_db
from web.backend.core.database import close_engine, get_session_factory
from web.backend.core.payment_links import link_pending

logger = logging.getLogger(__name__)


async def run(limit: int) -> dict:
    factory = await get_session_factory()
    async with factory() as session:
        summary = await link_pending(session, limit=limit)
        await session.commit()
    return summary


async def _run_and_shutdown(limit: int) -> dict:
    try:
        return await run(limit)
    finally:
        await bot_db.close_engine()
        await close_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=500, help="rows per pass (default 500)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        summary = asyncio.run(_run_and_shutdown(args.limit))
    except Exception as e:  # noqa: BLE001 — CLI exit code is the contract
        logger.error("Backfill failed: %s", e)
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
