"""ERP boundary.

The rest of the code only knows the `ErpGateway` protocol. `InMemoryErp` is a
fake used for the demo and the tests; a real deployment implements the same
five methods against the ERP's web services (SOAP or REST) and nothing else
in the project changes.
"""

from __future__ import annotations

import itertools
import json
import threading
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class MovementLine:
    product_code: str
    quantity: Decimal
    unit_price: Decimal
    total: Decimal


@dataclass(frozen=True)
class Movement:
    """What we ask the ERP to create: a purchase/receiving document."""

    access_key: str
    supplier_cnpj: str
    company_cnpj: str
    number: int
    series: int
    operation_nature: str
    total: Decimal
    lines: tuple[MovementLine, ...]
    cost_centers: tuple[tuple[str, Decimal], ...]


class ErpError(RuntimeError):
    """The ERP refused the request. The message is shown to the operator."""


class ErpGateway(Protocol):
    def supplier_exists(self, cnpj: str) -> bool: ...
    def product_exists(self, code: str) -> bool: ...
    def cost_center_exists(self, code: str) -> bool: ...
    def find_movement(self, access_key: str) -> str | None: ...
    def create_movement(self, movement: Movement) -> str: ...


@dataclass
class InMemoryErp:
    suppliers: set[str] = field(default_factory=set)
    products: dict[str, str] = field(default_factory=dict)       # code -> description
    cost_centers: dict[str, str] = field(default_factory=dict)   # code -> name
    movements: dict[str, Movement] = field(default_factory=dict)  # erp id -> movement
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1001), repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def from_json(cls, path: str | Path) -> InMemoryErp:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            suppliers=set(data.get("suppliers", [])),
            products=dict(data.get("products", {})),
            cost_centers=dict(data.get("cost_centers", {})),
        )

    def supplier_exists(self, cnpj: str) -> bool:
        return cnpj in self.suppliers

    def product_exists(self, code: str) -> bool:
        return code in self.products

    def cost_center_exists(self, code: str) -> bool:
        return code in self.cost_centers

    def find_movement(self, access_key: str) -> str | None:
        return next((mid for mid, m in self.movements.items() if m.access_key == access_key), None)

    def create_movement(self, movement: Movement) -> str:
        with self._lock:
            if self.find_movement(movement.access_key):
                raise ErpError("já existe um movimento com esta chave de acesso")
            unknown = [ln.product_code for ln in movement.lines if ln.product_code not in self.products]
            if unknown:
                raise ErpError(f"produtos desconhecidos: {', '.join(unknown)}")
            movement_id = f"MOV-{next(self._ids)}"
            self.movements[movement_id] = movement
            return movement_id
