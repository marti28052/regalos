"""Listas administradas: listas para otra persona que no usa la app.

Por dentro es un User con is_managed=True (sin mail real ni clave usable). Sus administradores
editan la lista mandando el header X-Act-As: <usuario de la lista>; el resto (reservar, seguir)
lo hacen como ellos mismos.
"""
import re
import secrets
import unicodedata
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import images, schemas, usernames
from .auth import current_user, hash_password
from .db import get_db
from .models import Follow, ListManager, Reservation, User, UserSize, Wish, WishImage

router = APIRouter(tags=["listas administradas"])

MAX_MANAGED_PER_USER = 20
NOT_YOURS = HTTPException(status.HTTP_404_NOT_FOUND, "Lista no encontrada")


# ---------- helpers ----------

def manager_row(db: Session, list_user_id: int, manager_id: int) -> ListManager | None:
    return db.get(ListManager, (list_user_id, manager_id))


def is_manager(db: Session, viewer: User | None, owner: User) -> bool:
    if viewer is None or not owner.is_managed:
        return False
    row = manager_row(db, owner.id, viewer.id)
    return row is not None and row.status == "accepted"


def managed_by(db: Session, owner: User) -> list[User]:
    if not owner.is_managed:
        return []
    return db.scalars(
        select(User).join(ListManager, ListManager.manager_id == User.id)
        .where(ListManager.list_user_id == owner.id, ListManager.status == "accepted")
        .order_by(ListManager.created_at)
    ).all()


def managed_lists_of(db: Session, user: User, status_: str = "accepted") -> list[User]:
    return db.scalars(
        select(User).join(ListManager, ListManager.list_user_id == User.id)
        .where(ListManager.manager_id == user.id, ListManager.status == status_)
        .order_by(User.display_name)
    ).all()


def acting_user(
    user: User = Depends(current_user),
    x_act_as: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Dueno de la lista que se esta editando: yo, o una lista que administro (X-Act-As)."""
    if not x_act_as:
        return user
    target = db.scalar(select(User).where(User.username == x_act_as.strip().lower()))
    if target is None or not target.is_managed or not is_manager(db, user, target):
        raise NOT_YOURS
    return target


def get_managed(db: Session, username: str, user: User) -> User:
    target = db.scalar(select(User).where(User.username == username.strip().lower()))
    if target is None or not target.is_managed or not is_manager(db, user, target):
        raise NOT_YOURS
    return target


def _slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "", s)[:18]
    return s or "lista"


def new_username(db: Session, display_name: str) -> str:
    base = _slug(display_name)
    for _ in range(20):
        candidate = f"{base}-{secrets.token_hex(2)}"
        if not usernames.is_reserved(candidate) and db.scalar(select(User.id).where(User.username == candidate)) is None:
            return candidate
    raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "No se pudo generar el usuario de la lista")


# ---------- esquemas ----------

Privacy = Literal["public", "registered", "private"]


class ManagedIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    privacy: Privacy = "private"
    birthday: Optional[date] = None


class ManagedUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    privacy: Optional[Privacy] = None
    birthday: Optional[date] = None
    clear_birthday: bool = False
    sizes_visibility: Optional[Literal["list", "members"]] = None


class ManagedOut(schemas.UserOut):
    privacy: str
    birthday: Optional[date] = None
    sizes_visibility: str
    wishes: int = 0
    managers: list[schemas.UserOut] = []
    pending_requests: int = 0


class InviteIn(BaseModel):
    username: str = Field(min_length=3, max_length=31)


def managed_out(db: Session, u: User) -> ManagedOut:
    from sqlalchemy import func
    return ManagedOut(
        id=u.id, username=u.username, display_name=u.display_name, avatar_filename=u.avatar_filename,
        privacy=u.privacy, birthday=u.birthday, sizes_visibility=u.sizes_visibility,
        wishes=db.scalar(select(func.count()).select_from(Wish)
                         .where(Wish.owner_id == u.id, Wish.status == "active")) or 0,
        managers=[schemas.UserOut.model_validate(m) for m in managed_by(db, u)],
        pending_requests=db.scalar(select(func.count()).select_from(Follow)
                                   .where(Follow.followed_id == u.id, Follow.status == "pending")) or 0,
    )


# ---------- endpoints ----------

@router.get("/managed")
def my_managed(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Listas que administro y las invitaciones pendientes."""
    invites = []
    for lst in managed_lists_of(db, user, "pending"):
        row = manager_row(db, lst.id, user.id)
        by = db.get(User, row.invited_by) if row and row.invited_by else None
        invites.append({"list": schemas.UserOut.model_validate(lst),
                        "invited_by": schemas.UserOut.model_validate(by) if by else None})
    return {"lists": [managed_out(db, u) for u in managed_lists_of(db, user)], "invites": invites}


@router.post("/managed", response_model=ManagedOut, status_code=201)
def create_managed(data: ManagedIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.is_managed:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No se puede")
    if len(managed_lists_of(db, user)) >= MAX_MANAGED_PER_USER:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Pod\u00e9s administrar hasta {MAX_MANAGED_PER_USER} listas")
    u = User(
        username=new_username(db, data.display_name),
        display_name=data.display_name.strip(),
        email=f"lista-{secrets.token_hex(8)}@managed.invalid",
        password_hash=hash_password(secrets.token_urlsafe(32)),
        is_managed=True, notify_email=False,
        account_private=data.privacy == "private", list_public=data.privacy == "public",
        birthday=data.birthday,
    )
    db.add(u)
    db.flush()
    db.add(ListManager(list_user_id=u.id, manager_id=user.id, status="accepted", invited_by=user.id))
    db.commit()
    db.refresh(u)
    return managed_out(db, u)


@router.patch("/managed/{username}", response_model=ManagedOut)
def update_managed(username: str, data: ManagedUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = get_managed(db, username, user)
    if data.display_name is not None:
        u.display_name = data.display_name.strip()
    if data.birthday is not None:
        u.birthday = data.birthday
    if data.clear_birthday:
        u.birthday = None
    if data.sizes_visibility is not None:
        u.sizes_visibility = data.sizes_visibility
    if data.privacy is not None:
        u.account_private = data.privacy == "private"
        u.list_public = data.privacy == "public"
        if data.privacy != "private":
            db.execute(Follow.__table__.update()
                       .where(Follow.followed_id == u.id, Follow.status == "pending").values(status="accepted"))
    db.commit()
    db.refresh(u)
    return managed_out(db, u)


@router.delete("/managed/{username}", status_code=204)
def delete_managed(username: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Borra la lista con todo lo suyo (cualquier administrador)."""
    u = get_managed(db, username, user)
    files = [f for (f,) in db.execute(
        select(WishImage.filename).join(Wish, Wish.id == WishImage.wish_id).where(Wish.owner_id == u.id)).all()]
    files += [f for (f,) in db.execute(
        select(Wish.image_filename).where(Wish.owner_id == u.id, Wish.image_filename.is_not(None))).all()
        if f not in files]
    if u.avatar_filename:
        files.append(u.avatar_filename)
    db.delete(u)
    db.commit()
    for f in files:
        images.delete_image(f)
    return Response(status_code=204)


@router.get("/managed/{username}/reservations")
def managed_reservations(username: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Para administradores: que esta reservado y por quien (la sorpresa es para la persona, no para ellos)."""
    u = get_managed(db, username, user)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    rows = db.execute(
        select(Reservation, User).join(Wish, Wish.id == Reservation.wish_id)
        .join(User, User.id == Reservation.reserver_id)
        .where(Wish.owner_id == u.id, Reservation.status.in_(("active", "gifted")))
    ).all()
    out = []
    for r, who in rows:
        exp = r.expires_at if r.expires_at.tzinfo else r.expires_at.replace(tzinfo=timezone.utc)
        if r.status == "active" and exp <= now:
            continue
        out.append({"wish_id": r.wish_id, "status": r.status, "expires_at": r.expires_at,
                    "reserver": schemas.UserOut.model_validate(who)})
    return out


@router.post("/managed/{username}/managers", status_code=201)
def invite_manager(username: str, data: InviteIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = get_managed(db, username, user)
    name = data.username.strip().lstrip("@").lower()
    other = db.scalar(select(User).where(User.username == name))
    if other is None or other.is_managed or other.suspended_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No encontramos ese usuario")
    row = manager_row(db, u.id, other.id)
    if row is not None:
        return {"status": row.status}
    db.add(ListManager(list_user_id=u.id, manager_id=other.id, status="pending", invited_by=user.id))
    db.commit()
    return {"status": "pending"}


@router.delete("/managed/{username}/managers/{manager}", status_code=204)
def remove_manager(username: str, manager: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Sacar a un administrador (o a uno mismo). No se puede dejar la lista sin ninguno."""
    u = get_managed(db, username, user)
    other = db.scalar(select(User).where(User.username == manager.strip().lower()))
    row = manager_row(db, u.id, other.id) if other else None
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No administra esta lista")
    if row.status == "accepted" and len(managed_by(db, u)) <= 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Sos quien administra esta lista. Si ya no la quer\u00e9s, elimin\u00e1la.")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.post("/managed-invites/{username}/accept", status_code=204)
def accept_invite(username: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = db.scalar(select(User).where(User.username == username.strip().lower()))
    row = manager_row(db, target.id, user.id) if target else None
    if row is None or row.status != "pending":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No hay invitaci\u00f3n")
    row.status = "accepted"
    db.commit()
    return Response(status_code=204)


@router.delete("/managed-invites/{username}", status_code=204)
def reject_invite(username: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = db.scalar(select(User).where(User.username == username.strip().lower()))
    row = manager_row(db, target.id, user.id) if target else None
    if row is not None and row.status == "pending":
        db.delete(row)
        db.commit()
    return Response(status_code=204)


# ---------- talles y medidas ----------

SIZE_KEYS = ["remera", "pantalon", "calzado", "campera", "ropa_interior", "anillo", "otros"]
SIZE_MAX = {"otros": 300}


class SizesIn(BaseModel):
    sizes: dict[str, str] = Field(default_factory=dict)
    visibility: Optional[Literal["list", "members"]] = None


def sizes_of(db: Session, u: User) -> list[dict]:
    rows = {s.key: s for s in db.scalars(select(UserSize).where(UserSize.user_id == u.id)).all()}
    return [{"key": k, "value": rows[k].value, "updated_at": rows[k].updated_at} for k in SIZE_KEYS if k in rows]


def sizes_for_viewer(db: Session, viewer: User | None, owner: User) -> list[dict] | None:
    """Talles que puede ver viewer (ya se sabe que puede ver la lista). None = no mostrar."""
    if owner.sizes_visibility != "list" and viewer is None:
        return None
    return sizes_of(db, owner) or None


@router.get("/me/sizes")
def get_sizes(owner: User = Depends(acting_user), db: Session = Depends(get_db)):
    return {"sizes": sizes_of(db, owner), "visibility": owner.sizes_visibility}


@router.put("/me/sizes")
def put_sizes(data: SizesIn, owner: User = Depends(acting_user), db: Session = Depends(get_db)):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    current = {s.key: s for s in db.scalars(select(UserSize).where(UserSize.user_id == owner.id)).all()}
    for key, value in data.sizes.items():
        if key not in SIZE_KEYS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Talle desconocido: {key}")
        value = (value or "").strip()
        if len(value) > SIZE_MAX.get(key, 60):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Texto demasiado largo")
        row = current.get(key)
        if not value:
            if row is not None:
                db.delete(row)
        elif row is None:
            db.add(UserSize(user_id=owner.id, key=key, value=value, updated_at=now))
        elif row.value != value:
            row.value = value
            row.updated_at = now
    if data.visibility is not None:
        owner.sizes_visibility = data.visibility
    db.commit()
    return {"sizes": sizes_of(db, owner), "visibility": owner.sizes_visibility}
