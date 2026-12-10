"""NF-e XML (layout 4.00) -> Invoice.

Accepts both the signed `<NFe>` and the authorized `<nfeProc>` wrapper.
Uses the standard library parser, which never resolves external entities, and
caps the input size so a hostile upload cannot exhaust memory.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal, InvalidOperation

from .documents import InvalidAccessKey, only_digits, parse_access_key
from .models import Invoice, Item, Party

NS = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
MAX_XML_BYTES = 5 * 1024 * 1024


class InvoiceParseError(ValueError):
    pass


def _text(node: ET.Element | None, path: str, *, required: bool = True) -> str:
    found = node.find(path, NS) if node is not None else None
    if found is None or found.text is None or not found.text.strip():
        if required:
            raise InvoiceParseError(f"campo ausente: {path.replace('nfe:', '')}")
        return ""
    return found.text.strip()


def _decimal(node: ET.Element, path: str) -> Decimal:
    raw = _text(node, path)
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise InvoiceParseError(f"valor não numérico em {path.replace('nfe:', '')}: {raw!r}") from exc


def parse_nfe(xml: bytes | str) -> Invoice:
    data = xml.encode("utf-8") if isinstance(xml, str) else xml
    if len(data) > MAX_XML_BYTES:
        raise InvoiceParseError("arquivo grande demais para uma NF-e")
    if b"<!DOCTYPE" in data[:2048].upper():
        raise InvoiceParseError("DOCTYPE não é permitido em NF-e")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise InvoiceParseError(f"XML inválido: {exc}") from exc

    inf = root.find(".//nfe:infNFe", NS)
    if inf is None:
        raise InvoiceParseError("não é uma NF-e: <infNFe> não encontrado")

    key_attr = only_digits(inf.get("Id", ""))
    try:
        key = parse_access_key(key_attr)
    except InvalidAccessKey as exc:
        raise InvoiceParseError(f"chave de acesso inválida: {exc}") from exc

    ide = inf.find("nfe:ide", NS)
    emit = inf.find("nfe:emit", NS)
    dest = inf.find("nfe:dest", NS)

    issuer = Party(only_digits(_text(emit, "nfe:CNPJ")), _text(emit, "nfe:xNome"))
    if issuer.cnpj != key.issuer_cnpj:
        raise InvoiceParseError("o CNPJ do emitente não bate com o da chave de acesso")
    recipient = Party(only_digits(_text(dest, "nfe:CNPJ")), _text(dest, "nfe:xNome"))

    items = []
    for det in inf.findall("nfe:det", NS):
        prod = det.find("nfe:prod", NS)
        items.append(Item(
            number=int(det.get("nItem", len(items) + 1)),
            supplier_code=_text(prod, "nfe:cProd"),
            description=_text(prod, "nfe:xProd"),
            ncm=_text(prod, "nfe:NCM", required=False),
            cfop=_text(prod, "nfe:CFOP"),
            unit=_text(prod, "nfe:uCom"),
            quantity=_decimal(prod, "nfe:qCom"),
            unit_price=_decimal(prod, "nfe:vUnCom"),
            total=_decimal(prod, "nfe:vProd"),
        ))
    if not items:
        raise InvoiceParseError("nota sem itens")

    total = _decimal(inf, "nfe:total/nfe:ICMSTot/nfe:vNF")
    issued_raw = _text(ide, "nfe:dhEmi")
    try:
        issued_at = datetime.fromisoformat(issued_raw)
    except ValueError as exc:
        raise InvoiceParseError(f"data de emissão inválida: {issued_raw!r}") from exc

    return Invoice(
        access_key=key.value,
        number=int(_text(ide, "nfe:nNF")),
        series=int(_text(ide, "nfe:serie")),
        issued_at=issued_at,
        issuer=issuer,
        recipient=recipient,
        items=tuple(items),
        total=total,
    )
