"""Business rules that decide whether an invoice can be posted.

Pure functions: they receive everything they need and touch no database or
network, which keeps them trivial to test.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from decimal import ROUND_HALF_UP, Decimal

from .models import Allocation, Evaluation, Invoice, Issue

CENT = Decimal("0.01")
HUNDRED = Decimal("100")


def operation_nature(invoice: Invoice, cfop_map: Mapping[str, str]) -> tuple[str | None, list[Issue]]:
    """All items must map to the same ERP operation nature (from the CFOP)."""
    natures: dict[str, set[str]] = {}
    issues: list[Issue] = []
    for item in invoice.items:
        nature = cfop_map.get(item.cfop)
        if nature is None:
            issues.append(Issue("cfop_unmapped", f"CFOP {item.cfop} sem natureza de operação configurada",
                                item.number))
        else:
            natures.setdefault(nature, set()).add(item.cfop)
    if len(natures) > 1:
        issues.append(Issue("mixed_natures", "itens com naturezas de operação diferentes: "
                            + ", ".join(sorted(natures))))
        return None, issues
    return (next(iter(natures)) if natures else None), issues


def validate_allocations(allocations: Iterable[Allocation],
                         cost_center_exists: Callable[[str], bool]) -> list[Issue]:
    allocations = list(allocations)
    if not allocations:
        return [Issue("allocation_missing", "falta o rateio por centro de custo")]
    issues: list[Issue] = []
    seen: set[str] = set()
    for a in allocations:
        if a.cost_center in seen:
            issues.append(Issue("allocation_duplicate", f"centro de custo {a.cost_center} repetido"))
        seen.add(a.cost_center)
        if a.percent <= 0:
            issues.append(Issue("allocation_non_positive", f"centro de custo {a.cost_center} com {a.percent}%"))
        if not cost_center_exists(a.cost_center):
            issues.append(Issue("cost_center_unknown", f"centro de custo {a.cost_center} não existe no ERP"))
    total = sum((a.percent for a in allocations), Decimal(0))
    if total != HUNDRED:
        issues.append(Issue("allocation_not_100", f"o rateio soma {total}%, deveria somar 100%"))
    return issues


def split_amount(amount: Decimal, allocations: Iterable[Allocation]) -> list[tuple[str, Decimal]]:
    """Split money by percentage so the parts always add up to the exact amount.

    Rounding leftovers (cents) go to the largest shares first (largest remainder method).
    """
    allocations = list(allocations)
    raw = [(a.cost_center, amount * a.percent / HUNDRED) for a in allocations]
    floored = [(cc, value.quantize(CENT, rounding="ROUND_DOWN")) for cc, value in raw]
    leftover_cents = int(((amount - sum(v for _, v in floored)) / CENT).to_integral_value(ROUND_HALF_UP))
    order = sorted(range(len(raw)), key=lambda i: raw[i][1] - floored[i][1], reverse=True)
    result = [list(p) for p in floored]
    for i in order[:leftover_cents]:
        result[i][1] += CENT
    return [(cc, v) for cc, v in result]


def evaluate(invoice: Invoice, *,
             our_cnpjs: Iterable[str],
             cfop_map: Mapping[str, str],
             supplier_exists: Callable[[str], bool],
             product_link: Callable[[str, str], str | None],
             product_exists: Callable[[str], bool],
             cost_center_exists: Callable[[str], bool],
             allocations: Iterable[Allocation],
             tolerance: Decimal = CENT) -> Evaluation:
    """Run every rule and collect *all* issues, so the operator fixes them in one pass."""
    ev = Evaluation()

    if invoice.recipient.cnpj not in set(our_cnpjs):
        ev.issues.append(Issue("not_our_company",
                               f"destinatário {invoice.recipient.cnpj} não é uma das nossas empresas"))

    if not supplier_exists(invoice.issuer.cnpj):
        ev.issues.append(Issue("supplier_unknown", f"fornecedor {invoice.issuer.name} não está cadastrado no ERP"))

    items_total = sum((i.total for i in invoice.items), Decimal(0))
    if abs(items_total - invoice.total) > tolerance:
        # Freight, discounts and taxes can legitimately differ: warn, do not block.
        ev.warnings.append(Issue("total_mismatch", f"os itens somam {items_total} e o total da nota é "
                                                      f"{invoice.total} (frete, desconto ou impostos?)"))

    for item in invoice.items:
        linked = product_link(invoice.issuer.cnpj, item.supplier_code)
        if linked is None:
            ev.issues.append(Issue("product_unlinked",
                                   f"item {item.number} ({item.description}) sem produto do ERP vinculado",
                                   item.number))
        elif not product_exists(linked):
            ev.issues.append(Issue("product_gone", f"o produto {linked} não existe mais no ERP", item.number))

    ev.operation_nature, nature_issues = operation_nature(invoice, cfop_map)
    ev.issues.extend(nature_issues)
    ev.issues.extend(validate_allocations(allocations, cost_center_exists))
    return ev
