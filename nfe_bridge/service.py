"""Orchestration: ingest -> evaluate -> (human fixes) -> post to the ERP."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from . import rules
from .erp import ErpError, ErpGateway, Movement, MovementLine
from .models import Allocation, Evaluation, Invoice, Status
from .parser import InvoiceParseError, parse_nfe
from .repository import Repository

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class IngestResult:
    access_key: str | None
    created: bool
    status: Status | None = None
    error: str | None = None


class PostingError(RuntimeError):
    pass


class BridgeService:
    def __init__(self, repo: Repository, erp: ErpGateway, *, our_cnpjs, cfop_natures):
        self.repo = repo
        self.erp = erp
        self.our_cnpjs = tuple(our_cnpjs)
        self.cfop_natures = dict(cfop_natures)

    # ------------------------------------------------------------------ ingest

    def ingest(self, xml: bytes, *, actor: str = "system", source: str = "") -> IngestResult:
        try:
            invoice = parse_nfe(xml)
        except InvoiceParseError as exc:
            log.warning("rejected %s: %s", source or "upload", exc)
            return IngestResult(None, False, error=str(exc))

        created = self.repo.add_invoice(
            access_key=invoice.access_key, issuer_cnpj=invoice.issuer.cnpj, issuer_name=invoice.issuer.name,
            number=invoice.number, total=invoice.total, issued_at=invoice.issued_at.isoformat(), xml=xml)
        if not created:
            return IngestResult(invoice.access_key, False, self.repo.get_invoice(invoice.access_key).status)

        # Suppliers usually bill the same cost centers: reuse the last split as a suggestion.
        defaults = self.repo.default_allocations(invoice.issuer.cnpj)
        if defaults:
            self.repo.replace_allocations(invoice.access_key, defaults)
        self.repo.audit(actor, "ingest", invoice.access_key, source)
        status = self.refresh(invoice.access_key)
        return IngestResult(invoice.access_key, True, status)

    def ingest_folder(self, folder: str | Path, *, actor: str = "system") -> list[IngestResult]:
        results = []
        for path in sorted(Path(folder).glob("*.xml")):
            results.append(self.ingest(path.read_bytes(), actor=actor, source=path.name))
        return results

    # ---------------------------------------------------------------- evaluate

    def invoice(self, access_key: str) -> Invoice:
        xml = self.repo.get_xml(access_key)
        if xml is None:
            raise KeyError(access_key)
        return parse_nfe(xml)

    def evaluate(self, access_key: str) -> Evaluation:
        return rules.evaluate(
            self.invoice(access_key),
            our_cnpjs=self.our_cnpjs,
            cfop_map=self.cfop_natures,
            supplier_exists=self.erp.supplier_exists,
            product_link=self.repo.product_link,
            product_exists=self.erp.product_exists,
            cost_center_exists=self.erp.cost_center_exists,
            allocations=self.repo.allocations(access_key),
        )

    def refresh(self, access_key: str) -> Status:
        """Recompute PENDING/READY. Posted invoices are never moved back."""
        row = self.repo.get_invoice(access_key)
        if row.status is Status.POSTED:
            return row.status
        status = Status.READY if self.evaluate(access_key).ready else Status.PENDING
        self.repo.set_status(access_key, status, error=row.last_error if status is Status.PENDING else None)
        return status

    def refresh_open(self) -> None:
        for s in (Status.RECEIVED, Status.PENDING, Status.READY, Status.ERROR):
            for row in self.repo.list_invoices(s, limit=10_000):
                self.refresh(row.access_key)

    # ----------------------------------------------------------- human actions

    def link_product(self, access_key: str, supplier_code: str, erp_product: str, *, actor: str) -> None:
        erp_product = erp_product.strip()
        if not self.erp.product_exists(erp_product):
            raise ValueError(f"o produto {erp_product} não existe no ERP")
        supplier = self.invoice(access_key).issuer.cnpj
        self.repo.set_product_link(supplier, supplier_code, erp_product)
        self.repo.audit(actor, "link_product", access_key, f"{supplier_code} -> {erp_product}")
        # The link is per supplier, so other open invoices from the same supplier may now be ready.
        self.refresh_open()

    def set_allocations(self, access_key: str, allocations: list[Allocation], *, actor: str,
                        remember: bool = True) -> list[rules.Issue]:
        issues = rules.validate_allocations(allocations, self.erp.cost_center_exists)
        if issues:
            return issues
        supplier = self.invoice(access_key).issuer.cnpj
        self.repo.replace_allocations(access_key, allocations, remember_for_supplier=supplier if remember else None)
        self.repo.audit(actor, "set_allocations", access_key,
                        "; ".join(f"{a.cost_center}={a.percent}%" for a in allocations))
        self.refresh(access_key)
        return []

    # -------------------------------------------------------------------- post

    def build_movement(self, access_key: str) -> Movement:
        invoice = self.invoice(access_key)
        ev = self.evaluate(access_key)
        if not ev.ready:
            raise PostingError("; ".join(i.message for i in ev.issues))
        lines = tuple(
            MovementLine(self.repo.product_link(invoice.issuer.cnpj, it.supplier_code), it.quantity,
                         it.unit_price, it.total)
            for it in invoice.items)
        split = rules.split_amount(invoice.total, self.repo.allocations(access_key))
        return Movement(access_key=invoice.access_key, supplier_cnpj=invoice.issuer.cnpj,
                        company_cnpj=invoice.recipient.cnpj, number=invoice.number, series=invoice.series,
                        operation_nature=ev.operation_nature, total=invoice.total, lines=lines,
                        cost_centers=tuple(split))

    def post(self, access_key: str, *, actor: str) -> str:
        row = self.repo.get_invoice(access_key)
        if row is None:
            raise KeyError(access_key)
        if row.status is Status.POSTED:
            return row.erp_id

        # Idempotency: a timeout after the ERP committed must not create a duplicate.
        existing = self.erp.find_movement(access_key)
        if existing:
            self.repo.set_status(access_key, Status.POSTED, erp_id=existing)
            self.repo.audit(actor, "post_reconciled", access_key, existing)
            return existing

        movement = self.build_movement(access_key)
        try:
            erp_id = self.erp.create_movement(movement)
        except ErpError as exc:
            self.repo.set_status(access_key, Status.ERROR, error=str(exc))
            self.repo.audit(actor, "post_failed", access_key, str(exc))
            raise PostingError(str(exc)) from exc
        self.repo.set_status(access_key, Status.POSTED, erp_id=erp_id)
        self.repo.audit(actor, "post", access_key, f"{erp_id} total={movement.total}")
        return erp_id

    def post_all_ready(self, *, actor: str) -> dict[str, str]:
        """Post every READY invoice; one failure does not stop the others."""
        outcome: dict[str, str] = {}
        for row in self.repo.list_invoices(Status.READY, limit=10_000):
            try:
                outcome[row.access_key] = self.post(row.access_key, actor=actor)
            except PostingError as exc:
                outcome[row.access_key] = f"error: {exc}"
        return outcome


def parse_allocations(pairs: list[tuple[str, str]]) -> list[Allocation]:
    """Form input -> allocations; blank rows ignored, bad numbers raise ValueError."""
    result = []
    for cc, pct in pairs:
        cc, pct = cc.strip(), pct.strip().replace(",", ".")
        if not cc and not pct:
            continue
        try:
            result.append(Allocation(cc, Decimal(pct)))
        except Exception as exc:
            raise ValueError(f"percentual inválido para {cc or '(em branco)'}: {pct!r}") from exc
    return result
