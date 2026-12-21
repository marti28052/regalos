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
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def png(size):
    buf = io.BytesIO()
    Image.new("RGB", size, (10, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


def test_avatar_flow(client):
    ana = register(client, "ana")
    beto = register(client, "beto")

    me = client.get("/me", headers=ana).json()
    assert me["avatar_url"] is None and "avatar_filename" not in me

    # rectangular -> recortada cuadrada 256x256
    r = client.post("/me/avatar", headers=ana, files={"file": ("a.png", png((800, 400)), "image/png")})
    assert r.status_code == 200, r.text
    url = r.json()["avatar_url"]
    name = url.rsplit("/", 1)[1]
    img = Image.open(io.BytesIO(client.get(f"/uploads/{name}").content))
    assert img.size == (256, 256) and img.format == "WEBP"

    # visible para otros en busqueda, seguidos, perfil y reservas
    assert client.get("/users/search?q=ana", headers=beto).json()[0]["avatar_url"] == url
    client.post("/users/ana/follow", headers=beto)
    assert client.get("/following", headers=beto).json()[0]["avatar_url"] == url
    assert client.get("/users/ana", headers=beto).json()["avatar_url"] == url
    w = client.post("/wishes", headers=ana, json={"title": "Libro"}).json()
    client.post(f"/wishes/{w['id']}/reserve", headers=beto)
    assert client.get("/reservations/mine", headers=beto).json()[0]["owner"]["avatar_url"] == url

    # reemplazo borra el anterior
    r = client.post("/me/avatar", headers=ana, files={"file": ("b.png", png((100, 300)), "image/png")})
    name2 = r.json()["avatar_url"].rsplit("/", 1)[1]
    assert not (images.UPLOAD_DIR / name).exists() and (images.UPLOAD_DIR / name2).is_file()

    # quitar
    assert client.delete("/me/avatar", headers=ana).status_code == 204
    assert client.get("/me", headers=ana).json()["avatar_url"] is None
    assert not (images.UPLOAD_DIR / name2).exists()

    # rechazos
    assert client.post("/me/avatar", headers=ana, files={"file": ("x.txt", b"hola", "text/plain")}).status_code == 400
    assert client.post("/me/avatar", files={"file": ("a.png", png((10, 10)), "image/png")}).status_code == 401


def test_migration_adds_avatar_column():
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(30))"))
    ensure_columns()
    ensure_columns()
    assert "avatar_filename" in {c["name"] for c in inspect(engine).get_columns("users")}
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE users"))
