import sqlite3
from decimal import Decimal

import pytest

from nfe_bridge.erp import ErpError
from nfe_bridge.models import Allocation, Status
from nfe_bridge.service import PostingError, parse_allocations

from .conftest import OFFICE, sample

D = Decimal


def make_ready(service, number=1201):
    res = service.ingest(sample(number))
    inv = service.invoice(res.access_key)
    for it in inv.items:
        service.repo.set_product_link(inv.issuer.cnpj, it.supplier_code, "MAT-0001")
    assert service.set_allocations(res.access_key, [Allocation("1.01", D(100))], actor="t") == []
    assert service.repo.get_invoice(res.access_key).status is Status.READY
    return res.access_key


def test_ingest_is_idempotent(service):
    first = service.ingest(sample(1201))
    again = service.ingest(sample(1201))
    assert first.created and not again.created
    assert again.access_key == first.access_key
    assert len(service.repo.list_invoices()) == 1


def test_ingest_rejects_garbage(service):
    res = service.ingest(b"not xml")
    assert res.error and res.access_key is None


def test_new_invoice_is_pending_with_reasons(service):
    res = service.ingest(sample(1201))
    assert res.status is Status.PENDING
    codes = {i.code for i in service.evaluate(res.access_key).issues}
    assert codes == {"product_unlinked", "allocation_missing"}


def test_product_link_unblocks_other_invoices_of_same_supplier(service):
    a = service.ingest(sample(1201)).access_key
    b = service.ingest(sample(1257)).access_key
    for key in (a, b):
        service.set_allocations(key, [Allocation("1.01", D(100))], actor="t")
    service.link_product(a, "PE-001", "MAT-0001", actor="t")
    service.link_product(a, "PE-014", "MAT-0002", actor="t")
    assert service.repo.get_invoice(a).status is Status.READY
    # 1257 shares PE-001 but still has PE-099 unlinked
    assert [i.code for i in service.evaluate(b).issues] == ["product_unlinked"]
    service.link_product(b, "PE-099", "MAT-0003", actor="t")
    assert service.repo.get_invoice(b).status is Status.READY


def test_link_to_unknown_product_is_refused(service):
    key = service.ingest(sample(1201)).access_key
    with pytest.raises(ValueError, match="não existe"):
        service.link_product(key, "PE-001", "NOPE", actor="t")


def test_allocation_becomes_supplier_default(service):
    key = service.ingest(sample(1201)).access_key
    service.set_allocations(key, [Allocation("1.01", D(70)), Allocation("1.02", D(30))], actor="t")
    assert {a.cost_center for a in service.repo.default_allocations(OFFICE)} == {"1.01", "1.02"}
    next_key = service.ingest(sample(1257)).access_key
    assert service.repo.allocations(next_key) == service.repo.allocations(key)


def test_invalid_allocation_is_not_saved(service):
    key = service.ingest(sample(1201)).access_key
    issues = service.set_allocations(key, [Allocation("1.01", D(50))], actor="t")
    assert issues and service.repo.allocations(key) == []


def test_post_creates_movement_with_exact_split(service, erp):
    key = make_ready(service)
    thirds = [Allocation(c, D(1) / 3 * 100) for c in ("1.01", "1.02", "3.01")]
    # 1/3 each does not add up to exactly 100 -> refused, previous split kept
    assert service.set_allocations(key, thirds, actor="t")
    assert service.repo.get_invoice(key).status is Status.READY
    service.set_allocations(key, parse_allocations([("1.01", "33,33"), ("1.02", "33.33"), ("3.01", "33.34")]),
                            actor="t")
    erp_id = service.post(key, actor="t")
    movement = erp.movements[erp_id]
    assert sum(v for _, v in movement.cost_centers) == movement.total
    assert service.repo.get_invoice(key).status is Status.POSTED


def test_post_twice_returns_same_id(service, erp):
    key = make_ready(service)
    assert service.post(key, actor="t") == service.post(key, actor="t")
    assert len(erp.movements) == 1


def test_post_reconciles_when_erp_already_has_it(service, erp):
    """Simulates a timeout: the ERP committed but we never saved the answer."""
    key = make_ready(service)
    movement = service.build_movement(key)
    erp_id = erp.create_movement(movement)
    assert service.post(key, actor="t") == erp_id
    assert len(erp.movements) == 1
    assert service.repo.audit_trail(key)[0]["action"] == "post_reconciled"


def test_erp_failure_sets_error_and_keeps_others_going(service, erp, monkeypatch):
    a = make_ready(service, 1201)
    b = make_ready(service, 1257)
    real = erp.create_movement

    def flaky(m):
        if m.access_key == a:
            raise ErpError("ERP fora do ar")
        return real(m)

    monkeypatch.setattr(erp, "create_movement", flaky)
    outcome = service.post_all_ready(actor="t")
    assert outcome[a].startswith("error") and outcome[b].startswith("MOV-")
    row = service.repo.get_invoice(a)
    assert row.status is Status.ERROR and row.last_error == "ERP fora do ar"


def test_not_ready_cannot_post(service):
    key = service.ingest(sample(17)).access_key
    with pytest.raises(PostingError, match="fornecedor"):
        service.post(key, actor="t")


def test_audit_is_append_only(service):
    service.ingest(sample(1201))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        service.repo._conn.execute("DELETE FROM audit")


def test_parse_allocations():
    assert parse_allocations([("1.01", "50,5"), ("", ""), ("1.02", "49.5")]) == [
        Allocation("1.01", D("50.5")), Allocation("1.02", D("49.5"))]
    with pytest.raises(ValueError):
        parse_allocations([("1.01", "abc")])
