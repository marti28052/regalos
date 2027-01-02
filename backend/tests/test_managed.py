import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import mailer
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import User
from tests.test_mail import register


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def as_(h, username):
    return {**h, "X-Act-As": username}


def make_list(c, h, name="Tomi", privacy="registered", **extra):
    r = c.post("/managed", json={"display_name": name, "privacy": privacy, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_create_and_edit_as_list(client):
    papa = register(client, "papa")
    otro = register(client, "otro")
    lst = make_list(client, papa, "Tomás", birthday="2019-03-14")
    u = lst["username"]
    assert u.startswith("tomas-") and lst["managers"][0]["username"] == "papa" and lst["privacy"] == "registered"

    # nadie puede entrar como la lista
    with SessionLocal() as db:
        email = db.scalar(select(User.email).where(User.username == u))
    assert client.post("/auth/login", json={"username": u, "password": "x" * 10}).status_code == 401
    assert client.post("/auth/forgot", json={"email": email}).status_code == 202 and mailer.OUTBOX == []

    # el administrador carga deseos "como" la lista
    w = client.post("/wishes", json={"title": "Lego"}, headers=as_(papa, u))
    assert w.status_code == 201
    assert [x["title"] for x in client.get("/wishes/mine", headers=as_(papa, u)).json()] == ["Lego"]
    assert client.get("/wishes/mine", headers=papa).json() == []          # no se mezcla con la suya
    # otro usuario no puede actuar como la lista ni tocar sus deseos
    assert client.get("/wishes/mine", headers=as_(otro, u)).status_code == 404
    assert client.patch(f"/wishes/{w.json()['id']}", json={"title": "x"}, headers=otro).status_code == 404
    assert client.patch(f"/managed/{u}", json={"display_name": "x"}, headers=otro).status_code == 404
    # ni actuar como un usuario comun
    assert client.get("/wishes/mine", headers=as_(papa, "otro")).status_code == 404

    # los demas la ven como una lista normal, con quien la administra y el cumple
    prof = client.get(f"/users/{u}", headers=otro).json()
    assert prof["is_managed"] and [m["username"] for m in prof["managed_by"]] == ["papa"]
    assert prof["birthday"] == "2019-03-14" and prof["can_view"] and not prof["i_manage"]
    assert [x["title"] for x in client.get(f"/users/{u}/wishes", headers=otro).json()] == ["Lego"]
    # y en el perfil de papa aparece la lista
    assert [m["username"] for m in client.get("/users/papa", headers=otro).json()["managed_lists"]] == [u]
    # no aparece en la busqueda
    assert client.get("/users/search", params={"q": "tom"}, headers=otro).json() == []


def test_managers_see_reservations(client):
    mama = register(client, "mama")
    tia = register(client, "tia")
    lst = make_list(client, mama, "Lola")
    u = lst["username"]
    w1 = client.post("/wishes", json={"title": "Bici"}, headers=as_(mama, u)).json()["id"]
    w2 = client.post("/wishes", json={"title": "Libro"}, headers=as_(mama, u)).json()["id"]
    assert client.post(f"/wishes/{w1}/reserve", json={"days": 5}, headers=tia).status_code == 201
    assert client.post(f"/wishes/{w2}/reserve", json={"days": 5}, headers=tia).status_code == 201
    assert client.post(f"/wishes/{w2}/gifted", headers=tia).status_code == 204
    res = {r["wish_id"]: r for r in client.get(f"/managed/{u}/reservations", headers=mama).json()}
    assert res[w1]["status"] == "active" and res[w1]["reserver"]["username"] == "tia"
    assert res[w2]["status"] == "gifted"
    # solo administradores
    assert client.get(f"/managed/{u}/reservations", headers=tia).status_code == 404
    # el administrador tambien puede reservar en la lista que maneja (compra el regalo)
    w3 = client.post("/wishes", json={"title": "Pelota"}, headers=as_(mama, u)).json()["id"]
    assert client.post(f"/wishes/{w3}/reserve", json={"days": 2}, headers=mama).status_code == 201


def test_co_managers(client):
    mama = register(client, "mama")
    papa = register(client, "papa")
    otro = register(client, "otro")
    u = make_list(client, mama, "Lola", privacy="private")["username"]
    assert client.post(f"/managed/{u}/managers", json={"username": "@papa"}, headers=mama).json() == {"status": "pending"}
    # mientras no acepta, no administra (y al ser privada no la ve)
    assert client.get("/wishes/mine", headers=as_(papa, u)).status_code == 404
    assert client.get(f"/users/{u}/wishes", headers=papa).status_code == 403
    inv = client.get("/managed", headers=papa).json()["invites"]
    assert inv[0]["list"]["username"] == u and inv[0]["invited_by"]["username"] == "mama"
    assert client.post(f"/managed-invites/{u}/accept", headers=papa).status_code == 204
    assert client.post("/wishes", json={"title": "Muñeca"}, headers=as_(papa, u)).status_code == 201
    assert client.get(f"/users/{u}/wishes", headers=papa).status_code == 200   # privada pero la administra
    assert sorted(m["username"] for m in client.get("/managed", headers=mama).json()["lists"][0]["managers"]) == ["mama", "papa"]
    # un tercero no puede invitar ni sacar
    assert client.post(f"/managed/{u}/managers", json={"username": "otro"}, headers=otro).status_code == 404
    # no se puede dejar la lista sin administradores
    assert client.delete(f"/managed/{u}/managers/papa", headers=mama).status_code == 204
    r = client.delete(f"/managed/{u}/managers/mama", headers=mama)
    assert r.status_code == 400 and "elimin" in r.json()["detail"]
    # invitacion rechazada
    client.post(f"/managed/{u}/managers", json={"username": "otro"}, headers=mama)
    assert client.delete(f"/managed-invites/{u}", headers=otro).status_code == 204
    assert client.get("/managed", headers=otro).json()["invites"] == []
    # eliminar la lista
    assert client.delete(f"/managed/{u}", headers=mama).status_code == 204
    assert client.get(f"/users/{u}", headers=otro).status_code == 404


def test_private_managed_list_link_and_requests(client):
    mama = register(client, "mama")
    abu = register(client, "abuela")
    u = make_list(client, mama, "Tomi", privacy="private")["username"]
    client.post("/wishes", json={"title": "Autito"}, headers=as_(mama, u))
    # link secreto de la lista (actuando como ella)
    link = client.get("/me/share-link", headers=as_(mama, u)).json()
    assert link["secret"] and "/s/" in link["url"]
    k = link["url"].rsplit("/", 1)[1]
    assert client.get(f"/public/s/{k}").json()["user"]["username"] == u
    # la abuela pide seguir; lo acepta mama desde la lista
    assert client.post(f"/users/{u}/follow", headers=abu).json() == {"status": "pending"}
    assert [x["username"] for x in client.get("/me/follow-requests", headers=as_(mama, u)).json()] == ["abuela"]
    assert client.get("/me/follow-requests", headers=mama).json() == []   # no se mezcla con las suyas
    assert client.post("/me/follow-requests/abuela/accept", headers=as_(mama, u)).status_code == 204
    assert client.get(f"/users/{u}/wishes", headers=abu).status_code == 200


def test_sizes_visibility(client):
    yo = register(client, "martin")
    ana = register(client, "ana")
    r = client.put("/me/sizes", json={"sizes": {"remera": "L", "calzado": "42 (27 cm)", "otros": "Prefiere colores oscuros"}},
                   headers=yo)
    assert r.status_code == 200 and [s["key"] for s in r.json()["sizes"]] == ["remera", "calzado", "otros"]
    assert r.json()["visibility"] == "members"
    # con cuenta los ve; en la lista publica sin cuenta no (visibilidad por defecto)
    assert {s["key"]: s["value"] for s in client.get("/users/martin", headers=ana).json()["sizes"]}["remera"] == "L"
    assert client.get("/public/users/martin").json()["sizes"] is None
    # visibles como la lista
    client.put("/me/sizes", json={"visibility": "list"}, headers=yo)
    assert len(client.get("/public/users/martin").json()["sizes"]) == 3
    # borrar uno dejandolo vacio; claves desconocidas o textos largos no
    r = client.put("/me/sizes", json={"sizes": {"remera": ""}}, headers=yo).json()
    assert [s["key"] for s in r["sizes"]] == ["calzado", "otros"]
    assert client.put("/me/sizes", json={"sizes": {"sombrero": "M"}}, headers=yo).status_code == 400
    assert client.put("/me/sizes", json={"sizes": {"remera": "x" * 61}}, headers=yo).status_code == 400
    # si no puede ver la lista, tampoco los talles
    client.patch("/me", json={"privacy": "private"}, headers=yo)
    assert client.get("/users/martin", headers=ana).json()["sizes"] is None

    # talles de una lista administrada, cargados por su administrador
    u = make_list(client, yo, "Tomi")["username"]
    client.put("/me/sizes", json={"sizes": {"calzado": "28"}}, headers=as_(yo, u))
    assert client.get(f"/users/{u}", headers=ana).json()["sizes"][0]["value"] == "28"
    assert client.get("/me/sizes", headers=ana).json()["sizes"] == []
    assert client.put("/me/sizes", json={"sizes": {"calzado": "30"}}, headers=as_(ana, u)).status_code == 404


def test_birthday_in_profile(client):
    yo = register(client, "martin")
    ana = register(client, "ana")
    me = client.patch("/me", json={"birthday": "1985-05-20"}, headers=yo).json()
    assert me["birthday"] == "1985-05-20"
    assert client.get("/users/martin", headers=ana).json()["birthday"] == "1985-05-20"
    assert client.patch("/me", json={"clear_birthday": True}, headers=yo).json()["birthday"] is None
