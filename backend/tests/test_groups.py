import pytest
from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import Assignment


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def register(c, username):
    r = c.post("/auth/register", json={"username": username, "display_name": username.title(),
                                        "email": f"{username}@example.com", "password": "secreto123"})
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def setup_group(c, names):
    hs = {n: register(c, n) for n in names}
    owner = names[0]
    g = c.post("/groups", headers=hs[owner], json={"name": "Familia 2026", "budget_max": 20000,
                                                   "event_date": "2026-12-24"}).json()
    for n in names[1:]:
        r = c.post(f"/invites/{g['invite_code']}/join", headers=hs[n])
        assert r.status_code == 200, r.text
    return g, hs


def test_create_and_invite(client):
    ana = register(client, "ana")
    r = client.post("/groups", headers=ana, json={"name": "  Familia  ", "budget_max": 20000, "event_date": "2026-12-24"})
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["name"] == "Familia" and g["is_owner"] and g["member_count"] == 1 and g["status"] == "open"
    assert len(g["invite_code"]) == 16 and g["my_receiver"] is None

    # info publica de la invitacion, sin token
    info = client.get(f"/invites/{g['invite_code']}").json()
    assert info["name"] == "Familia" and info["owner"]["username"] == "ana" and info["member_count"] == 1
    assert "invite_code" not in info and "members" not in info
    assert client.get("/invites/codigo-invalido!!").status_code == 404
    assert client.get("/invites/AAAAAAAAAAAAAAAA").status_code == 404

    beto = register(client, "beto")
    # beto no es miembro: no ve el grupo
    assert client.get(f"/groups/{g['id']}", headers=beto).status_code == 404
    assert client.post(f"/invites/{g['invite_code']}/join", headers=beto).status_code == 200
    assert client.post(f"/invites/{g['invite_code']}/join", headers=beto).status_code == 200  # idempotente
    d = client.get(f"/groups/{g['id']}", headers=beto).json()
    assert d["member_count"] == 2 and not d["is_owner"]
    assert [m["username"] for m in d["members"]] == ["ana", "beto"]
    assert [x["id"] for x in client.get("/groups", headers=beto).json()] == [g["id"]]

    # share page para WhatsApp
    page = client.get(f"/share-invite/{g['invite_code']}").text
    assert "Amigo invisible: Familia" in page and "tope $20.000" in page and "24/12" in page
    assert f'location.replace("/#/i/{g["invite_code"]}")' in page


def test_draw_rules_and_privacy(client):
    names = ["ana", "beto", "caro", "dani", "eli"]
    g, hs = setup_group(client, names)
    gid = g["id"]

    # solo el organizador sortea
    assert client.post(f"/groups/{gid}/draw", headers=hs["beto"]).status_code == 403
    r = client.post(f"/groups/{gid}/draw", headers=hs["ana"])
    assert r.status_code == 200 and r.json()["status"] == "drawn"
    assert client.post(f"/groups/{gid}/draw", headers=hs["ana"]).status_code == 409

    # cada uno ve solo lo suyo
    got = {}
    for n in names:
        d = client.get(f"/groups/{gid}", headers=hs[n]).json()
        assert d["my_receiver"] is not None
        got[n] = d["my_receiver"]["username"]
        assert "assignments" not in d
    assert sorted(got.values()) == sorted(names)            # todos reciben
    assert all(giver != rec for giver, rec in got.items())  # nadie se saca a si mismo
    assert all(got[got[a]] != a for a in names)             # sin parejas cruzadas
    # un solo ciclo
    seen, cur = set(), "ana"
    while cur not in seen:
        seen.add(cur)
        cur = got[cur]
    assert seen == set(names)

    # la lista de grupos tambien muestra solo lo propio
    summary = client.get("/groups", headers=hs["caro"]).json()[0]
    assert summary["my_receiver"]["username"] == got["caro"]

    # despues del sorteo: no entra gente ni se va nadie
    fede = register(client, "fede")
    assert client.post(f"/invites/{g['invite_code']}/join", headers=fede).status_code == 409
    assert client.delete(f"/groups/{gid}/members/{d['members'][1]['id']}", headers=hs["ana"]).status_code == 409

    # rehacer
    r = client.post(f"/groups/{gid}/reset", headers=hs["ana"])
    assert r.json()["status"] == "open" and r.json()["my_receiver"] is None
    with SessionLocal() as db:
        assert db.query(Assignment).filter_by(group_id=gid).count() == 0
    assert client.post(f"/invites/{g['invite_code']}/join", headers=fede).status_code == 200


def test_min_members_leave_remove_delete(client):
    g, hs = setup_group(client, ["ana", "beto"])
    gid = g["id"]
    r = client.post(f"/groups/{gid}/draw", headers=hs["ana"])
    assert r.status_code == 400 and "3" in r.json()["detail"]

    members = {m["username"]: m["id"] for m in client.get(f"/groups/{gid}", headers=hs["ana"]).json()["members"]}
    # beto no puede sacar a ana, ni ana salir (es organizadora)
    assert client.delete(f"/groups/{gid}/members/{members['ana']}", headers=hs["beto"]).status_code == 403
    assert client.delete(f"/groups/{gid}/members/{members['ana']}", headers=hs["ana"]).status_code == 400
    # beto se va
    assert client.delete(f"/groups/{gid}/members/{members['beto']}", headers=hs["beto"]).status_code == 204
    assert client.get(f"/groups/{gid}", headers=hs["beto"]).status_code == 404

    # ana lo saca despues de que vuelve
    client.post(f"/invites/{g['invite_code']}/join", headers=hs["beto"])
    assert client.delete(f"/groups/{gid}/members/{members['beto']}", headers=hs["ana"]).status_code == 204

    # nuevo link invalida el anterior
    old = g["invite_code"]
    new = client.post(f"/groups/{gid}/new-invite", headers=hs["ana"]).json()["invite_code"]
    assert new != old and client.get(f"/invites/{old}").status_code == 404
    assert client.post(f"/groups/{gid}/new-invite", headers=hs["beto"]).status_code == 404

    # editar y borrar
    r = client.patch(f"/groups/{gid}", headers=hs["ana"], json={"budget_max": None, "name": "Amigos"})
    assert r.json()["name"] == "Amigos" and r.json()["budget_max"] is None
    assert client.delete(f"/groups/{gid}", headers=hs["beto"]).status_code == 404
    assert client.delete(f"/groups/{gid}", headers=hs["ana"]).status_code == 204
    assert client.get("/groups", headers=hs["ana"]).json() == []


def test_draw_distribution_is_random(client):
    """Con 4 personas hay 6 ciclos posibles: en 60 sorteos deberian aparecer varios."""
    g, hs = setup_group(client, ["ana", "beto", "caro", "dani"])
    gid = g["id"]
    seen = set()
    for _ in range(60):
        client.post(f"/groups/{gid}/draw", headers=hs["ana"])
        seen.add(client.get(f"/groups/{gid}", headers=hs["ana"]).json()["my_receiver"]["username"])
        client.post(f"/groups/{gid}/reset", headers=hs["ana"])
    assert seen == {"beto", "caro", "dani"}
