import pytest
from fastapi.testclient import TestClient

from app import ratelimit
from app.db import Base, engine
from app.main import app


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ratelimit.time, "monotonic", c)
    return c


@pytest.fixture()
def client(monkeypatch):
    # IP simulada por header, solo en tests
    monkeypatch.setattr(ratelimit, "client_ip", lambda req: req.headers.get("x-test-ip", "1.1.1.1"))
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        c.post("/auth/register", json={"username": "ana", "display_name": "Ana",
                                        "email": "ana@example.com", "password": "secreto123"})
        yield c
    Base.metadata.drop_all(bind=engine)


def login(c, password, ip="1.1.1.1", username="ana"):
    return c.post("/auth/login", headers={"x-test-ip": ip}, json={"username": username, "password": password})


def test_pair_lockout_and_expiry(client, clock):
    for _ in range(5):
        assert login(client, "mal").status_code == 401
    # bloqueado, aunque ahora la clave sea correcta
    r = login(client, "secreto123")
    assert r.status_code == 429
    assert "minutos" in r.json()["detail"]
    assert int(r.headers["Retry-After"]) == ratelimit.LOGIN_LOCK

    # otra IP con el mismo usuario sigue pudiendo entrar (no se puede bloquear a alguien desde afuera)
    assert login(client, "secreto123", ip="2.2.2.2").status_code == 200

    # pasado el bloqueo vuelve a funcionar
    clock.t += ratelimit.LOGIN_LOCK + 1
    assert login(client, "secreto123").status_code == 200


def test_success_resets_counter(client, clock):
    for _ in range(4):
        assert login(client, "mal").status_code == 401
    assert login(client, "secreto123").status_code == 200
    for _ in range(4):
        assert login(client, "mal").status_code == 401
    assert login(client, "secreto123").status_code == 200


def test_old_failures_expire(client, clock):
    for _ in range(4):
        login(client, "mal")
    clock.t += ratelimit.LOGIN_WINDOW + 1
    for _ in range(4):
        assert login(client, "mal").status_code == 401
    assert login(client, "secreto123").status_code == 200


def test_unknown_user_same_message_and_counts(client, clock):
    r1 = login(client, "x", username="noexiste")
    r2 = login(client, "x", username="ana")
    assert r1.status_code == r2.status_code == 401
    assert r1.json() == r2.json()
    for _ in range(4):
        login(client, "x", username="noexiste")
    assert login(client, "x", username="noexiste").status_code == 429


def test_ip_limit_across_usernames(client, clock, monkeypatch):
    monkeypatch.setattr(ratelimit, "LOGIN_MAX_FAILS_IP", 8)
    for i in range(8):
        assert login(client, "x", username=f"user{i}").status_code == 401
    # esa IP queda frenada para cualquier usuario
    assert login(client, "secreto123").status_code == 429
    assert login(client, "secreto123", ip="3.3.3.3").status_code == 200


def test_user_limit_distributed(client, clock, monkeypatch):
    monkeypatch.setattr(ratelimit, "LOGIN_MAX_FAILS_USER", 6)
    for i in range(6):
        assert login(client, "x", ip=f"10.0.0.{i}").status_code == 401
    # ataque desde muchas IPs: el usuario queda protegido un rato
    assert login(client, "secreto123", ip="9.9.9.9").status_code == 429
    clock.t += ratelimit.USER_WINDOW + 1
    assert login(client, "secreto123", ip="9.9.9.9").status_code == 200


def test_register_limit(client, clock, monkeypatch):
    monkeypatch.setattr(ratelimit, "REGISTER_MAX_PER_IP", 3)
    ratelimit.reset_all()
    for i in range(3):
        r = client.post("/auth/register", headers={"x-test-ip": "5.5.5.5"},
                        json={"username": f"nuevo{i}", "display_name": "N", "email": f"n{i}@x.com", "password": "secreto123"})
        assert r.status_code == 201
    r = client.post("/auth/register", headers={"x-test-ip": "5.5.5.5"},
                    json={"username": "nuevo9", "display_name": "N", "email": "n9@x.com", "password": "secreto123"})
    assert r.status_code == 429 and "Retry-After" in r.headers
    r = client.post("/auth/register", headers={"x-test-ip": "6.6.6.6"},
                    json={"username": "nuevo9", "display_name": "N", "email": "n9@x.com", "password": "secreto123"})
    assert r.status_code == 201


def test_sliding_window_unit():
    w = ratelimit.SlidingWindow(10)
    for t in (0, 1, 2):
        w.add("k", now=t)
    assert w.count("k", now=5) == 3
    assert w.retry_after("k", 3, now=5) == 5   # cuando venza el evento de t=0
    assert w.count("k", now=10.5) == 2
    assert w.retry_after("k", 3, now=10.5) == 0
    assert w.count("k", now=100) == 0
