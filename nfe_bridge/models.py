"""Domain objects. Money and quantities are Decimal end to end - never float."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class Status(StrEnum):
    RECEIVED = "received"   # stored, not evaluated yet
    PENDING = "pending"     # needs a human (unmapped product, missing allocation...)
    READY = "ready"         # can be posted to the ERP
    POSTED = "posted"       # created in the ERP
    ERROR = "error"         # ERP rejected it; see the error message


@dataclass(frozen=True)
class Party:
    cnpj: str
    name: str


@dataclass(frozen=True)
class Item:
    number: int
    supplier_code: str
    description: str
    ncm: str
    cfop: str
    unit: str
    quantity: Decimal
    unit_price: Decimal
    total: Decimal


@dataclass(frozen=True)
class Invoice:
    access_key: str
    number: int
    series: int
    issued_at: datetime
    issuer: Party
    recipient: Party
    items: tuple[Item, ...]
    total: Decimal


@dataclass(frozen=True)
class Allocation:
    """Share of an invoice charged to a cost center (Brazilian 'rateio')."""

    cost_center: str
    percent: Decimal


@dataclass(frozen=True)
class Issue:
    """Something that blocks posting. `code` is stable; `message` is for people."""

    code: str
    message: str
    item_number: int | None = None


@dataclass
class Evaluation:
    issues: list[Issue] = field(default_factory=list)      # block posting
    warnings: list[Issue] = field(default_factory=list)    # shown, but do not block
    operation_nature: str | None = None

    @property
    def ready(self) -> bool:
        return not self.issues
