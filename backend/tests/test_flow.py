import os
from datetime import timedelta

os.environ["DATABASE_URL"] = "sqlite:///./test_regalos.db"
os.environ["JWT_SECRET"] = "test-secret"

import pytest
from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.main import app, now_utc
from app.models import Reservation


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


def test_full_flow(client):
    ana = register(client, "ana")
    beto = register(client, "beto")
    caro = register(client, "caro")

    # duplicado
    r = client.post("/auth/register", json={
        "username": "ana", "display_name": "x", "email": "otra@example.com", "password": "secreto123"})
    assert r.status_code == 409

    # login
    assert client.post("/auth/login", json={"username": "ana", "password": "mal"}).status_code == 401
    assert client.post("/auth/login", json={"username": "ANA", "password": "secreto123"}).status_code == 200

    # ana carga deseos
    w1 = client.post("/wishes", headers=ana, json={"title": "Libro", "priority": 1, "price_estimate": 15000}).json()
    w2 = client.post("/wishes", headers=ana, json={"title": "Taza", "url": "https://example.com/taza"}).json()
    assert len(client.get("/wishes/mine", headers=ana).json()) == 2
    assert client.post("/wishes", headers=ana, json={"title": "x", "url": "javascript:alert(1)"}).status_code == 422

    r = client.patch(f"/wishes/{w2['id']}", headers=ana, json={"title": "Taza grande"})
    assert r.json()["title"] == "Taza grande"
    assert client.patch(f"/wishes/{w2['id']}", headers=beto, json={"title": "hack"}).status_code == 404

    # beto busca y sigue a ana
    res = client.get("/users/search?q=an", headers=beto).json()
    assert [u["username"] for u in res] == ["ana"] and res[0]["following"] is False
    assert client.post("/users/ana/follow", headers=beto).status_code == 204
    assert client.post("/users/ana/follow", headers=beto).status_code == 204  # idempotente
    assert [u["username"] for u in client.get("/following", headers=beto).json()] == ["ana"]
    assert client.post("/users/beto/follow", headers=beto).status_code == 400

    # beto reserva w1
    assert client.post(f"/wishes/{w1['id']}/reserve", headers=ana).status_code == 400  # propio
    r = client.post(f"/wishes/{w1['id']}/reserve", headers=beto, json={"days": 3})
    assert r.status_code == 201, r.text

    # caro no puede reservar lo mismo y lo ve reservado
    assert client.post(f"/wishes/{w1['id']}/reserve", headers=caro).status_code == 409
    view = {w["id"]: w for w in client.get("/users/ana/wishes", headers=caro).json()}
    assert view[w1["id"]]["availability"] == "reserved"
    assert view[w2["id"]]["availability"] == "available"

    # beto lo ve como suyo
    view = {w["id"]: w for w in client.get("/users/ana/wishes", headers=beto).json()}
    assert view[w1["id"]]["availability"] == "reserved_by_me"
    assert view[w1["id"]]["reserved_until"] is not None

    # ana no ve reservas en su lista
    mine = client.get("/wishes/mine", headers=ana).json()
    assert "availability" not in mine[0]

    # caro no puede liberar la reserva de beto
    assert client.delete(f"/wishes/{w1['id']}/reserve", headers=caro).status_code == 404

    # vencimiento: forzar expiracion
    with SessionLocal() as db:
        res = db.query(Reservation).filter_by(wish_id=w1["id"], status="active").one()
        res.expires_at = now_utc() - timedelta(minutes=1)
        db.commit()
    view = {w["id"]: w for w in client.get("/users/ana/wishes", headers=caro).json()}
    assert view[w1["id"]]["availability"] == "available"
    assert client.get("/reservations/mine", headers=beto).json() == []

    # caro reserva y marca comprado -> no vence
    assert client.post(f"/wishes/{w1['id']}/reserve", headers=caro).status_code == 201
    assert client.post(f"/wishes/{w1['id']}/gifted", headers=caro).status_code == 204
    with SessionLocal() as db:
        res = db.query(Reservation).filter_by(wish_id=w1["id"], status="gifted").one()
        res.expires_at = now_utc() - timedelta(days=1)
        db.commit()
    view = {w["id"]: w for w in client.get("/users/ana/wishes", headers=caro).json()}
    assert view[w1["id"]]["availability"] == "gifted_by_me"
    assert client.post(f"/wishes/{w1['id']}/reserve", headers=beto).status_code == 409
    rs = client.get("/reservations/mine", headers=caro).json()
    assert len(rs) == 1 and rs[0]["status"] == "gifted" and rs[0]["owner"]["username"] == "ana"

    # beto reserva w2 y libera
    assert client.post(f"/wishes/{w2['id']}/reserve", headers=beto).status_code == 201
    assert client.delete(f"/wishes/{w2['id']}/reserve", headers=beto).status_code == 204
    assert client.post(f"/wishes/{w2['id']}/reserve", headers=caro).status_code == 201

    # ana lo recibe -> sale de las listas
    assert client.post(f"/wishes/{w1['id']}/received", headers=ana).status_code == 204
    assert [w["id"] for w in client.get("/wishes/mine", headers=ana).json()] == [w2["id"]]
    assert [w["id"] for w in client.get("/users/ana/wishes", headers=beto).json()] == [w2["id"]]
    assert [r["wish"]["id"] for r in client.get("/reservations/mine", headers=caro).json()] == [w2["id"]]

    # borrar
    assert client.delete(f"/wishes/{w2['id']}", headers=ana).status_code == 204
    assert client.get("/wishes/mine", headers=ana).json() == []

    # sin token
    assert client.get("/wishes/mine").status_code == 401
    assert client.get("/wishes/mine", headers={"Authorization": "Bearer basura"}).status_code == 401
