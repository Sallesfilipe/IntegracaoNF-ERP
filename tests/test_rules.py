import random
from dataclasses import replace
from decimal import Decimal

from nfe_bridge import rules
from nfe_bridge.models import Allocation
from nfe_bridge.parser import parse_nfe

from .conftest import CFOP, OUR_CNPJS, sample

D = Decimal


def alloc(**split):
    return [Allocation(cc.replace("_", "."), D(p)) for cc, p in split.items()]


def test_split_adds_up_exactly():
    parts = rules.split_amount(D("100.00"), alloc(a=D("33.33"), b=D("33.33"), c=D("33.34")))
    assert sum(v for _, v in parts) == D("100.00")


def test_split_thirds_of_ten():
    parts = dict(rules.split_amount(D("10.00"), [Allocation(c, D(1) / 3 * 100) for c in "abc"]))
    assert sorted(parts.values()) == [D("3.33"), D("3.33"), D("3.34")]


def test_split_never_loses_a_cent_randomized():
    rnd = random.Random(42)
    for _ in range(500):
        amount = D(rnd.randint(1, 10_000_000)) / 100
        cuts = sorted(rnd.sample(range(1, 10_000), rnd.randint(0, 4)))
        bounds = [0, *cuts, 10_000]
        pairs = zip(bounds, bounds[1:], strict=False)
        allocations = [Allocation(f"cc{i}", D(b - a) / 100) for i, (a, b) in enumerate(pairs)]
        parts = rules.split_amount(amount, allocations)
        assert sum(v for _, v in parts) == amount
        assert all(v >= 0 for _, v in parts)


def test_validate_allocations_collects_everything():
    issues = rules.validate_allocations(
        [Allocation("1.01", D("60")), Allocation("1.01", D("30")), Allocation("9.99", D("0"))],
        cost_center_exists=lambda c: c != "9.99")
    codes = {i.code for i in issues}
    assert codes == {"allocation_duplicate", "allocation_non_positive", "cost_center_unknown", "allocation_not_100"}


def test_validate_allocations_ok_and_missing():
    assert rules.validate_allocations(alloc(a="70", b="30"), lambda c: True) == []
    assert rules.validate_allocations([], lambda c: True)[0].code == "allocation_missing"


def test_mixed_natures_block():
    inv = parse_nfe(sample(1201))
    nature, issues = rules.operation_nature(inv, {"5102": "A"})
    assert nature == "A" and issues == []
    mixed = replace(inv, items=(inv.items[0], replace(inv.items[1], cfop="6102")))
    nature, issues = rules.operation_nature(mixed, {"5102": "A", "6102": "B"})
    assert nature is None and issues[0].code == "mixed_natures"


def test_evaluate_reports_all_issues_in_one_pass():
    inv = parse_nfe(sample(17))  # supplier not in the ERP, nothing linked
    ev = rules.evaluate(inv, our_cnpjs=OUR_CNPJS, cfop_map=CFOP, supplier_exists=lambda c: False,
                        product_link=lambda s, c: None, product_exists=lambda c: True,
                        cost_center_exists=lambda c: True, allocations=[])
    assert {i.code for i in ev.issues} == {"supplier_unknown", "product_unlinked", "allocation_missing"}
    assert not ev.ready


def test_evaluate_ready():
    inv = parse_nfe(sample(1201))
    ev = rules.evaluate(inv, our_cnpjs=OUR_CNPJS, cfop_map=CFOP, supplier_exists=lambda c: True,
                        product_link=lambda s, c: "P", product_exists=lambda c: True,
                        cost_center_exists=lambda c: True, allocations=alloc(a="100"))
    assert ev.ready and ev.operation_nature == "PURCHASE-SUPPLIES"


def test_other_company_is_flagged():
    inv = parse_nfe(sample(1201))
    ev = rules.evaluate(inv, our_cnpjs=["90000009000195"], cfop_map=CFOP, supplier_exists=lambda c: True,
                        product_link=lambda s, c: "P", product_exists=lambda c: True,
                        cost_center_exists=lambda c: True, allocations=alloc(a="100"))
    assert [i.code for i in ev.issues] == ["not_our_company"]
