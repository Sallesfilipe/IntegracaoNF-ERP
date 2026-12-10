"""SQLite storage: invoices, product links, allocations and an append-only audit log.

SQLite keeps the demo dependency-free; every query is parameterized and lives
here, so moving to PostgreSQL or SQL Server touches only this module.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from .models import Allocation, Status

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    access_key   TEXT PRIMARY KEY,
    status       TEXT NOT NULL,
    issuer_cnpj  TEXT NOT NULL,
    issuer_name  TEXT NOT NULL,
    number       INTEGER NOT NULL,
    total        TEXT NOT NULL,
    issued_at    TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    xml          BLOB NOT NULL,
    erp_id       TEXT,
    last_error   TEXT
);
CREATE INDEX IF NOT EXISTS ix_invoices_status ON invoices(status);

CREATE TABLE IF NOT EXISTS product_links (
    supplier_cnpj TEXT NOT NULL,
    supplier_code TEXT NOT NULL,
    erp_product   TEXT NOT NULL,
    PRIMARY KEY (supplier_cnpj, supplier_code)
);

CREATE TABLE IF NOT EXISTS allocations (
    access_key  TEXT NOT NULL REFERENCES invoices(access_key),
    cost_center TEXT NOT NULL,
    percent     TEXT NOT NULL,
    PRIMARY KEY (access_key, cost_center)
);

CREATE TABLE IF NOT EXISTS default_allocations (
    supplier_cnpj TEXT NOT NULL,
    cost_center   TEXT NOT NULL,
    percent       TEXT NOT NULL,
    PRIMARY KEY (supplier_cnpj, cost_center)
);

CREATE TABLE IF NOT EXISTS audit (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    actor      TEXT NOT NULL,
    action     TEXT NOT NULL,
    access_key TEXT,
    detail     TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class InvoiceRow:
    access_key: str
    status: Status
    issuer_cnpj: str
    issuer_name: str
    number: int
    total: Decimal
    issued_at: str
    received_at: str
    erp_id: str | None
    last_error: str | None


class Repository:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # One connection guarded by SQLite's own locking; fine for a single-process panel.
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    # ----------------------------------------------------------------- invoices

    def add_invoice(self, *, access_key: str, issuer_cnpj: str, issuer_name: str, number: int,
                    total: Decimal, issued_at: str, xml: bytes) -> bool:
        """Insert a new invoice. Returns False if it was already there (idempotent ingest)."""
        cur = self._conn.execute(
            "INSERT OR IGNORE INTO invoices (access_key, status, issuer_cnpj, issuer_name, number, total,"
            " issued_at, received_at, xml) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (access_key, Status.RECEIVED.value, issuer_cnpj, issuer_name, number, str(total),
             issued_at, _now(), xml),
        )
        return cur.rowcount == 1

    def get_xml(self, access_key: str) -> bytes | None:
        row = self._conn.execute("SELECT xml FROM invoices WHERE access_key = ?", (access_key,)).fetchone()
        return bytes(row["xml"]) if row else None

    def get_invoice(self, access_key: str) -> InvoiceRow | None:
        row = self._conn.execute("SELECT * FROM invoices WHERE access_key = ?", (access_key,)).fetchone()
        return self._row(row) if row else None

    def list_invoices(self, status: Status | None = None, limit: int = 200) -> list[InvoiceRow]:
        sql, args = "SELECT * FROM invoices", []
        if status:
            sql += " WHERE status = ?"
            args.append(status.value)
        sql += " ORDER BY issued_at DESC LIMIT ?"
        args.append(limit)
        return [self._row(r) for r in self._conn.execute(sql, args)]

    def count_by_status(self) -> dict[Status, int]:
        counts = {s: 0 for s in Status}
        for r in self._conn.execute("SELECT status, COUNT(*) n FROM invoices GROUP BY status"):
            counts[Status(r["status"])] = r["n"]
        return counts

    def set_status(self, access_key: str, status: Status, *, erp_id: str | None = None,
                   error: str | None = None) -> None:
        self._conn.execute(
            "UPDATE invoices SET status = ?, erp_id = COALESCE(?, erp_id), last_error = ? WHERE access_key = ?",
            (status.value, erp_id, error, access_key),
        )

    @staticmethod
    def _row(r: sqlite3.Row) -> InvoiceRow:
        return InvoiceRow(r["access_key"], Status(r["status"]), r["issuer_cnpj"], r["issuer_name"], r["number"],
                          Decimal(r["total"]), r["issued_at"], r["received_at"], r["erp_id"], r["last_error"])

    # ------------------------------------------------------------ product links

    def product_link(self, supplier_cnpj: str, supplier_code: str) -> str | None:
        row = self._conn.execute(
            "SELECT erp_product FROM product_links WHERE supplier_cnpj = ? AND supplier_code = ?",
            (supplier_cnpj, supplier_code)).fetchone()
        return row["erp_product"] if row else None

    def set_product_link(self, supplier_cnpj: str, supplier_code: str, erp_product: str) -> None:
        self._conn.execute(
            "INSERT INTO product_links VALUES (?, ?, ?) "
            "ON CONFLICT(supplier_cnpj, supplier_code) DO UPDATE SET erp_product = excluded.erp_product",
            (supplier_cnpj, supplier_code, erp_product))

    # -------------------------------------------------------------- allocations

    def allocations(self, access_key: str) -> list[Allocation]:
        rows = self._conn.execute("SELECT cost_center, percent FROM allocations WHERE access_key = ?"
                                  " ORDER BY cost_center", (access_key,))
        return [Allocation(r["cost_center"], Decimal(r["percent"])) for r in rows]

    def default_allocations(self, supplier_cnpj: str) -> list[Allocation]:
        rows = self._conn.execute("SELECT cost_center, percent FROM default_allocations WHERE supplier_cnpj = ?"
                                  " ORDER BY cost_center", (supplier_cnpj,))
        return [Allocation(r["cost_center"], Decimal(r["percent"])) for r in rows]

    def replace_allocations(self, access_key: str, allocations: list[Allocation], *,
                            remember_for_supplier: str | None = None) -> None:
        with self.transaction() as c:
            c.execute("DELETE FROM allocations WHERE access_key = ?", (access_key,))
            c.executemany("INSERT INTO allocations VALUES (?, ?, ?)",
                          [(access_key, a.cost_center, str(a.percent)) for a in allocations])
            if remember_for_supplier:
                c.execute("DELETE FROM default_allocations WHERE supplier_cnpj = ?", (remember_for_supplier,))
                c.executemany("INSERT INTO default_allocations VALUES (?, ?, ?)",
                              [(remember_for_supplier, a.cost_center, str(a.percent)) for a in allocations])

    # -------------------------------------------------------------------- audit

    def audit(self, actor: str, action: str, access_key: str | None = None, detail: str = "") -> None:
        self._conn.execute("INSERT INTO audit (at, actor, action, access_key, detail) VALUES (?, ?, ?, ?, ?)",
                           (_now(), actor, action, access_key, detail))

    def audit_trail(self, access_key: str | None = None, limit: int = 100) -> list[dict]:
        sql, args = "SELECT * FROM audit", []
        if access_key:
            sql += " WHERE access_key = ?"
            args.append(access_key)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self._conn.execute(sql, args)]
