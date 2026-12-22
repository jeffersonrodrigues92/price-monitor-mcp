"""Local price history and threshold evaluation. No orders, subscriptions or delivery."""
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal

import httpx
from mcp.server.mcpserver import MCPServer


def money(value):
    if not isinstance(value, str) or not re.fullmatch(r"(0|[1-9]\d{0,13})(\.\d{1,10})?", value):
        raise ValueError("Invalid decimal")
    return Decimal(value)


def key(value):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError("Invalid identifier")
    return value


def quote(pair):
    if not re.fullmatch(r"[A-Z0-9]{2,10}-[A-Z]{3}", pair):
        raise ValueError
    source = "https://api.coinbase.com/v2/prices/" + pair + "/spot"
    with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
        with client.stream("GET", source, headers={"Cache-Control": "no-cache"}) as response:
            response.raise_for_status()
            if int(response.headers.get("age", "0")) > 120:
                raise ValueError
            body = bytearray()
            for part in response.iter_bytes():
                body.extend(part)
                if len(body) > 16384:
                    raise ValueError
    import json
    data = json.loads(body)["data"]
    if data["base"] + "-" + data["currency"] != pair or money(data["amount"]) <= 0:
        raise ValueError
    return {"amount": data["amount"], "currency": data["currency"], "source": source,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def database(root):
    root.mkdir(mode=0o700, exist_ok=True)
    if (not root.is_absolute() or root.resolve() != root or root.stat().st_uid != os.getuid()
            or root.stat().st_mode & 0o077):
        raise ValueError
    db = root / "prices.sqlite3"
    if db.is_symlink() or (db.exists() and (not db.is_file() or db.stat().st_nlink != 1)):
        raise ValueError
    conn = sqlite3.connect(db, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS samples(
        watch TEXT, sample TEXT, currency TEXT, amount TEXT, available INTEGER,
        target TEXT, direction TEXT, matched INTEGER, recorded_at TEXT, PRIMARY KEY(watch,sample))""")
    return conn


def record(root, watch, sample, currency, amount, available, target, direction):
    key(watch)
    key(sample)
    if not re.fullmatch("[A-Z]{3}", currency) or direction not in ("at_most", "at_least"):
        raise ValueError
    price, limit = money(amount), money(target)
    matched = available and (price <= limit if direction == "at_most" else price >= limit)
    with closing(database(root)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        prev = conn.execute("SELECT * FROM samples WHERE watch=? ORDER BY rowid DESC LIMIT 1", (watch,)).fetchone()
        if prev and (prev["currency"] != currency or money(prev["target"]) != limit or prev["direction"] != direction):
            raise ValueError
        prior = conn.execute("SELECT * FROM samples WHERE watch=? AND sample=?", (watch, sample)).fetchone()
        if prior:
            if money(prior["amount"]) != price or bool(prior["available"]) != available:
                raise ValueError
            return {"status": "duplicate", "alert": False, "matched": matched}
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                     (watch, sample, currency, amount, available, target, direction, matched, stamp))
        return {"status": "recorded", "matched": matched, "recorded_at": stamp,
                "alert": bool(matched and not (prev and prev["matched"]))}


def build(root: Path):
    server = MCPServer("price-monitor", instructions="Observations only. Never trade, buy or imply delivery.")

    @server.tool()
    def spot(pair: str) -> dict:
        """Read a public Coinbase spot quote for a BASE-QUOTE pair. Does not persist or alert."""
        try:
            return {"status": "ok", **quote(pair)}
        except Exception:
            return {"status": "unavailable"}

    @server.tool()
    def observe(watch: str, sample: str, currency: str, amount: str, available: bool,
                target: str, direction: Literal["at_most", "at_least"]) -> dict:
        """Record a confirmed all-in price. Use a stable watch per variant and sample per check.
        Submit in time order. A new threshold entry returns alert=true. The host handles delivery."""
        try:
            return record(root, watch, sample, currency, amount, available, target, direction)
        except Exception:
            return {"status": "rejected", "alert": False}

    @server.tool()
    def history(watch: str, limit: int = 30) -> dict:
        """Return the latest 1–100 stored observations of a single watch, newest first."""
        try:
            if not 1 <= limit <= 100:
                raise ValueError
            with closing(database(root)) as conn:
                rows = conn.execute("""SELECT sample,currency,amount,available,target,direction,matched,recorded_at
                                      FROM samples WHERE watch=? ORDER BY rowid DESC LIMIT ?""", (key(watch),limit))
                return {"status": "ok", "samples": [dict(row) for row in rows]}
        except Exception:
            return {"status": "unavailable"}

    return server


def main():
    os.umask(0o077)
    build(Path(os.environ["PRICE_MONITOR_DIR"])).run()


if __name__ == "__main__":
    main()
