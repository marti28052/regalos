import pytest
from fastapi.testclient import TestClient

from app import mailer
from app.db import Base, engine
from app.main import app


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def reg(c, username, email=None, name=None):
    return c.post("/auth/register", json={
        "username": username, "display_name": name or username.title(),
        "email": email or f"{username}@example.com", "password": "secreto123",
    })


def h(r):
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def test_check_username(client):
    assert reg(client, "martin").status_code == 201
    ok = client.get("/auth/check-username", params={"username": "@Lucia"}).json()
    assert ok["available"] and "@lucia" in ok["detail"]
    taken = client.get("/auth/check-username", params={"username": "MARTIN"}).json()
    assert not taken["available"] and "tomado" in taken["detail"]
    for bad in ("admin", "Soporte", "concedido_oficial", "con.cedido", "admin2", "api"):
        r = client.get("/auth/check-username", params={"username": bad}).json()
        assert not r["available"] and "no est" in r["detail"], bad
    fmt = client.get("/auth/check-username", params={"username": "a b"}).json()
    assert not fmt["available"]


def test_register_messages(client):
    assert reg(client, "martin", "martin@example.com").status_code == 201
    mailer.OUTBOX.clear()

    r = reg(client, "Martin", "otro@example.com")
    assert r.status_code == 409 and "tomado" in r.json()["detail"]

    r = reg(client, "administrador")
    assert r.status_code == 409 and "no est" in r.json()["detail"]

    # mail repetido: mensaje que no dice de quien es, y aviso al duenio (uno por hora)
    r = reg(client, "martin2", "MARTIN@example.com")
    assert r.status_code == 409 and "ese mail" in r.json()["detail"] and "martin" not in r.json()["detail"]
    r = reg(client, "martin3", "martin@example.com")
    assert r.status_code == 409
    notices = [m for m in mailer.OUTBOX if m["To"] == "martin@example.com"]
    assert len(notices) == 1 and "Intentaron crear" in notices[0]["Subject"]

    # usuario con @ y mayusculas se normaliza
    r = reg(client, "@Lucia.B", "lucia@example.com")
    assert r.status_code == 201
    me = client.get("/me", headers=h(r)).json()
    assert me["username"] == "lucia.b"


def test_search_signals_and_order(client):
    yo = h(reg(client, "pepe"))
    ana = h(reg(client, "ana"))
    beto = h(reg(client, "beto"))
    reg(client, "martin", name="Martin Benitez")
    reg(client, "martinb", name="Martin Benitez")
    # ana y beto (a quienes sigo) siguen a @martin; @martin me sigue
    for who in ("ana", "beto"):
        assert client.post(f"/users/{who}/follow", headers=yo).json() == {"status": "accepted"}
    for hh in (ana, beto):
        assert client.post("/users/martin/follow", headers=hh).json() == {"status": "accepted"}
    m = client.post("/auth/login", json={"username": "martin", "password": "secreto123"}).json()
    client.post("/users/pepe/follow", headers={"Authorization": "Bearer " + m["access_token"]})

    res = client.get("/users/search", params={"q": "martin benitez"}, headers=yo).json()
    assert [u["username"] for u in res] == ["martin", "martinb"]
    assert res[0]["mutual"] == 2 and res[0]["follows_me"] is True
    assert res[1]["mutual"] == 0 and res[1]["follows_me"] is False

    exact = client.get("/users/search", params={"q": "@martinb"}, headers=yo).json()
    assert exact[0]["username"] == "martinb"
