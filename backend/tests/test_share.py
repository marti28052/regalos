import io
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import inspect, text

from app.db import Base, engine
from app.main import app, ensure_columns


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def register(c, username, display=None):
    r = c.post("/auth/register", json={"username": username, "display_name": display or username.title(),
                                        "email": f"{username}@example.com", "password": "secreto123"})
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def png(size=(300, 300), color=(200, 80, 40)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_public_list_and_privacy(client):
    ana = register(client, "ana", "Ana Perez")
    beto = register(client, "beto")
    w1 = client.post("/wishes", headers=ana, json={"title": "Libro"}).json()
    client.post("/wishes", headers=ana, json={"title": "Taza", "price_estimate": 5000}).json()
    client.post(f"/wishes/{w1['id']}/reserve", headers=beto)

    me = client.get("/me", headers=ana).json()
    assert me["list_public"] is True and me["email"] == "ana@example.com"

    # sin token
    r = client.get("/public/users/ANA")
    assert r.status_code == 200
    d = r.json()
    assert d["user"]["display_name"] == "Ana Perez" and "email" not in d["user"]
    assert {w["title"]: w["reserved"] for w in d["wishes"]} == {"Libro": True, "Taza": False}

    # privada
    r = client.patch("/me", headers=ana, json={"list_public": False})
    assert r.status_code == 200 and r.json()["list_public"] is False
    assert client.get("/public/users/ana").status_code == 404
    assert client.get("/share/ana").status_code == 404
    assert client.get("/share/ana/og.jpg").status_code == 404
    # los usuarios logueados la siguen viendo
    assert client.get("/users/ana/wishes", headers=beto).status_code == 200

    # cambiar nombre
    r = client.patch("/me", headers=ana, json={"display_name": "  Ana P.  "})
    assert r.json()["display_name"] == "Ana P."
    assert client.patch("/me", headers=ana, json={"display_name": ""}).status_code == 422

    assert client.get("/public/users/noexiste").status_code == 404
    assert client.get("/public/users/..%2Fetc").status_code == 404


def test_share_page_og_tags(client):
    h = register(client, "martin", 'Martin <script>alert(1)</script> "B"')
    client.post("/wishes", headers=h, json={"title": "Manguera"})
    r = client.get("/share/martin", headers={"Host": "192.168.88.6:8443", "X-Forwarded-Proto": "https"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    page = r.text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert 'property="og:url" content="https://192.168.88.6:8443/l/martin"' in page
    m = re.search(r'property="og:image" content="([^"]+)"', page)
    assert m and m.group(1).startswith("https://192.168.88.6:8443/api/share/martin/og.jpg?v=")
    assert "1 deseo." in page
    assert 'location.replace("/#/l/martin")' in page

    # host malicioso no se refleja
    r = client.get("/share/martin", headers={"Host": 'evil.com"><script>'})
    assert "<script>x" not in r.text and "evil.com\"" not in r.text


def test_og_image(client):
    h = register(client, "martin", "Mart\u00edn Ben\u00edtez Con Un Nombre Muy Largo Para Probar")
    r = client.get("/share/martin/og.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    img = Image.open(io.BytesIO(r.content))
    assert img.size == (1200, 630) and img.format == "JPEG"

    client.post("/me/avatar", headers=h, files={"file": ("a.png", png(), "image/png")})
    for i in range(5):
        w = client.post("/wishes", headers=h, json={"title": f"Cosa {i}"}).json()
        client.post(f"/wishes/{w['id']}/image", headers=h,
                    files={"file": ("p.png", png(color=(40 * i, 120, 200)), "image/png")})
    r = client.get("/share/martin/og.jpg")
    assert Image.open(io.BytesIO(r.content)).size == (1200, 630)
    assert len(r.content) < 300_000  # WhatsApp prefiere imagenes livianas


def test_migration_adds_list_public():
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(30))"))
        conn.execute(text("INSERT INTO users (id, username) VALUES (1, 'viejo')"))
    ensure_columns()
    assert "list_public" in {c["name"] for c in inspect(engine).get_columns("users")}
    with engine.begin() as conn:
        assert conn.execute(text("SELECT list_public FROM users WHERE id = 1")).scalar() in (1, True)
        conn.execute(text("DROP TABLE users"))


def test_register_private_list(client):
    r = client.post("/auth/register", json={"username": "priv", "display_name": "Priv", "email": "p@example.com",
                                            "password": "secreto123", "list_public": False})
    h = {"Authorization": "Bearer " + r.json()["access_token"]}
    assert client.get("/me", headers=h).json()["list_public"] is False
    assert client.get("/public/users/priv").status_code == 404
    # sin el campo: publica (compatibilidad)
    h2 = register(client, "pub")
    assert client.get("/me", headers=h2).json()["list_public"] is True
