import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app import images, mailer
from app.db import Base, engine
from app.main import app, backfill_wish_images
from tests.test_mail import register as register_verified


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def png(color=(200, 50, 50)):
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), color).save(buf, "PNG")
    return buf.getvalue()


def new_wish(c, h, title):
    r = c.post("/wishes", json={"title": title}, headers=h)
    assert r.status_code == 201
    return r.json()["id"]


def titles(rows):
    return [w["title"] for w in rows]


def test_manual_order(client):
    yo = register_verified(client, "dueno")
    ana = register_verified(client, "ana")
    a, b, c = (new_wish(client, yo, t) for t in ("A", "B", "C"))
    # lo nuevo va arriba
    assert titles(client.get("/wishes/mine", headers=yo).json()) == ["C", "B", "A"]

    assert client.put("/wishes/order", json={"ids": [a, c, b]}, headers=yo).status_code == 204
    assert titles(client.get("/wishes/mine", headers=yo).json()) == ["A", "C", "B"]
    # los demas ven el mismo orden, con cuenta y en la lista publica
    assert titles(client.get("/users/dueno/wishes", headers=ana).json()) == ["A", "C", "B"]
    assert titles(client.get("/public/users/dueno").json()["wishes"]) == ["A", "C", "B"]

    # un id ajeno o repetido se rechaza
    otro = new_wish(client, ana, "de ana")
    assert client.put("/wishes/order", json={"ids": [a, otro]}, headers=yo).status_code == 400
    assert client.put("/wishes/order", json={"ids": [a, a]}, headers=yo).status_code == 400
    # si faltan (cargados en otra pestania) quedan al final
    d = new_wish(client, yo, "D")
    assert client.put("/wishes/order", json={"ids": [b, a, c]}, headers=yo).status_code == 204
    assert titles(client.get("/wishes/mine", headers=yo).json()) == ["B", "A", "C", "D"]


def test_archive_releases_and_notifies(client):
    yo = register_verified(client, "dueno")
    ana = register_verified(client, "ana")
    beto = register_verified(client, "beto")
    w1 = new_wish(client, yo, "Auriculares")
    w2 = new_wish(client, yo, "Libro")
    assert client.post(f"/wishes/{w1}/reserve", json={"days": 3}, headers=ana).status_code == 201
    assert client.post(f"/wishes/{w2}/reserve", json={"days": 3}, headers=beto).status_code == 201
    assert client.post(f"/wishes/{w2}/gifted", headers=beto).status_code == 204
    mailer.OUTBOX.clear()

    assert client.post(f"/wishes/{w1}/archive", headers=yo).status_code == 204
    assert client.post(f"/wishes/{w2}/archive", headers=yo).status_code == 204

    # el duenio los ve en Archivados y no en su lista
    assert client.get("/wishes/mine", headers=yo).json() == []
    assert sorted(titles(client.get("/wishes/archived", headers=yo).json())) == ["Auriculares", "Libro"]
    # los demas no los ven
    assert client.get("/users/dueno/wishes", headers=ana).json() == []
    assert client.get("/public/users/dueno").json()["wishes"] == []
    assert client.post(f"/wishes/{w1}/reserve", json={"days": 3}, headers=beto).status_code == 404

    # ana (sin comprar): reserva liberada y aviso; beto (ya comprado): sigue con aviso
    assert client.get("/reservations/mine", headers=ana).json() == []
    mine_b = client.get("/reservations/mine", headers=beto).json()
    assert len(mine_b) == 1 and mine_b[0]["wish_removed"] is True and mine_b[0]["status"] == "gifted"
    to = {m["To"]: m["Subject"] for m in mailer.OUTBOX}
    assert "ya no quiere" in to["ana@example.com"]
    assert "ya compraste" in to["beto@example.com"]
    assert "dueno@example.com" not in to          # al duenio no se le dice nada
    body = mailer.OUTBOX[0].get_body(preferencelist=("plain",)).get_content()
    assert "no sabe" in body

    # devolver a la lista: arriba y disponible
    new_wish(client, yo, "Otro")
    r = client.post(f"/wishes/{w1}/restore", headers=yo)
    assert r.status_code == 200
    assert titles(client.get("/wishes/mine", headers=yo).json())[0] == "Auriculares"
    avail = {w["title"]: w["availability"] for w in client.get("/users/dueno/wishes", headers=beto).json()}
    assert avail["Auriculares"] == "available"
    assert client.post(f"/wishes/{w1}/archive", headers=ana).status_code == 404
    # tambien se puede eliminar un archivado (sin avisar de nuevo)
    mailer.OUTBOX.clear()
    assert client.delete(f"/wishes/{w2}", headers=yo).status_code == 204
    assert mailer.OUTBOX == [] and client.get("/wishes/archived", headers=yo).json() == []


def test_delete_with_reservation_notifies(client):
    yo = register_verified(client, "dueno")
    ana = register_verified(client, "ana")
    w = new_wish(client, yo, "Mate")
    client.post(f"/wishes/{w}/reserve", json={"days": 3}, headers=ana)
    mailer.OUTBOX.clear()
    assert client.delete(f"/wishes/{w}", headers=yo).status_code == 204
    assert [m["To"] for m in mailer.OUTBOX] == ["ana@example.com"]
    assert client.get("/reservations/mine", headers=ana).json() == []


def test_multiple_images(client):
    yo = register_verified(client, "dueno")
    ana = register_verified(client, "ana")
    w = new_wish(client, yo, "Bici")
    ids = []
    for i in range(3):
        r = client.post(f"/wishes/{w}/images", files={"file": (f"f{i}.png", png((i * 60, 0, 0)), "image/png")}, headers=yo)
        assert r.status_code == 201, r.text
        ids.append(r.json()["images"][-1]["id"])
    data = r.json()
    assert [i["id"] for i in data["images"]] == ids
    assert data["image_url"] == data["images"][0]["url"]          # portada = primera

    # los demas ven todas las fotos
    other = client.get("/users/dueno/wishes", headers=ana).json()[0]
    assert len(other["images"]) == 3
    assert len(client.get("/public/users/dueno").json()["wishes"][0]["images"]) == 3

    # cambiar la portada
    r = client.post(f"/wishes/{w}/images/{ids[2]}/cover", headers=yo).json()
    assert [i["id"] for i in r["images"]] == [ids[2], ids[0], ids[1]] and r["image_url"] == r["images"][0]["url"]
    # borrar la portada: la siguiente pasa a serlo y el archivo se borra
    cover_file = r["images"][0]["url"].rsplit("/", 1)[1]
    r = client.delete(f"/wishes/{w}/images/{ids[2]}", headers=yo).json()
    assert [i["id"] for i in r["images"]] == [ids[0], ids[1]] and r["image_url"] == r["images"][0]["url"]
    assert not images.path_for(cover_file).exists()
    # otro no puede tocar las fotos
    assert client.delete(f"/wishes/{w}/images/{ids[0]}", headers=ana).status_code == 404

    # maximo 6
    for i in range(4):
        client.post(f"/wishes/{w}/images", files={"file": ("x.png", png(), "image/png")}, headers=yo)
    r = client.post(f"/wishes/{w}/images", files={"file": ("x.png", png(), "image/png")}, headers=yo)
    assert r.status_code == 400 and "6" in r.json()["detail"]

    # compatibilidad: /image reemplaza la portada
    r = client.post(f"/wishes/{w}/image", files={"file": ("n.png", png((0, 0, 200)), "image/png")}, headers=yo).json()
    assert len(r["images"]) == 6 and r["images"][0]["id"] not in ids

    # borrar el deseo borra todos los archivos
    files = [i["url"].rsplit("/", 1)[1] for i in r["images"]]
    assert client.delete(f"/wishes/{w}", headers=yo).status_code == 204
    assert not any(images.path_for(f).exists() for f in files)


def test_backfill_single_photo(client):
    yo = register_verified(client, "dueno")
    w = new_wish(client, yo, "Vieja")
    name = images.save_image(images.process_image(png()))
    with engine.begin() as conn:
        conn.execute(text("UPDATE wishes SET image_filename = :n WHERE id = :i"), {"n": name, "i": w})
    backfill_wish_images()
    backfill_wish_images()  # idempotente
    r = client.get("/wishes/mine", headers=yo).json()[0]
    assert len(r["images"]) == 1 and r["image_url"] == r["images"][0]["url"]
