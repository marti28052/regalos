from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.db import Base, engine
from app.main import app


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def reg(c, username, privacy=None, **extra):
    body = {"username": username, "display_name": username.title(),
            "email": f"{username}@example.com", "password": "secreto123", **extra}
    if privacy:
        body["privacy"] = privacy
    r = c.post("/auth/register", json=body)
    assert r.status_code == 201, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def wish(c, h, title="Auriculares"):
    r = c.post("/wishes", json={"title": title}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def secret_k(c, h):
    link = c.get("/me/share-link", headers=h).json()
    assert link["secret"] is True
    return urlparse(link["url"]).path.rsplit("/", 1)[1]


def test_private_account_hidden_and_locked(client):
    pri = reg(client, "priva", "private")
    otro = reg(client, "otro")
    wid = wish(client, pri)

    me = client.get("/me", headers=pri).json()
    assert me["privacy"] == "private"

    # no aparece en la busqueda
    assert client.get("/users/search", params={"q": "priva"}, headers=otro).json() == []
    # el perfil se ve (para pedir seguir) pero sin deseos
    prof = client.get("/users/priva", headers=otro).json()
    assert prof["private"] is True and prof["can_view"] is False and prof["follow_status"] is None
    assert client.get("/users/priva/wishes", headers=otro).status_code == 403
    assert client.post(f"/wishes/{wid}/reserve", json={"days": 3}, headers=otro).status_code == 403
    # sin cuenta y sin link: nada
    assert client.get("/public/users/priva").status_code == 404
    assert client.get("/share/priva").status_code == 404
    assert client.get("/share/priva/og.jpg").status_code == 404
    assert client.get("/public/users/priva", params={"k": "x" * 22}).status_code == 404


def test_follow_request_accept_reject_remove(client):
    pri = reg(client, "priva", "private")
    ana = reg(client, "ana")
    beto = reg(client, "beto")
    wid = wish(client, pri)

    assert client.post("/users/priva/follow", headers=ana).json() == {"status": "pending"}
    assert client.post("/users/priva/follow", headers=beto).json() == {"status": "pending"}
    assert client.get("/users/priva", headers=ana).json()["follow_status"] == "pending"
    assert client.get("/users/priva/wishes", headers=ana).status_code == 403
    assert client.get("/following", headers=ana).json() == []   # pendiente no cuenta

    assert client.get("/me", headers=pri).json()["pending_requests"] == 2
    reqs = [u["username"] for u in client.get("/me/follow-requests", headers=pri).json()]
    assert sorted(reqs) == ["ana", "beto"]

    assert client.post("/me/follow-requests/ana/accept", headers=pri).status_code == 204
    assert client.delete("/me/follow-requests/beto", headers=pri).status_code == 204
    assert client.get("/me", headers=pri).json()["pending_requests"] == 0

    # ana ve y reserva; beto no
    assert client.get("/users/priva", headers=ana).json()["can_view"] is True
    assert len(client.get("/users/priva/wishes", headers=ana).json()) == 1
    assert client.post(f"/wishes/{wid}/reserve", json={"days": 3}, headers=ana).status_code == 201
    assert client.get("/users/priva", headers=beto).json()["follow_status"] is None
    assert client.get("/users/priva/wishes", headers=beto).status_code == 403

    # seguidores y quitar
    assert [u["username"] for u in client.get("/me/followers", headers=pri).json()] == ["ana"]
    assert client.delete("/me/followers/ana", headers=pri).status_code == 204
    assert client.get("/users/priva/wishes", headers=ana).status_code == 403
    # la reserva que ya tenia sigue siendo suya (puede liberarla)
    assert client.delete(f"/wishes/{wid}/reserve", headers=ana).status_code == 204


def test_secret_link(client):
    pri = reg(client, "priva", "private")
    nuevo = reg(client, "nuevo")
    wish(client, pri)
    k = secret_k(client, pri)
    url = client.get("/me/share-link", headers=pri).json()["url"]
    assert url == f"http://testserver/s/{k}" and "priva" not in url and len(k) >= 22

    # link nuevo /s/<clave>: lista, pagina para WhatsApp e imagen, sin el usuario en las URLs
    s = client.get(f"/public/s/{k}")
    assert s.status_code == 200 and s.json()["user"]["username"] == "priva"
    page = client.get(f"/share-secret/{k}")
    assert page.status_code == 200 and "noindex" in page.headers.get("x-robots-tag", "")
    assert f"/api/share-secret/{k}/og.jpg" in page.text and f"/#/s/{k}" in page.text
    assert "/l/priva" not in page.text and "share/priva" not in page.text
    assert client.get(f"/share-secret/{k}/og.jpg").status_code == 200
    assert client.get("/public/s/" + "x" * 22).status_code == 404
    assert client.get("/share-secret/" + "x" * 22).status_code == 404

    # sin cuenta con el link: ve la lista y la tarjeta de WhatsApp
    pub = client.get("/public/users/priva", params={"k": k})
    assert pub.status_code == 200 and len(pub.json()["wishes"]) == 1
    # links viejos /l/usuario?k= siguen andando y pasan al formato nuevo
    page = client.get("/share/priva", params={"k": k})
    assert page.status_code == 200 and f"/#/s/{k}" in page.text
    assert client.get("/share/priva/og.jpg", params={"k": k}).status_code == 200

    # con cuenta + link: queda siguiendo sin aprobacion
    assert client.post("/users/priva/follow", json={"k": k}, headers=nuevo).json() == {"status": "accepted"}
    assert client.get("/users/priva", headers=nuevo).json()["can_view"] is True

    # regenerar: el link viejo deja de andar, los seguidores siguen viendo
    rot = client.post("/me/share-link/rotate", headers=pri).json()
    k2 = urlparse(rot["url"]).path.rsplit("/", 1)[1]
    assert k2 != k
    assert client.get("/public/users/priva", params={"k": k}).status_code == 404
    assert client.get(f"/public/s/{k}").status_code == 404
    assert client.get(f"/public/s/{k2}").status_code == 200
    assert client.get("/public/users/priva", params={"k": k2}).status_code == 200
    assert client.get("/users/priva/wishes", headers=nuevo).status_code == 200
    otro = reg(client, "otro")
    assert client.post("/users/priva/follow", json={"k": k}, headers=otro).json() == {"status": "pending"}


def test_privacy_changes(client):
    yo = reg(client, "yo1", "private")
    ana = reg(client, "ana")
    client.post("/users/yo1/follow", headers=ana)
    # abrir la cuenta acepta las solicitudes pendientes
    me = client.patch("/me", json={"privacy": "public"}, headers=yo).json()
    assert me["privacy"] == "public" and me["list_public"] is True
    assert client.get("/users/yo1", headers=ana).json()["follow_status"] == "accepted"
    assert client.get("/public/users/yo1").status_code == 200
    assert client.get("/me/share-link", headers=yo).json() == {
        "url": "http://testserver/l/yo1", "secret": False}
    # con la cuenta abierta el link secreto no se usa
    assert client.get("/public/s/" + "y" * 22).status_code == 404

    # solo registrados: sin cuenta no, con cuenta si
    me = client.patch("/me", json={"privacy": "registered"}, headers=yo).json()
    assert me["privacy"] == "registered"
    assert client.get("/public/users/yo1").status_code == 404
    assert client.get("/users/yo1/wishes", headers=ana).status_code == 200

    # volver a privada: quien ya seguia sigue viendo
    client.patch("/me", json={"privacy": "private"}, headers=yo)
    assert client.get("/users/yo1/wishes", headers=ana).status_code == 200
    beto = reg(client, "beto")
    assert client.get("/users/yo1/wishes", headers=beto).status_code == 403


def test_old_clients_and_groups(client):
    # registro viejo con list_public sigue funcionando
    h = reg(client, "viejo", list_public=False)
    assert client.get("/me", headers=h).json()["privacy"] == "registered"

    # estar en el mismo grupo no da acceso a una lista privada
    pri = reg(client, "priva", "private")
    ana = reg(client, "ana")
    g = client.post("/groups", json={"name": "Navidad"}, headers=pri).json()
    assert client.post(f"/invites/{g['invite_code']}/join", headers=ana).status_code in (200, 201)
    assert client.get("/users/priva/wishes", headers=ana).status_code == 403
    assert client.get("/users/priva", headers=ana).json()["can_view"] is False
