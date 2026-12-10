"""Command line.

    python -m nfe_bridge demo            # load the fictional sample invoices
    python -m nfe_bridge ingest [FOLDER] # read XML files from a folder (default: inbox)
    python -m nfe_bridge status          # counts per status
    python -m nfe_bridge post-ready      # post every READY invoice
    python -m nfe_bridge serve           # web panel on http://127.0.0.1:8080
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from .config import Settings
from .erp import InMemoryErp
from .repository import Repository
from .service import BridgeService

ROOT = Path(__file__).resolve().parents[1]


def build_service(settings: Settings) -> BridgeService:
    # Swap InMemoryErp for a real ErpGateway implementation here.
    erp = InMemoryErp.from_json(ROOT / settings.erp_seed)
    return BridgeService(Repository(settings.database), erp,
                         our_cnpjs=settings.our_cnpjs, cfop_natures=settings.cfop_natures)


def load_demo_setup(service: BridgeService) -> None:
    import json
    from decimal import Decimal

    from .models import Allocation

    setup = json.loads((ROOT / "examples" / "demo_setup.json").read_text(encoding="utf-8"))
    for supplier, code, product in setup["product_links"]:
        if service.repo.product_link(supplier, code) is None:
            service.repo.set_product_link(supplier, code, product)
    for supplier, split in setup["default_allocations"].items():
        if not service.repo.default_allocations(supplier):
            allocations = [Allocation(cc, Decimal(p)) for cc, p in split.items()]
            with service.repo.transaction() as c:
                c.executemany("INSERT INTO default_allocations VALUES (?, ?, ?)",
                              [(supplier, a.cost_center, str(a.percent)) for a in allocations])


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="nfe_bridge")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo")
    p = sub.add_parser("ingest")
    p.add_argument("folder", nargs="?")
    sub.add_parser("status")
    sub.add_parser("post-ready")
    p = sub.add_parser("serve")
    p.add_argument("--host", default=os.environ.get("BRIDGE_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("BRIDGE_PORT", "8080")))
    args = ap.parse_args(argv)

    settings = Settings.load(args.config)
    service = build_service(settings)

    if args.cmd == "demo":
        load_demo_setup(service)
    if args.cmd in ("demo", "ingest"):
        folder = ROOT / "examples" / "invoices" if args.cmd == "demo" else Path(args.folder or settings.inbox)
        for r in service.ingest_folder(folder, actor="cli"):
            label = r.error or (r.status.value if r.created else "already loaded")
            print(f"{r.access_key or '-':44}  {label}")
    elif args.cmd == "status":
        for status, n in service.repo.count_by_status().items():
            print(f"{status.value:10} {n}")
    elif args.cmd == "post-ready":
        for key, result in service.post_all_ready(actor="cli").items():
            print(f"{key}  {result}")
    elif args.cmd == "serve":
        from .web import create_app

        # In production run behind gunicorn (see Dockerfile); this is the dev server.
        create_app(service, secret_key=settings.secret_key).run(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
