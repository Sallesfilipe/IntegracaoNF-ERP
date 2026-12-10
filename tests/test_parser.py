from decimal import Decimal

import pytest

from nfe_bridge.parser import InvoiceParseError, parse_nfe

from .conftest import FOOD, OUR_CNPJS, sample


def test_parses_authorized_invoice():
    inv = parse_nfe(sample(88412))
    assert inv.number == 88412 and inv.series == 1
    assert inv.issuer.cnpj == FOOD
    assert inv.recipient.cnpj == OUR_CNPJS[0]
    assert len(inv.items) == 3
    first = inv.items[0]
    assert first.supplier_code == "ALM-778" and first.cfop == "5102"
    assert first.quantity == Decimal("30") and first.total == Decimal("942.00")
    assert inv.total == sum(i.total for i in inv.items)


def test_accepts_nfe_without_proc_wrapper():
    xml = sample(88412).decode()
    start, end = xml.index("<NFe>"), xml.index("</NFe>") + len("</NFe>")
    bare = '<?xml version="1.0"?>' + xml[start:end].replace("<NFe>", '<NFe xmlns="http://www.portalfiscal.inf.br/nfe">')
    assert parse_nfe(bare).number == 88412


def test_rejects_doctype():
    with pytest.raises(InvoiceParseError, match="DOCTYPE"):
        parse_nfe(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x/>')


def test_rejects_non_nfe():
    with pytest.raises(InvoiceParseError, match="infNFe"):
        parse_nfe(b"<invoice/>")


def test_rejects_issuer_that_differs_from_key():
    xml = sample(88412).decode().replace(f"<CNPJ>{FOOD}</CNPJ>", "<CNPJ>90000009000195</CNPJ>", 1)
    with pytest.raises(InvoiceParseError, match="CNPJ do emitente"):
        parse_nfe(xml)


def test_missing_required_field():
    xml = sample(88412).decode().replace("<CFOP>5102</CFOP>", "", 1)
    with pytest.raises(InvoiceParseError, match="CFOP"):
        parse_nfe(xml)


def test_bad_number():
    xml = sample(88412).decode().replace("<vNF>", "<vNF>x", 1)
    with pytest.raises(InvoiceParseError, match="vNF"):
        parse_nfe(xml)
