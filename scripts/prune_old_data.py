#!/usr/bin/env python3
"""
Trim old raw webhook data to keep the SQLite database from growing forever.

Only raw data is touched: webhook_events (and role_events). Sessions and the
daily metrics tables, which the dashboard reads, are kept.

    venv/bin/python scripts/prune_old_data.py --strip-payload-days 30 --dry-run
    venv/bin/python scripts/prune_old_data.py --strip-payload-days 30 --delete-days 365

--strip-payload-days N  clear the stored raw JSON (raw_payload) of events older than N days
--delete-days N         delete raw events older than N days
--vacuum                run VACUUM afterwards to return space to the OS (locks the DB
                        and needs free disk about the size of the DB; stop the service first)

Works in small batches so webhook writes are never blocked for long.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from sqlalchemy import text  # noqa: E402
from database import engine  # noqa: E402

BATCH = 5000


def batched(sql: str, params: dict, dry_run: bool, count_sql: str) -> int:
    with engine.connect() as conn:
        total = conn.execute(text(count_sql), params).scalar() or 0
    if dry_run or total == 0:
        return total
    done = 0
    while True:
        with engine.begin() as conn:
            n = conn.execute(text(sql), {**params, "batch": BATCH}).rowcount
        done += n
        if n < BATCH:
            break
        time.sleep(0.05)  # let webhook writes in between batches
    return done


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strip-payload-days", type=int)
    ap.add_argument("--delete-days", type=int)
    ap.add_argument("--vacuum", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not (args.strip_payload_days or args.delete_days or args.vacuum):
        ap.error("nothing to do: pass --strip-payload-days, --delete-days and/or --vacuum")

    verb = "would" if args.dry_run else "did"
    now = int(time.time())

    if args.strip_payload_days:
        cutoff = now - args.strip_payload_days * 86400
        n = batched(
            "UPDATE webhook_events SET raw_payload = NULL WHERE id IN "
            "(SELECT id FROM webhook_events WHERE ts < :cutoff AND raw_payload IS NOT NULL LIMIT :batch)",
            {"cutoff": cutoff}, args.dry_run,
            "SELECT COUNT(*) FROM webhook_events WHERE ts < :cutoff AND raw_payload IS NOT NULL")
        print(f"{verb} clear raw_payload on {n} events older than {args.strip_payload_days} days")

    if args.delete_days:
        cutoff = now - args.delete_days * 86400
        for table in ("webhook_events", "role_events"):
            n = batched(
                f"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE ts < :cutoff LIMIT :batch)",
                {"cutoff": cutoff}, args.dry_run,
                f"SELECT COUNT(*) FROM {table} WHERE ts < :cutoff")
            print(f"{verb} delete {n} rows from {table} older than {args.delete_days} days")

    if args.vacuum and not args.dry_run:
        print("VACUUM (this can take several minutes on a large DB)...")
        with engine.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT").execute(text("VACUUM"))
        print("done")


if __name__ == "__main__":
    main()
