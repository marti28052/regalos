import io
import json
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import linkpreview as lp
from app.db import Base, engine
from app.main import _rate, app

PRODUCT_HTML = """<!DOCTYPE html><html><head>
<title>Manguera De Riego Reforzada 3/4 X 25 Mts | MercadoLibre</title>
<meta property="og:title" content="Manguera De Riego Reforzada 3/4 X 25 Mts">
<meta property="og:image" content="/img/manguera.png">
<meta property="og:site_name" content="Mercado Libre">
<meta name="description" content="Envios gratis &amp; rapidos.">
</head><body>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"Manguera LD",
"offers":{"@type":"Offer","price":30999.5,"priceCurrency":"ARS"}}</script>
</body></html>"""


def png_bytes(size=(800, 500)):
    buf = io.BytesIO()
    Image.new("RGB", size, (30, 160, 90)).save(buf, "PNG")
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path
        if p == "/producto":
            body, ctype = PRODUCT_HTML.encode(), "text/html; charset=utf-8"
        elif p == "/img/manguera.png":
            body, ctype = png_bytes(), "image/png"
        elif p == "/redir":
            self.send_response(302)
            self.send_header("Location", "/producto")
            self.end_headers()
            return
        elif p == "/redir-privada":
            self.send_response(302)
            self.send_header("Location", "http://10.0.0.1:8080/secreto")
            self.end_headers()
            return
        elif p == "/host":
            body, ctype = (self.headers.get("Host") or "").encode(), "text/html"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def http_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 8080), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield "http://127.0.0.1:8080"
    srv.shutdown()


@pytest.fixture()
def allow_loopback_only(monkeypatch):
    """Permite 127.0.0.1 (el server de prueba) y aplica la regla real al resto."""
    real = lp.check_ip

    def check(ip):
        if ip == "127.0.0.1":
            return
        real(ip)

    monkeypatch.setattr(lp, "check_ip", check)


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    _rate.clear()
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def token(c, username="ana"):
    r = c.post("/auth/register", json={"username": username, "display_name": username.title(),
                                        "email": f"{username}@example.com", "password": "secreto123"})
    return {"Authorization": "Bearer " + r.json()["access_token"]}


# ---------- parseo ----------

@pytest.mark.parametrize("raw,expected", [
    (30000, 30000.0), ("30000.50", 30000.5), ("30.000", 30000.0), ("30.000,50", 30000.5),
    ("$ 1.234.567", 1234567.0), ("1,234.56", 1234.56), ("12,5", 12.5), ("1,234", 1234.0),
    ("", None), ("gratis", None), (None, None),
])
def test_parse_price(raw, expected):
    assert lp.parse_price(raw) == expected


def test_parse_html_product():
    r = lp.parse_html(PRODUCT_HTML, "https://articulo.mercadolibre.com.ar/MLA-1")
    assert r["title"] == "Manguera De Riego Reforzada 3/4 X 25 Mts"
    assert r["image_url"] == "https://articulo.mercadolibre.com.ar/img/manguera.png"
    assert r["price"] == 30999.5 and r["currency"] == "ARS"
    assert r["site"] == "Mercado Libre"
    assert r["description"] == "Envios gratis & rapidos."


def test_parse_html_fallbacks():
    html = "<html><head><title>  Solo   titulo </title></head></html>"
    r = lp.parse_html(html, "https://www.tienda.com/x")
    assert r["title"] == "Solo titulo" and r["image_url"] is None and r["price"] is None
    assert r["site"] == "tienda.com"
    # basura no rompe
    assert lp.parse_html("<<<<>>>> <script type='application/ld+json'>{no json", "https://a.com")["title"] is None


# ---------- seguridad ----------

@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "192.168.88.6", "172.16.0.1", "169.254.169.254",
                                "100.64.0.1", "0.0.0.0", "::1", "fc00::1", "fe80::1", "::ffff:127.0.0.1",
                                "224.0.0.1"])
def test_private_ips_blocked(ip):
    with pytest.raises(lp.FetchError):
        lp.check_ip(ip)


def test_public_ip_allowed():
    lp.check_ip("8.8.8.8")
    lp.check_ip("2001:4860:4860::8888")


def test_endpoint_blocks_internal_targets(client, http_server):
    h = token(client)
    for url in ["http://127.0.0.1:8080/producto", "http://localhost:8080/producto",
                "http://[::1]:8080/x", "http://192.168.88.6/", "http://169.254.169.254/latest/meta-data/"]:
        r = client.post("/link-preview", headers=h, json={"url": url})
        assert r.status_code == 422, (url, r.text)
    assert client.post("/link-preview", headers=h, json={"url": "http://example.com:22/"}).status_code == 422
    assert client.post("/link-preview", headers=h, json={"url": "http://user:pw@example.com/"}).status_code == 422
    assert client.post("/link-preview", headers=h, json={"url": "file:///etc/passwd"}).status_code == 422
    assert client.post("/link-preview", json={"url": "https://example.com/"}).status_code == 401


def test_redirect_to_private_blocked(client, http_server, allow_loopback_only):
    h = token(client)
    r = client.post("/link-preview", headers=h, json={"url": http_server + "/redir-privada"})
    assert r.status_code == 422 and "no permitida" in r.json()["detail"]


# ---------- flujo completo contra server local ----------

def test_preview_and_image_from_url(client, http_server, allow_loopback_only):
    h = token(client)
    r = client.post("/link-preview", headers=h, json={"url": http_server + "/redir"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["title"].startswith("Manguera") and d["price"] == 30999.5
    assert d["image_url"] == http_server + "/img/manguera.png"
    assert d["url"] == http_server + "/redir"

    w = client.post("/wishes", headers=h, json={"title": d["title"], "price_estimate": d["price"]}).json()
    r = client.post(f"/wishes/{w['id']}/image-from-url", headers=h, json={"url": d["image_url"]})
    assert r.status_code == 200, r.text
    assert r.json()["image_url"].endswith(".webp")

    # una pagina html no es una imagen
    r = client.post(f"/wishes/{w['id']}/image-from-url", headers=h, json={"url": http_server + "/producto"})
    assert r.status_code == 400

    # Host original preservado aunque se conecte por IP
    _, _, body, _ = __import__("asyncio").run(lp.fetch(http_server + "/host", 1000, "*/*"))
    assert body == b"127.0.0.1:8080"


def test_rate_limit(client, http_server, allow_loopback_only):
    h = token(client)
    for _ in range(30):
        client.post("/link-preview", headers=h, json={"url": http_server + "/producto"})
    assert client.post("/link-preview", headers=h, json={"url": http_server + "/producto"}).status_code == 429


# ---------- TLS: se conecta a la IP fijada pero valida el certificado por nombre ----------

@pytest.fixture(scope="module")
def tls_server(tmp_path_factory):
    d = tmp_path_factory.mktemp("tls")
    key, crt = d / "k.pem", d / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "1",
                    "-subj", "/CN=tienda.test", "-addext", "subjectAltName=DNS:tienda.test",
                    "-keyout", str(key), "-out", str(crt)], check=True, capture_output=True)
    srv = HTTPServer(("127.0.0.1", 8443), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield crt
    srv.shutdown()


def test_tls_pinned_ip_with_sni(tls_server, monkeypatch):
    async def fake_resolve(host, port):
        return "127.0.0.1"

    monkeypatch.setattr(lp, "resolve", fake_resolve)
    monkeypatch.setattr(lp, "VERIFY", ssl.create_default_context(cafile=str(tls_server)))
    import asyncio

    r = asyncio.run(lp.preview("https://tienda.test:8443/producto"))
    assert r["price"] == 30999.5 and r["image_url"] == "https://tienda.test:8443/img/manguera.png"

    # mismo server pero otro nombre: el certificado no coincide -> falla
    with pytest.raises(lp.FetchError):
        asyncio.run(lp.preview("https://otra.test:8443/producto"))
