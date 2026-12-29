import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import mailer, notifications, ratelimit
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import PasswordReset, Reservation


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(ratelimit, "client_ip", lambda req: req.headers.get("x-test-ip", "1.1.1.1"))
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def verify_token_from(msg):
    m = re.search(r"/#/verify/([A-Za-z0-9_-]+)", body_text(msg))
    assert m, body_text(msg)
    return m.group(1)


def register(c, username, notify=True, verified=True):
    r = c.post("/auth/register", json={"username": username, "display_name": username.title(),
                                        "email": f"{username}@example.com", "password": "secreto123"})
    h = {"Authorization": "Bearer " + r.json()["access_token"]}
    if verified:
        msg = [m for m in mailer.OUTBOX if m["To"] == f"{username}@example.com"][-1]
        assert c.post("/auth/verify-email", json={"token": verify_token_from(msg)}).status_code == 200
    if not notify:
        c.patch("/me", headers=h, json={"notify_email": False})
    mailer.OUTBOX.clear()
    return h


def body_text(msg):
    return msg.get_body(preferencelist=("plain",)).get_content()


def token_from(msg):
    m = re.search(r"/#/reset/([A-Za-z0-9_-]+)", body_text(msg))
    assert m, body_text(msg)
    return m.group(1)


def test_forgot_and_reset_flow(client):
    register(client, "ana")
    r = client.post("/auth/forgot", json={"email": "ANA@example.com"})
    assert r.status_code == 202
    assert len(mailer.OUTBOX) == 1
    msg = mailer.OUTBOX[0]
    assert msg["To"] == "ana@example.com" and "contrase" in msg["Subject"]
    assert msg.get_body(preferencelist=("html",)) is not None  # tiene version HTML
    token = token_from(msg)

    # el token no se guarda en claro
    with SessionLocal() as db:
        assert db.query(PasswordReset).count() == 1
        assert db.query(PasswordReset).first().token_hash != token

    r = client.post("/auth/reset", json={"token": token, "password": "nuevaclave1"})
    assert r.status_code == 200 and r.json()["access_token"]
    assert client.post("/auth/login", json={"username": "ana", "password": "secreto123"}).status_code == 401
    assert client.post("/auth/login", json={"username": "ana", "password": "nuevaclave1"}).status_code == 200

    # un solo uso
    r = client.post("/auth/reset", json={"token": token, "password": "otraclave12"})
    assert r.status_code == 400


def test_forgot_unknown_email_same_answer(client):
    register(client, "ana")
    a = client.post("/auth/forgot", json={"email": "ana@example.com"})
    b = client.post("/auth/forgot", json={"email": "noexiste@example.com"})
    assert a.status_code == b.status_code == 202 and a.json() == b.json()
    assert len(mailer.OUTBOX) == 1


def test_new_token_invalidates_after_use_and_expiry(client, monkeypatch):
    register(client, "ana")
    client.post("/auth/forgot", json={"email": "ana@example.com"})
    client.post("/auth/forgot", json={"email": "ana@example.com"})
    t1, t2 = token_from(mailer.OUTBOX[0]), token_from(mailer.OUTBOX[1])
    assert client.post("/auth/reset", json={"token": t2, "password": "nuevaclave1"}).status_code == 200
    # usar uno invalida los demas pendientes
    assert client.post("/auth/reset", json={"token": t1, "password": "nuevaclave2"}).status_code == 400

    client.post("/auth/forgot", json={"email": "ana@example.com"})
    t3 = token_from(mailer.OUTBOX[2])
    real_now = notifications.now_utc()
    monkeypatch.setattr(notifications, "now_utc", lambda: real_now + timedelta(hours=2))
    assert client.post("/auth/reset", json={"token": t3, "password": "nuevaclave3"}).status_code == 400
    assert client.post("/auth/reset", json={"token": "x" * 43, "password": "nuevaclave3"}).status_code == 400
    assert client.post("/auth/reset", json={"token": "corto", "password": "nuevaclave3"}).status_code == 422


def test_forgot_rate_limits(client, monkeypatch):
    register(client, "ana")
    for _ in range(5):
        assert client.post("/auth/forgot", json={"email": "ana@example.com"}).status_code == 202
    # por mail: como mucho 3 por hora (se responde igual, pero no se manda)
    assert len(mailer.OUTBOX) == ratelimit.FORGOT_MAX_PER_EMAIL
    monkeypatch.setattr(ratelimit, "FORGOT_MAX_PER_IP", 6)
    client.post("/auth/forgot", json={"email": "otro@example.com"})
    r = client.post("/auth/forgot", json={"email": "otro2@example.com"})
    assert r.status_code == 429


def test_draw_sends_emails_respecting_preference(client):
    hs = {"ana": register(client, "ana"), "beto": register(client, "beto"),
          "caro": register(client, "caro", notify=False)}
    g = client.post("/groups", headers=hs["ana"], json={"name": "Familia", "budget_max": 20000,
                                                       "event_date": "2026-12-24"}).json()
    for n in ("beto", "caro"):
        client.post(f"/invites/{g['invite_code']}/join", headers=hs[n])
    mailer.OUTBOX.clear()
    client.post(f"/groups/{g['id']}/draw", headers=hs["ana"])

    to = sorted(m["To"] for m in mailer.OUTBOX)
    assert to == ["ana@example.com", "beto@example.com"]  # caro desactivo los avisos
    for m in mailer.OUTBOX:
        me = m["To"].split("@")[0]
        receiver = client.get(f"/groups/{g['id']}", headers=hs[me]).json()["my_receiver"]
        text = body_text(m)
        assert receiver["display_name"] in text and "$ 20.000" in text and "24/12/2026" in text
        assert f"/#/g/{g['id']}" in text


def test_expiring_reservation_reminder_sent_once(client, monkeypatch):
    ana = register(client, "ana")
    beto = register(client, "beto")
    caro = register(client, "caro", notify=False)
    w1 = client.post("/wishes", headers=ana, json={"title": "Libro"}).json()
    w2 = client.post("/wishes", headers=ana, json={"title": "Taza"}).json()
    w3 = client.post("/wishes", headers=ana, json={"title": "Mate"}).json()
    client.post(f"/wishes/{w1['id']}/reserve", headers=beto, json={"days": 1})   # vence en 24 h
    client.post(f"/wishes/{w2['id']}/reserve", headers=beto, json={"days": 7})   # lejos
    client.post(f"/wishes/{w3['id']}/reserve", headers=caro, json={"days": 1})   # sin avisos
    mailer.OUTBOX.clear()

    with SessionLocal() as db:
        assert notifications.send_expiring_reminders(db) == 1
    assert len(mailer.OUTBOX) == 1
    m = mailer.OUTBOX[0]
    assert m["To"] == "beto@example.com" and "Libro" in m["Subject"]
    assert "/#/reservations" in body_text(m)

    with SessionLocal() as db:
        assert notifications.send_expiring_reminders(db) == 0  # no repite
        r = db.query(Reservation).filter_by(wish_id=w3["id"]).one()
        assert r.reminder_sent_at is not None  # marcado igual, aunque no se mando
    assert len(mailer.OUTBOX) == 1

    # comprado -> ya no corresponde aviso
    client.post(f"/wishes/{w2['id']}/gifted", headers=beto)
    with SessionLocal() as db:
        assert notifications.send_expiring_reminders(db) == 0


def test_profile_notify_toggle(client):
    h = register(client, "ana")
    assert client.get("/me", headers=h).json()["notify_email"] is True
    assert client.patch("/me", headers=h, json={"notify_email": False}).json()["notify_email"] is False


def test_smtp_failure_does_not_break_request(client, monkeypatch):
    register(client, "ana")
    monkeypatch.setattr(mailer, "MAIL_BACKEND", "smtp")
    monkeypatch.setattr(mailer, "SMTP_HOST", "127.0.0.1")
    monkeypatch.setattr(mailer, "SMTP_PORT", 1)  # nada escucha ahi
    monkeypatch.setattr(mailer, "send_async", mailer.send)  # sincrono para el test
    assert client.post("/auth/forgot", json={"email": "ana@example.com"}).status_code == 202


def _signup(c, username):
    return c.post("/auth/register", json={"username": username, "display_name": username.title(),
                                           "email": f"{username}@example.com", "password": "secreto123"})


def test_admin_signup_notification(client, monkeypatch):
    monkeypatch.setattr(notifications, "ADMIN_EMAILS", ["admin1@example.com", "admin2@example.com"])
    _signup(client, "ana")
    admin = [m for m in mailer.OUTBOX if m["To"].startswith("admin")]
    assert sorted(m["To"] for m in admin) == ["admin1@example.com", "admin2@example.com"]
    text = body_text(admin[0])
    assert "@ana" in text and "ana@example.com" in text and "1 usuario en total" in text
    assert "(@ana)" in admin[0]["Subject"]
    mailer.OUTBOX.clear()
    _signup(client, "beto")
    admin = [m for m in mailer.OUTBOX if m["To"].startswith("admin")]
    assert "2 usuarios en total" in body_text(admin[0])

    # registro fallido (duplicado): no avisa
    mailer.OUTBOX.clear()
    r = client.post("/auth/register", json={"username": "ana", "display_name": "x",
                                            "email": "otro@example.com", "password": "secreto123"})
    assert r.status_code == 409 and mailer.OUTBOX == []


def test_admin_notification_disabled_by_default(client, monkeypatch):
    monkeypatch.setattr(notifications, "ADMIN_EMAILS", [])
    _signup(client, "ana")
    assert [m["To"] for m in mailer.OUTBOX] == ["ana@example.com"]  # solo la confirmacion


# ---------- confirmar mail ----------

def test_verification_flow(client):
    r = _signup(client, "ana")
    h = {"Authorization": "Bearer " + r.json()["access_token"]}
    assert [m["To"] for m in mailer.OUTBOX] == ["ana@example.com"]
    msg = mailer.OUTBOX[0]
    assert "Confirm" in msg["Subject"]
    token = verify_token_from(msg)

    assert client.get("/me", headers=h).json()["email_verified"] is False
    assert "email_verified_at" not in client.get("/me", headers=h).json()

    r = client.post("/auth/verify-email", json={"token": token})
    assert r.status_code == 200 and r.json()["username"] == "ana"
    assert client.get("/me", headers=h).json()["email_verified"] is True

    # un solo uso
    assert client.post("/auth/verify-email", json={"token": token}).status_code == 400
    assert client.post("/auth/verify-email", json={"token": "x" * 43}).status_code == 400

    # ya confirmado: reenviar no manda nada
    mailer.OUTBOX.clear()
    r = client.post("/me/resend-verification", headers=h)
    assert r.status_code == 202 and mailer.OUTBOX == []


def test_resend_and_expiry(client, monkeypatch):
    h = {"Authorization": "Bearer " + _signup(client, "ana").json()["access_token"]}
    old = verify_token_from(mailer.OUTBOX[0])
    mailer.OUTBOX.clear()
    for _ in range(3):
        assert client.post("/me/resend-verification", headers=h).status_code == 202
    assert len(mailer.OUTBOX) == 3
    assert client.post("/me/resend-verification", headers=h).status_code == 429
    assert client.post("/me/resend-verification").status_code == 401

    new = verify_token_from(mailer.OUTBOX[-1])
    real_now = notifications.now_utc()
    monkeypatch.setattr(notifications, "now_utc", lambda: real_now + timedelta(hours=49))
    assert client.post("/auth/verify-email", json={"token": new}).status_code == 400
    monkeypatch.setattr(notifications, "now_utc", lambda: real_now)
    # cualquiera de los vigentes sirve; usar uno invalida el resto
    assert client.post("/auth/verify-email", json={"token": old}).status_code == 200
    assert client.post("/auth/verify-email", json={"token": new}).status_code == 400


def test_unverified_gets_no_automatic_notices(client):
    hs = {"ana": register(client, "ana"), "beto": register(client, "beto"),
          "caro": register(client, "caro", verified=False)}
    g = client.post("/groups", headers=hs["ana"], json={"name": "Familia"}).json()
    for n in ("beto", "caro"):
        client.post(f"/invites/{g['invite_code']}/join", headers=hs[n])
    mailer.OUTBOX.clear()
    client.post(f"/groups/{g['id']}/draw", headers=hs["ana"])
    assert sorted(m["To"] for m in mailer.OUTBOX) == ["ana@example.com", "beto@example.com"]

    # recuperar clave si llega aunque no este confirmado
    mailer.OUTBOX.clear()
    client.post("/auth/forgot", json={"email": "caro@example.com"})
    assert [m["To"] for m in mailer.OUTBOX] == ["caro@example.com"]


def test_existing_users_backfilled_as_verified():
    from sqlalchemy import inspect, text
    from app.main import ensure_columns
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(30), created_at TIMESTAMP)"))
        conn.execute(text("INSERT INTO users (id, username, created_at) VALUES (1, 'viejo', '2026-12-01 10:00:00')"))
    ensure_columns()
    with engine.begin() as conn:
        v = conn.execute(text("SELECT email_verified_at FROM users WHERE id = 1")).scalar()
        conn.execute(text("DROP TABLE users"))
    assert v is not None
