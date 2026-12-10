"""Generate fictional NF-e XML files and a matching fake ERP seed.

Every company name, CNPJ and product here is invented. CNPJs get valid check
digits so the validators accept them, but the 12-digit bases were picked
arbitrarily and are not meant to match any real company.

    python scripts/generate_samples.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nfe_bridge.documents import build_access_key, cnpj_check_digits  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "examples"


def cnpj(base12: str) -> str:
    return base12 + cnpj_check_digits(base12)


OUR_COMPANY = ("Empresa Demo S.A.", cnpj("900000010001"))
OUR_BRANCH = ("Empresa Demo S.A. - Filial", cnpj("900000010002"))

SUPPLIERS = {
    "office": ("Papelaria Exemplo Ltda", cnpj("900000020001")),
    "food": ("Distribuidora Ficticia de Alimentos Ltda", cnpj("900000030001")),
    "tech": ("Loja Demo de Informatica Ltda", cnpj("900000040001")),
    "new": ("Fornecedor Novo Exemplo ME", cnpj("900000050001")),  # not in the ERP on purpose
}

INVOICES = [
    # supplier, recipient, number, date, items [(code, desc, ncm, cfop, unit, qty, price)]
    ("office", OUR_COMPANY, 1201, "2026-11-03T09:15:00-03:00", [
        ("PE-001", "Papel sulfite A4 75g (resma)", "48025610", "5102", "UN", "40", "27.90"),
        ("PE-014", "Caneta esferografica azul (cx 50)", "96081000", "5102", "CX", "6", "42.50"),
    ]),
    ("food", OUR_COMPANY, 88412, "2026-11-05T14:02:00-03:00", [
        ("ALM-778", "Arroz tipo 1 5kg", "10063021", "5102", "PCT", "30", "31.40"),
        ("ALM-112", "Feijao carioca 1kg", "07133399", "5102", "PCT", "45", "8.75"),
        ("ALM-305", "Oleo de soja 900ml", "15079011", "5102", "UN", "24", "7.89"),
    ]),
    ("tech", OUR_BRANCH, 5530, "2026-11-10T10:40:00-03:00", [
        ("NB-15-I5", "Notebook 15 pol. i5 16GB", "84713012", "6102", "UN", "3", "4299.00"),
        ("MS-USB", "Mouse optico USB", "84716053", "6102", "UN", "3", "39.90"),
    ]),
    ("office", OUR_COMPANY, 1257, "2026-11-18T08:05:00-03:00", [
        ("PE-001", "Papel sulfite A4 75g (resma)", "48025610", "5102", "UN", "20", "27.90"),
        ("PE-099", "Grampeador de mesa 26/6", "84729010", "5102", "UN", "4", "36.00"),
    ]),
    ("new", OUR_COMPANY, 17, "2026-11-21T16:30:00-03:00", [
        ("SV-LIMP", "Kit de limpeza", "34022000", "5102", "KIT", "10", "54.00"),
    ]),
    ("tech", OUR_BRANCH, 5602, "2026-12-01T11:20:00-03:00", [
        ("MON-24", "Monitor 24 pol. Full HD", "85285200", "6102", "UN", "5", "899.00"),
    ]),
]


def item_xml(n: int, code, desc, ncm, cfop, unit, qty, price) -> tuple[str, str]:
    from decimal import Decimal

    total = (Decimal(qty) * Decimal(price)).quantize(Decimal("0.01"))
    xml = f"""
      <det nItem="{n}">
        <prod>
          <cProd>{code}</cProd><cEAN>SEM GTIN</cEAN><xProd>{desc}</xProd><NCM>{ncm}</NCM>
          <CFOP>{cfop}</CFOP><uCom>{unit}</uCom><qCom>{qty}.0000</qCom><vUnCom>{price}</vUnCom>
          <vProd>{total}</vProd><cEANTrib>SEM GTIN</cEANTrib><uTrib>{unit}</uTrib>
          <qTrib>{qty}.0000</qTrib><vUnTrib>{price}</vUnTrib><indTot>1</indTot>
        </prod>
      </det>"""
    return xml, str(total)


def invoice_xml(supplier_key, recipient, number, date, items) -> tuple[str, str]:
    from decimal import Decimal

    s_name, s_cnpj = SUPPLIERS[supplier_key]
    r_name, r_cnpj = recipient
    key = build_access_key("35", date[2:4] + date[5:7], s_cnpj, "55", 1, number, "1", f"{number * 7919 % 10**8:08d}")
    dets, total = [], Decimal(0)
    for i, it in enumerate(items, start=1):
        xml, t = item_xml(i, *it)
        dets.append(xml)
        total += Decimal(t)
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe>
    <infNFe Id="NFe{key}" versao="4.00">
      <ide>
        <cUF>35</cUF><natOp>Venda de mercadoria</natOp><mod>55</mod><serie>1</serie>
        <nNF>{number}</nNF><dhEmi>{date}</dhEmi><tpNF>1</tpNF><tpAmb>2</tpAmb>
      </ide>
      <emit><CNPJ>{s_cnpj}</CNPJ><xNome>{s_name}</xNome></emit>
      <dest><CNPJ>{r_cnpj}</CNPJ><xNome>{r_name}</xNome></dest>{''.join(dets)}
      <total><ICMSTot><vProd>{total:.2f}</vProd><vNF>{total:.2f}</vNF></ICMSTot></total>
    </infNFe>
  </NFe>
  <protNFe versao="4.00"><infProt><tpAmb>2</tpAmb><chNFe>{key}</chNFe><cStat>100</cStat></infProt></protNFe>
</nfeProc>
"""
    return key, xml


def main() -> None:
    notes = OUT / "invoices"
    notes.mkdir(parents=True, exist_ok=True)
    for old in notes.glob("*.xml"):
        old.unlink()
    for spec in INVOICES:
        key, xml = invoice_xml(*spec)
        (notes / f"{key}-nfe.xml").write_text(xml, encoding="utf-8")

    seed = {
        "_comment": "Fake ERP data for the demo. All names and codes are fictional.",
        "suppliers": [SUPPLIERS[k][1] for k in ("office", "food", "tech")],
        "products": {
            "MAT-0001": "Papel A4", "MAT-0002": "Canetas", "MAT-0003": "Grampeador",
            "ALI-0100": "Arroz", "ALI-0101": "Feijao", "ALI-0102": "Oleo de soja",
            "TI-0500": "Notebook", "TI-0501": "Mouse", "TI-0502": "Monitor",
            "LIM-0900": "Material de limpeza",
        },
        "cost_centers": {
            "1.01": "Administrativo", "1.02": "Financeiro", "2.01": "Cozinha",
            "3.01": "Tecnologia", "3.02": "Laboratorio",
        },
    }
    (OUT / "erp_seed.json").write_text(json.dumps(seed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Links and splits an operator would already have made, so the demo starts with a mix of statuses.
    setup = {
        "_comment": "Pre-existing product links and default cost-center splits for the demo.",
        "product_links": [
            [SUPPLIERS["office"][1], "PE-001", "MAT-0001"],
            [SUPPLIERS["office"][1], "PE-014", "MAT-0002"],
            [SUPPLIERS["food"][1], "ALM-778", "ALI-0100"],
            [SUPPLIERS["food"][1], "ALM-112", "ALI-0101"],
            [SUPPLIERS["food"][1], "ALM-305", "ALI-0102"],
        ],
        "default_allocations": {
            SUPPLIERS["office"][1]: {"1.01": "70", "1.02": "30"},
            SUPPLIERS["food"][1]: {"2.01": "100"},
        },
    }
    (OUT / "demo_setup.json").write_text(json.dumps(setup, indent=2) + "\n", encoding="utf-8")

    print(f"{len(INVOICES)} invoices in {notes.relative_to(ROOT)}")
    print("our companies:", OUR_COMPANY[1], OUR_BRANCH[1])


if __name__ == "__main__":
    main()
