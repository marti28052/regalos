import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import inspect, text

from app import images
from app.db import Base, engine
from app.main import app, ensure_columns


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def register(c, username):
    r = c.post("/auth/register", json={
        "username": username, "display_name": username.title(),
        "email": f"{username}@example.com", "password": "secreto123",
    })
    assert r.status_code == 201, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def make_image(fmt="JPEG", size=(3000, 2000), mode="RGB", exif=False):
    img = Image.new(mode, size, (200, 50, 50, 128) if mode == "RGBA" else (200, 50, 50))
    buf = io.BytesIO()
    kwargs = {}
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "MarcaCamara"          # Make
        ex[0x8825] = {2: (34.0, 36.0, 0.0)}  # GPSInfo
        kwargs["exif"] = ex.tobytes()
    img.save(buf, fmt, **kwargs)
    return buf.getvalue()


def test_upload_flow(client):
    ana = register(client, "ana")
    beto = register(client, "beto")
    w = client.post("/wishes", headers=ana, json={"title": "Campera"}).json()
    assert w["image_url"] is None
    assert "image_filename" not in w

    # subir JPEG grande con EXIF/GPS
    r = client.post(f"/wishes/{w['id']}/image", headers=ana,
                    files={"file": ("foto.jpg", make_image(exif=True), "image/jpeg")})
    assert r.status_code == 200, r.text
    url = r.json()["image_url"]
    assert url.startswith("/api/uploads/") and url.endswith(".webp")
    name = url.rsplit("/", 1)[1]

    # se sirve sin token, achicada, en WEBP y sin EXIF
    g = client.get(f"/uploads/{name}")
    assert g.status_code == 200 and g.headers["content-type"] == "image/webp"
    served = Image.open(io.BytesIO(g.content))
    assert served.format == "WEBP" and max(served.size) == 1200 and served.size == (1200, 800)
    assert not served.getexif()

    # aparece en la vista de otros y en reservas
    others = client.get("/users/ana/wishes", headers=beto).json()
    assert others[0]["image_url"] == url
    client.post(f"/wishes/{w['id']}/reserve", headers=beto)
    assert client.get("/reservations/mine", headers=beto).json()[0]["wish"]["image_url"] == url

    # beto no puede cambiar la foto de ana
    r = client.post(f"/wishes/{w['id']}/image", headers=beto,
                    files={"file": ("x.png", make_image("PNG", (10, 10)), "image/png")})
    assert r.status_code == 404

    # reemplazar con PNG transparente: borra el archivo anterior
    r = client.post(f"/wishes/{w['id']}/image", headers=ana,
                    files={"file": ("t.png", make_image("PNG", (300, 300), "RGBA"), "image/png")})
    new_name = r.json()["image_url"].rsplit("/", 1)[1]
    assert new_name != name
    assert client.get(f"/uploads/{name}").status_code == 404
    assert (images.UPLOAD_DIR / new_name).is_file()

    # quitar foto
    assert client.delete(f"/wishes/{w['id']}/image", headers=ana).status_code == 204
    assert client.get("/wishes/mine", headers=ana).json()[0]["image_url"] is None
    assert not (images.UPLOAD_DIR / new_name).exists()

    # borrar deseo borra la foto
    r = client.post(f"/wishes/{w['id']}/image", headers=ana,
                    files={"file": ("f.gif", make_image("GIF", (50, 50)), "image/gif")})
    last = r.json()["image_url"].rsplit("/", 1)[1]
    assert client.delete(f"/wishes/{w['id']}", headers=ana).status_code == 204
    assert not (images.UPLOAD_DIR / last).exists()


def test_rejects_bad_files(client):
    ana = register(client, "ana")
    w = client.post("/wishes", headers=ana, json={"title": "Algo"}).json()
    url = f"/wishes/{w['id']}/image"

    r = client.post(url, headers=ana, files={"file": ("x.jpg", b"no soy una imagen", "image/jpeg")})
    assert r.status_code == 400

    r = client.post(url, headers=ana, files={"file": ("x.jpg", b"", "image/jpeg")})
    assert r.status_code == 400

    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, "BMP")
    r = client.post(url, headers=ana, files={"file": ("x.bmp", buf.getvalue(), "image/bmp")})
    assert r.status_code == 400

    big = b"\xff\xd8" + b"0" * (images.MAX_UPLOAD_BYTES + 10)
    r = client.post(url, headers=ana, files={"file": ("big.jpg", big, "image/jpeg")})
    assert r.status_code == 413

    assert client.post(url, headers={}, files={"file": ("x.png", make_image("PNG", (5, 5)), "image/png")}).status_code == 401

    # nombres de archivo raros no llegan al disco
    for bad in ["..%2F..%2Fetc%2Fpasswd", "x.webp", "abc.png"]:
        assert client.get(f"/uploads/{bad}").status_code == 404


def test_migration_adds_column():
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE wishes (id INTEGER PRIMARY KEY, title VARCHAR(200))"))
    ensure_columns()
    ensure_columns()  # idempotente
    cols = {c["name"] for c in inspect(engine).get_columns("wishes")}
    assert "image_filename" in cols
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE wishes"))
