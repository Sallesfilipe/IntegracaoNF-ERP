"""Operator panel (Flask): review invoices, fix what blocks them, post to the ERP."""

from __future__ import annotations

import hmac
import secrets
from functools import wraps

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for

from .documents import format_cnpj
from .models import Status
from .service import BridgeService, PostingError, parse_allocations

STATUS_LABELS = {
    Status.RECEIVED: "Recebida", Status.PENDING: "Pendente", Status.READY: "Pronta",
    Status.POSTED: "Lançada", Status.ERROR: "Erro",
}


def create_app(service: BridgeService, *, secret_key: str = "", testing: bool = False) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secret_key or secrets.token_hex(32),
        TESTING=testing,
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    app.jinja_env.filters["cnpj"] = format_cnpj
    app.jinja_env.filters["brl"] = lambda v: f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    app.jinja_env.globals["STATUS_LABELS"] = STATUS_LABELS

    def actor() -> str:
        # Demo identity. In production this comes from the company's SSO / reverse proxy.
        return request.headers.get("X-Remote-User", "demo")

    # ------------------------------------------------------------ security

    @app.before_request
    def csrf_protect():
        session.setdefault("csrf", secrets.token_urlsafe(32))
        if request.method == "POST":
            sent = request.form.get("csrf") or request.headers.get("X-CSRF-Token", "")
            if not hmac.compare_digest(sent, session["csrf"]):
                abort(400, "invalid CSRF token")

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy", "default-src 'self'; style-src 'self'")
        return resp

    def known_invoice(f):
        @wraps(f)
        def wrapper(access_key, *a, **k):
            if service.repo.get_invoice(access_key) is None:
                abort(404)
            return f(access_key, *a, **k)
        return wrapper

    # --------------------------------------------------------------- pages

    @app.get("/")
    def index():
        raw = request.args.get("status", "")
        status = Status(raw) if raw in {s.value for s in Status} else None
        counts = service.repo.count_by_status()
        return render_template("index.html", rows=service.repo.list_invoices(status),
                               counts=counts, ready_count=counts[Status.READY], current=status)

    @app.get("/invoices/<access_key>")
    @known_invoice
    def detail(access_key):
        row = service.repo.get_invoice(access_key)
        invoice = service.invoice(access_key)
        ev = service.evaluate(access_key)
        links = {it.number: service.repo.product_link(invoice.issuer.cnpj, it.supplier_code)
                 for it in invoice.items}
        allocations = service.repo.allocations(access_key)
        return render_template("detail.html", row=row, invoice=invoice, ev=ev, links=links,
                               allocations=allocations, products=getattr(service.erp, "products", {}),
                               cost_centers=getattr(service.erp, "cost_centers", {}),
                               audit=service.repo.audit_trail(access_key))

    @app.post("/upload")
    def upload():
        files = request.files.getlist("files")
        ok = 0
        for f in files:
            result = service.ingest(f.read(), actor=actor(), source=f.filename or "")
            if result.error:
                flash(f"{f.filename}: {result.error}", "error")
            elif not result.created:
                flash(f"{f.filename}: já estava no painel", "info")
            else:
                ok += 1
        if ok:
            flash(f"{ok} nota(s) recebida(s)", "success")
        return redirect(url_for("index"))

    @app.post("/invoices/<access_key>/link")
    @known_invoice
    def link(access_key):
        try:
            service.link_product(access_key, request.form["supplier_code"], request.form["erp_product"],
                                 actor=actor())
            flash("Produto vinculado. O vínculo vale para as próximas notas desse fornecedor.", "success")
        except ValueError as exc:
            flash(str(exc), "error")
        return redirect(url_for("detail", access_key=access_key))

    @app.post("/invoices/<access_key>/allocations")
    @known_invoice
    def allocations(access_key):
        pairs = list(zip(request.form.getlist("cost_center"), request.form.getlist("percent"), strict=False))
        try:
            issues = service.set_allocations(access_key, parse_allocations(pairs), actor=actor())
        except ValueError as exc:
            issues = [exc]
        for issue in issues:
            flash(getattr(issue, "message", str(issue)), "error")
        if not issues:
            flash("Rateio salvo.", "success")
        return redirect(url_for("detail", access_key=access_key))

    @app.post("/invoices/<access_key>/post")
    @known_invoice
    def post(access_key):
        try:
            erp_id = service.post(access_key, actor=actor())
            flash(f"Lançada no ERP: {erp_id}", "success")
        except PostingError as exc:
            flash(f"Não lançada: {exc}", "error")
        return redirect(url_for("detail", access_key=access_key))

    @app.post("/post-ready")
    def post_ready():
        outcome = service.post_all_ready(actor=actor())
        failed = sum(1 for v in outcome.values() if v.startswith("error"))
        flash(f"{len(outcome) - failed} lançada(s), {failed} com erro", "success" if not failed else "error")
        return redirect(url_for("index"))

    # ----------------------------------------------------------------- API

    @app.get("/api/invoices")
    def api_list():
        return jsonify([
            {"access_key": r.access_key, "status": r.status.value, "supplier": r.issuer_name,
             "number": r.number, "total": str(r.total), "erp_id": r.erp_id}
            for r in service.repo.list_invoices()
        ])

    @app.get("/health")
    def health():
        return {"ok": True}

    return app
