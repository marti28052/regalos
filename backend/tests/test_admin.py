import io
import time

import pyotp
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import cli, images, mailer, ratelimit
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import Group, GroupMember, User, Wish
from tests.test_mail import register

LAN = {"X-Test-IP": "192.168.88.20"}
WAN = {"X-Test-IP": "8.8.8.8"}


@pytest.fixture()
def client(monkeypatch):
    # la IP del cliente sale de un header solo en los tests
    monkeypatch.setattr(ratelimit, "client_ip", lambda request: request.headers.get("x-test-ip", "8.8.8.8"))
    monkeypatch.delenv("ADMIN_ALLOW_IPS", raising=False)
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def make_admin(username):
    assert cli.main(["make-admin", username]) == 0


def png():
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (10, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


def setup_admin(c, h):
    """Configura el 2FA y devuelve (headers con token de admin, secreto)."""
    s = c.post("/admin/2fa/setup", headers={**h, **LAN})
    assert s.status_code == 200 and s.json()["qr"].startswith("data:image/png;base64,")
    secret = s.json()["secret"]
    r = c.post("/admin/2fa/enable", json={"code": pyotp.TOTP(secret).now()}, headers={**h, **LAN})
    assert r.status_code == 200, r.text
    return {**h, **LAN, "X-Admin-Token": r.json()["token"]}, secret


def test_panel_is_hidden(client, monkeypatch):
    yo = register(client, "martin")
    otro = register(client, "comun")
    make_admin("martin")
    # usuario comun desde la LAN: 404
    assert client.get("/admin/status", headers={**otro, **LAN}).status_code == 404
    # sin sesion: 401; admin desde internet: 404
    assert client.get("/admin/status", headers=LAN).status_code == 401
    assert client.get("/admin/status", headers={**yo, **WAN}).status_code == 404
    # admin desde la LAN: si
    st = client.get("/admin/status", headers={**yo, **LAN}).json()
    assert st == {"username": "martin", "totp_enabled": False, "session_minutes": 30}
    # IP publica habilitada en ADMIN_ALLOW_IPS
    monkeypatch.setenv("ADMIN_ALLOW_IPS", "8.8.8.8, 203.0.113.0/24")
    assert client.get("/admin/status", headers={**yo, **WAN}).status_code == 200
    assert client.get("/admin/status", headers={**yo, "X-Test-IP": "203.0.113.9"}).status_code == 200
    assert client.get("/admin/status", headers={**yo, "X-Test-IP": "1.1.1.1"}).status_code == 404


def test_2fa_and_admin_session(client):
    yo = register(client, "martin")
    make_admin("martin")
    # sin 2FA no hay sesion de admin
    assert client.post("/admin/session", json={"code": "123456"}, headers={**yo, **LAN}).status_code == 400
    adm, secret = setup_admin(client, yo)
    assert client.post("/admin/2fa/setup", headers={**yo, **LAN}).status_code == 409
    # el mismo codigo no se puede reusar
    totp = pyotp.TOTP(secret)
    assert client.post("/admin/session", json={"code": totp.now()}, headers={**yo, **LAN}).status_code == 400
    nxt = totp.at(time.time() + 30)
    r = client.post("/admin/session", json={"code": nxt}, headers={**yo, **LAN})
    assert r.status_code == 200 and r.json()["token"]
    # las llamadas de admin piden el token de admin, no alcanza la sesion normal
    assert client.get("/admin/users", headers={**yo, **LAN}).status_code == 401
    assert client.get("/admin/users", headers={**yo, **LAN, "X-Admin-Token": yo["Authorization"][7:]}).status_code == 401
    assert client.get("/admin/users", headers=adm).status_code == 200
    # ni con token valido desde internet
    assert client.get("/admin/users", headers={**adm, **WAN}).status_code == 404
    # si le sacan el admin, el token deja de servir
    cli.main(["remove-admin", "martin"])
    assert client.get("/admin/users", headers=adm).status_code == 404


def test_code_brute_force_limited(client):
    yo = register(client, "martin")
    make_admin("martin")
    setup_admin(client, yo)
    for _ in range(5):
        assert client.post("/admin/session", json={"code": "000000"}, headers={**yo, **LAN}).status_code == 400
    assert client.post("/admin/session", json={"code": "000000"}, headers={**yo, **LAN}).status_code == 429


def test_users_list_without_content(client):
    yo = register(client, "martin")
    ana = register(client, "ana")
    register(client, "beto", verified=False)
    client.post("/wishes", json={"title": "Secreto de Ana", "description": "talle M"}, headers=ana)
    make_admin("martin")
    adm, _ = setup_admin(client, yo)

    data = client.get("/admin/users", headers=adm).json()
    assert data["total"] == 3
    rows = {u["username"]: u for u in data["users"]}
    assert rows["ana"]["wishes"] == 1 and rows["ana"]["email"] == "ana@example.com"
    assert rows["beto"]["email_verified"] is False and rows["martin"]["is_admin"] is True
    assert [u["username"] for u in client.get("/admin/users", params={"q": "ana@"}, headers=adm).json()["users"]] == ["ana"]
    assert [u["username"] for u in client.get("/admin/users", params={"filter": "unverified"}, headers=adm).json()["users"]] == ["beto"]
    detail = client.get(f"/admin/users/{rows['ana']['id']}", headers=adm)
    assert detail.status_code == 200
    # nada del contenido de la lista
    assert "Secreto" not in detail.text and "talle" not in detail.text
    assert "Secreto" not in client.get("/admin/users", headers=adm).text


def test_suspend_and_reactivate(client):
    yo = register(client, "martin")
    ana = register(client, "ana")
    otro = register(client, "otro")
    client.post("/wishes", json={"title": "Mate"}, headers=ana)
    make_admin("martin")
    adm, _ = setup_admin(client, yo)
    ana_id = client.get("/me", headers=ana).json()["id"]

    assert client.post(f"/admin/users/{ana_id}/suspend", json={"reason": "spam"}, headers=adm).status_code == 204
    # su sesion deja de valer, no puede entrar, y nadie ve su lista
    assert client.get("/me", headers=ana).status_code == 401
    r = client.post("/auth/login", json={"username": "ana", "password": "secreto123"})
    assert r.status_code == 403 and "suspendida" in r.json()["detail"]
    assert client.get("/users/ana", headers=otro).status_code == 404
    assert client.get("/users/ana/wishes", headers=otro).status_code == 404
    assert client.get("/public/users/ana").status_code == 404
    assert client.get("/users/search", params={"q": "ana"}, headers=otro).json() == []
    assert client.get("/admin/users", params={"filter": "suspended"}, headers=adm).json()["total"] == 1

    assert client.post(f"/admin/users/{ana_id}/reactivate", headers=adm).status_code == 204
    assert client.post("/auth/login", json={"username": "ana", "password": "secreto123"}).status_code == 200
    assert client.get("/public/users/ana").status_code == 200

    # no se puede suspender ni borrar a un admin (ni a uno mismo) desde el panel
    my_id = client.get("/me", headers=yo).json()["id"]
    assert client.post(f"/admin/users/{my_id}/suspend", json={}, headers=adm).status_code == 400
    assert client.request("DELETE", f"/admin/users/{my_id}", json={"confirm_username": "martin"}, headers=adm).status_code == 400

    acts = client.get("/admin/actions", headers=adm).json()
    assert [a["action"] for a in acts][:2] == ["reactivate", "suspend"]
    assert acts[1]["target"] == "ana" and acts[1]["detail"] == "spam" and acts[1]["ip"] == "192.168.88.20"


def test_support_actions(client):
    yo = register(client, "martin")
    register(client, "beto", verified=False)
    make_admin("martin")
    adm, _ = setup_admin(client, yo)
    beto = next(u for u in client.get("/admin/users", headers=adm).json()["users"] if u["username"] == "beto")
    mailer.OUTBOX.clear()
    r = client.post(f"/admin/users/{beto['id']}/password-reset", headers=adm)
    assert r.status_code == 202 and [m["To"] for m in mailer.OUTBOX] == ["beto@example.com"]
    assert client.post(f"/admin/users/{beto['id']}/verify-email", headers=adm).status_code == 204
    assert client.get(f"/admin/users/{beto['id']}", headers=adm).json()["email_verified"] is True


def test_delete_user(client):
    yo = register(client, "martin")
    ana = register(client, "ana")
    beto = register(client, "beto")
    w = client.post("/wishes", json={"title": "Bici"}, headers=ana).json()["id"]
    img = client.post(f"/wishes/{w}/images", files={"file": ("a.png", png(), "image/png")}, headers=ana).json()
    fname = img["images"][0]["url"].rsplit("/", 1)[1]
    client.post(f"/wishes/{w}/reserve", json={"days": 3}, headers=beto)
    g = client.post("/groups", json={"name": "Navidad"}, headers=ana).json()
    client.post(f"/invites/{g['invite_code']}/join", headers=beto)
    g2 = client.post("/groups", json={"name": "Solo Ana"}, headers=ana).json()
    make_admin("martin")
    adm, _ = setup_admin(client, yo)
    ana_id = client.get("/me", headers=ana).json()["id"]

    assert client.request("DELETE", f"/admin/users/{ana_id}", json={"confirm_username": "anna"}, headers=adm).status_code == 400
    assert client.request("DELETE", f"/admin/users/{ana_id}", json={"confirm_username": "@Ana"}, headers=adm).status_code == 204

    with SessionLocal() as db:
        assert db.get(User, ana_id) is None
        assert db.scalars(select(Wish).where(Wish.owner_id == ana_id)).all() == []
        grp = db.get(Group, g["id"])
        beto_id = db.scalar(select(User.id).where(User.username == "beto"))
        assert grp is not None and grp.owner_id == beto_id           # paso al otro miembro
        assert db.get(Group, g2["id"]) is None                       # sin otros miembros: se borro
        assert db.scalar(select(GroupMember).where(GroupMember.user_id == ana_id)) is None
    assert not images.path_for(fname).exists()
    assert client.get("/reservations/mine", headers=beto).json() == []
    act = client.get("/admin/actions", headers=adm).json()[0]
    assert act["action"] == "delete_user" and act["target"] == "ana" and "1 grupo" in act["detail"]


def test_stats(client):
    yo = register(client, "martin")
    ana = register(client, "ana")
    client.post("/wishes", json={"title": "X"}, headers=ana)
    make_admin("martin")
    adm, _ = setup_admin(client, yo)
    s = client.get("/admin/stats", headers=adm).json()
    assert s["users"]["total"] == 2 and s["wishes"]["active"] == 1
    assert sum(d["count"] for d in s["signups_by_day"]) == 2


def test_cli(capsys):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    assert cli.main(["make-admin", "nadie"]) == 1
    assert cli.main([]) == 2
    Base.metadata.drop_all(bind=engine)
