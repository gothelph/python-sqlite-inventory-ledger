"""Transactional stock movements and an audit trail stored in SQLite."""
import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    sku TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    stock INTEGER NOT NULL DEFAULT 0 CHECK(stock BETWEEN 0 AND 1000000000)
);
CREATE TABLE IF NOT EXISTS movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL REFERENCES items(sku),
    delta INTEGER NOT NULL CHECK(delta != 0),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS movements_sku ON movements(sku, id);
"""


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        return db
    except Exception:
        db.close()
        raise


def check_sku(sku):
    if not isinstance(sku, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", sku):
        raise ValueError("SKU: 1..32 letters, digits, underscores or hyphens")


def add_item(db, sku, name):
    check_sku(sku)
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise ValueError("name must be 1..100 characters")
    with db:
        db.execute("INSERT INTO items(sku,name) VALUES(?,?)", (sku, name))
    return {"sku": sku, "name": name, "stock": 0}


def move(db, sku, delta, reason):
    check_sku(sku)
    reason = reason.strip()
    if type(delta) is not int or delta == 0 or abs(delta) > 1000000000:
        raise ValueError("movement must be a nonzero integer, magnitude at most 1000000000")
    if not 1 <= len(reason) <= 200:
        raise ValueError("reason must be 1..200 characters")
    with db:
        # Reserve the writer before reading the balance; concurrent issues serialize.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT stock FROM items WHERE sku=?", (sku,)).fetchone()
        if row is None:
            raise ValueError("unknown SKU")
        balance = row["stock"] + delta
        if balance < 0:
            raise ValueError("insufficient stock")
        if balance > 1000000000:
            raise ValueError("stock limit exceeded")
        db.execute("UPDATE items SET stock=? WHERE sku=?", (balance, sku))
        db.execute("INSERT INTO movements(sku,delta,reason,created_at) VALUES(?,?,?,?)",
                   (sku, delta, reason, datetime.now(timezone.utc).isoformat(timespec="seconds")))
    return {"sku": sku, "delta": delta, "stock": balance}


def list_items(db):
    return [dict(row) for row in db.execute("SELECT sku,name,stock FROM items ORDER BY sku")]


def history(db, sku, limit=100):
    check_sku(sku)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("limit must be 1..1000")
    if db.execute("SELECT 1 FROM items WHERE sku=?", (sku,)).fetchone() is None:
        raise ValueError("unknown SKU")
    return [dict(row) for row in db.execute(
        "SELECT id,sku,delta,reason,created_at FROM movements WHERE sku=? ORDER BY id DESC LIMIT ?", (sku, limit))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("inventory.db"))
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add")
    add.add_argument("sku")
    add.add_argument("name")
    for command, default_reason in [("receive", "delivery"), ("issue", "usage")]:
        operation = sub.add_parser(command)
        operation.add_argument("sku")
        operation.add_argument("quantity", type=int)
        operation.add_argument("--reason", default=default_reason)
    sub.add_parser("list")
    audit = sub.add_parser("history")
    audit.add_argument("sku")
    audit.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    try:
        with closing(connect(args.db)) as db:
            if args.command == "add":
                result = add_item(db, args.sku, args.name)
            elif args.command == "list":
                result = list_items(db)
            elif args.command == "history":
                result = history(db, args.sku, args.limit)
            else:
                if args.quantity <= 0:
                    raise ValueError("quantity must be positive")
                result = move(db, args.sku, args.quantity if args.command == "receive" else -args.quantity, args.reason)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
