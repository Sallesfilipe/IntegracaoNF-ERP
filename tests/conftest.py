from __future__ import annotations

from pathlib import Path

import pytest

from nfe_bridge.erp import InMemoryErp
from nfe_bridge.repository import Repository
from nfe_bridge.service import BridgeService

ROOT = Path(__file__).resolve().parents[1]
INVOICES = ROOT / "examples" / "invoices"

OUR_CNPJS = ("90000001000129", "90000001000200")
CFOP = {"5102": "PURCHASE-SUPPLIES", "6102": "PURCHASE-SUPPLIES-INTERSTATE"}
OFFICE = "90000002000173"   # Papelaria Exemplo (fictional)
FOOD = "90000003000118"
TECH = "90000004000162"
NEW = "90000005000107"      # not registered in the fake ERP


def sample(number: int) -> bytes:
    """Sample XML by invoice number (nNF)."""
    for path in INVOICES.glob("*.xml"):
        if int(path.name[25:34]) == number:
            return path.read_bytes()
    raise LookupError(number)


@pytest.fixture
def erp() -> InMemoryErp:
    return InMemoryErp.from_json(ROOT / "examples" / "erp_seed.json")


@pytest.fixture
def repo() -> Repository:
    return Repository(":memory:")


@pytest.fixture
def service(repo, erp) -> BridgeService:
    return BridgeService(repo, erp, our_cnpjs=OUR_CNPJS, cfop_natures=CFOP)
