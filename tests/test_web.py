import io
import re

import pytest

from nfe_bridge.models import Status
from nfe_bridge.web import create_app

from .conftest import sample


@pytest.fixture
def client(service):
    app = create_app(service, testing=True)
    return app.test_client()


def csrf(client) -> str:
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_index_and_health(client):
    assert client.get("/").status_code == 200
    assert client.get("/health").json == {"ok": True}


def test_security_headers(client):
    r = client.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_post_without_csrf_is_refused(client):
    assert client.post("/post-ready").status_code == 400


def test_unknown_invoice_404(client):
    assert client.get("/invoices/123").status_code == 404


def test_upload_link_allocate_post(client, service):
    token = csrf(client)
    r = client.post("/upload", data={"csrf": token, "files": [(io.BytesIO(sample(88412)), "nota.xml"),
                                                              (io.BytesIO(b"lixo"), "lixo.xml")]},
                    content_type="multipart/form-data", follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "1 nota(s) recebida(s)" in page and "lixo.xml" in page

    key = service.repo.list_invoices()[0].access_key
    for code, product in (("ALM-778", "ALI-0100"), ("ALM-112", "ALI-0101"), ("ALM-305", "ALI-0102")):
        client.post(f"/invoices/{key}/link", data={"csrf": token, "supplier_code": code, "erp_product": product})
    client.post(f"/invoices/{key}/allocations",
                data={"csrf": token, "cost_center": ["2.01", ""], "percent": ["100", ""]})
    assert service.repo.get_invoice(key).status is Status.READY

    r = client.post(f"/invoices/{key}/post", data={"csrf": token}, follow_redirects=True)
    assert "Lançada no ERP" in r.get_data(as_text=True)
    assert client.get("/api/invoices").json[0]["status"] == "posted"


def test_bad_allocation_shows_message(client, service):
    token = csrf(client)
    key = service.ingest(sample(1201)).access_key
    r = client.post(f"/invoices/{key}/allocations",
                    data={"csrf": token, "cost_center": ["1.01"], "percent": ["40"]}, follow_redirects=True)
    assert "soma 40%" in r.get_data(as_text=True)


def test_detail_escapes_xml_content(client, service):
    xml = sample(1201).replace(b"Papel sulfite A4 75g (resma)", b"&lt;script&gt;alert(1)&lt;/script&gt;")
    key = service.ingest(xml).access_key
    html = client.get(f"/invoices/{key}").get_data(as_text=True)
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html
