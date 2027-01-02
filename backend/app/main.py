import hashlib
import hmac
import secrets
import html
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import func, inspect, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import usernames, images, linkpreview, notifications, ogcard, ratelimit, schemas
from .auth import create_token, current_user, hash_password, verify_password
from .db import Base, engine, get_db
from .managed import acting_user, is_manager, managed_by, managed_lists_of, sizes_for_viewer
from .models import WishImage, Follow, Reservation, User, Wish

RESERVATION_DAYS = int(os.getenv("RESERVATION_DAYS", "7"))
HOLDING = ("active", "gifted")  # estados de reserva que bloquean el deseo


# Columnas agregadas despues de la primera version: (tabla, columna, tipo)
NEW_COLUMNS = [
    ("wishes", "image_filename", "VARCHAR(100)"),
    ("users", "avatar_filename", "VARCHAR(100)"),
    ("users", "list_public", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("users", "notify_email", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("reservations", "reminder_sent_at", "TIMESTAMP WITH TIME ZONE"),
    ("users", "email_verified_at", "TIMESTAMP WITH TIME ZONE"),
    ("users", "account_private", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("users", "share_token", "VARCHAR(64)"),
    ("follows", "status", "VARCHAR(10) NOT NULL DEFAULT 'accepted'"),
    ("wishes", "archived_at", "TIMESTAMP WITH TIME ZONE"),
    ("wishes", "position", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "last_login_at", "TIMESTAMP WITH TIME ZONE"),
    ("users", "is_admin", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("users", "suspended_at", "TIMESTAMP WITH TIME ZONE"),
    ("users", "suspended_reason", "VARCHAR(300)"),
    ("users", "totp_secret", "VARCHAR(64)"),
    ("users", "totp_enabled", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("users", "totp_last_step", "INTEGER"),
    ("users", "is_managed", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("users", "birthday", "DATE"),
    ("users", "sizes_visibility", "VARCHAR(10) NOT NULL DEFAULT 'members'"),
]

# Al agregar estas columnas a una base existente, se completan los datos viejos.
# Los usuarios que ya existian antes de la confirmacion de mail quedan como confirmados.
BACKFILL = {
    ("users", "email_verified_at"): "UPDATE users SET email_verified_at = {created_or_now}",
    # el orden manual arranca igual al que se veia antes (prioridad, despues lo mas nuevo)
    ("wishes", "position"): (
        "UPDATE wishes SET position = (SELECT rn FROM (SELECT id, ROW_NUMBER() OVER "
        "(PARTITION BY owner_id ORDER BY priority, created_at DESC, id DESC) AS rn FROM wishes) t "
        "WHERE t.id = wishes.id)"
    ),
}

# columnas que tiene que tener la tabla para poder correr el BACKFILL
BACKFILL_NEEDS = {("wishes", "position"): {"owner_id", "priority", "created_at"}}


def backfill_wish_images() -> None:
    """La foto unica de antes pasa a ser la primera de la galeria (idempotente)."""
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO wish_images (wish_id, filename, position, created_at) "
            "SELECT w.id, w.image_filename, 0, CURRENT_TIMESTAMP FROM wishes w "
            "WHERE w.image_filename IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM wish_images i WHERE i.wish_id = w.id)"
        ))

PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,30}$")


def ensure_columns() -> None:
    """Agrega columnas nuevas a tablas existentes (create_all no lo hace)."""
    insp = inspect(engine)
    for table, column, coltype in NEW_COLUMNS:
        if not insp.has_table(table):
            continue
        cols = {c["name"] for c in insp.get_columns(table)}
        if column not in cols:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}"))
                if (table, column) in BACKFILL:
                    source = "created_at" if "created_at" in cols else "CURRENT_TIMESTAMP"
                    needs = BACKFILL_NEEDS.get((table, column), set())
                    if needs <= cols:
                        conn.execute(text(BACKFILL[(table, column)].format(created_or_now=source)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    # MVP: crea las tablas si no existen. Para cambios de esquema, pasar a Alembic.
    Base.metadata.create_all(bind=engine)
    ensure_columns()
    backfill_wish_images()
    images.ensure_upload_dir()
    stop_scheduler = notifications.start_scheduler()
    yield
    stop_scheduler.set()


app = FastAPI(title="Concedido API", lifespan=lifespan)


from .groups import router as groups_router  # noqa: E402
from .admin import router as admin_router  # noqa: E402
from .managed import router as managed_router  # noqa: E402

app.include_router(groups_router)
app.include_router(admin_router)
app.include_router(managed_router)


# ---------- helpers ----------

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def holding_reservations(db: Session, wish_ids: list[int]) -> dict[int, Reservation]:
    """Reservas vigentes por deseo. Marca como expired las vencidas."""
    if not wish_ids:
        return {}
    rows = db.scalars(
        select(Reservation).where(Reservation.wish_id.in_(wish_ids), Reservation.status.in_(HOLDING))
    ).all()
    result: dict[int, Reservation] = {}
    changed = False
    for r in rows:
        if r.status == "active" and as_utc(r.expires_at) <= now_utc():
            r.status = "expired"
            changed = True
            continue
        result[r.wish_id] = r
    if changed:
        db.commit()
    return result


SUSPENDED = "Esta cuenta est\u00e1 suspendida."


def get_user_by_username(db: Session, username: str) -> User:
    user = db.scalar(select(User).where(User.username == username.lower()))
    if user is None or user.suspended_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    return user


# ---------- privacidad ----------

PRIVATE_LIST = "Esta lista es privada. Ped\u00ed seguir a la persona o que te pase su link."


def valid_share_key(owner: User, k: str | None) -> bool:
    return bool(k and owner.share_token and hmac.compare_digest(k.encode(), owner.share_token.encode()))


def follow_row(db: Session, follower_id: int, followed_id: int) -> Follow | None:
    return db.get(Follow, (follower_id, followed_id))


def can_view(db: Session, viewer: User | None, owner: User, k: str | None = None) -> bool:
    """Quien puede ver los deseos de owner."""
    if viewer is not None and viewer.id == owner.id:
        return True
    if owner.suspended_at is not None:
        return False
    if is_manager(db, viewer, owner):
        return True
    if owner.account_private:
        if valid_share_key(owner, k):
            return True
        if viewer is None:
            return False
        f = follow_row(db, viewer.id, owner.id)
        return f is not None and f.status == "accepted"
    if owner.list_public:
        return True
    return viewer is not None


def require_view(db: Session, viewer: User | None, owner: User, k: str | None = None) -> None:
    if not can_view(db, viewer, owner, k):
        raise HTTPException(status.HTTP_403_FORBIDDEN, PRIVATE_LIST)


def ensure_share_token(db: Session, user: User) -> str:
    if not user.share_token:
        user.share_token = secrets.token_urlsafe(16)
        db.commit()
    return user.share_token


def get_own_wish(db: Session, wish_id: int, user: User, statuses: tuple[str, ...] = ("active",)) -> Wish:
    wish = db.get(Wish, wish_id)
    if wish is None or wish.owner_id != user.id or wish.status not in statuses:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deseo no encontrado")
    return wish


def get_others_wish(db: Session, wish_id: int, user: User, lock: bool = False) -> Wish:
    stmt = select(Wish).where(Wish.id == wish_id)
    if lock:
        stmt = stmt.with_for_update()
    wish = db.scalar(stmt)
    if wish is None or wish.status != "active":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deseo no encontrado")
    if wish.owner_id == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No podes reservar tus propios deseos")
    require_view(db, user, wish.owner)
    return wish


def my_reservation(db: Session, wish_id: int, user: User) -> Reservation:
    res = holding_reservations(db, [wish_id]).get(wish_id)
    if res is None or res.reserver_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No tenes una reserva vigente sobre este deseo")
    return res


# ---------- health ----------

@app.get("/health")
def health():
    return {"status": "ok"}


# ---------- auth ----------

USERNAME_TAKEN = "Ese usuario ya est\u00e1 tomado. Prob\u00e1 con otro."
USERNAME_RESERVED = "Ese usuario no est\u00e1 disponible. Prob\u00e1 con otro."
EMAIL_TAKEN = ("No pudimos crear la cuenta con ese mail. Si ya ten\u00e9s una, entr\u00e1 "
               "o recuper\u00e1 tu contrase\u00f1a.")


@app.get("/auth/check-username", response_model=schemas.UsernameCheckOut)
def check_username(username: str, request: Request, db: Session = Depends(get_db)):
    ratelimit.check_username_lookup(ratelimit.client_ip(request))
    u = username.strip().lstrip("@").lower()
    if not re.fullmatch(schemas.USERNAME_RE, u):
        return {"available": False, "detail": "De 3 a 30 caracteres: letras min\u00fasculas, n\u00fameros, punto, guion o guion bajo."}
    if usernames.is_reserved(u):
        return {"available": False, "detail": USERNAME_RESERVED}
    if db.scalar(select(User.id).where(User.username == u)) is not None:
        return {"available": False, "detail": USERNAME_TAKEN}
    return {"available": True, "detail": f"@{u} est\u00e1 disponible"}


@app.post("/auth/register", response_model=schemas.TokenOut, status_code=201)
def register(data: schemas.RegisterIn, request: Request, db: Session = Depends(get_db)):
    ratelimit.check_and_record_registration(ratelimit.client_ip(request))
    if usernames.is_reserved(data.username):
        raise HTTPException(status.HTTP_409_CONFLICT, USERNAME_RESERVED)
    if db.scalar(select(User.id).where(User.username == data.username)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, USERNAME_TAKEN)
    existing = db.scalar(select(User).where(User.email == data.email.lower()))
    if existing is not None:
        if ratelimit.allow_email_taken_notice(existing.email):
            base = None if notifications.PUBLIC_BASE_URL else base_url(request)
            notifications.send_email_taken_notice(existing, base=base)
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN)
    user = User(
        username=data.username.lower(),
        display_name=data.display_name.strip(),
        email=data.email.lower(),
        password_hash=hash_password(data.password),
        list_public=data.list_public if data.privacy is None else data.privacy == "public",
        account_private=data.privacy == "private",
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, USERNAME_TAKEN)
    total = db.scalar(select(func.count()).select_from(User)) or 0
    notifications.notify_admins_signup(user, total)
    base = None if notifications.PUBLIC_BASE_URL else base_url(request)
    notifications.send_verification_email(user, notifications.create_verification_token(db, user), base=base)
    return schemas.TokenOut(access_token=create_token(user.id))


@app.post("/auth/verify-email")
def verify_email(data: schemas.VerifyIn, db: Session = Depends(get_db)):
    """Sin sesion: el link del mail se puede abrir en cualquier dispositivo."""
    user = notifications.consume_verification_token(db, data.token.strip())
    if user is None:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El link no es v\u00e1lido o ya venci\u00f3. Ped\u00ed uno nuevo desde la app.")
    if user.email_verified_at is None:
        user.email_verified_at = notifications.now_utc()
    db.commit()
    return {"detail": "Mail confirmado", "username": user.username}


@app.post("/me/resend-verification", status_code=202)
def resend_verification(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.email_verified_at is not None:
        return {"detail": "Tu mail ya est\u00e1 confirmado"}
    ratelimit.check_resend_verification(user.id)
    base = None if notifications.PUBLIC_BASE_URL else base_url(request)
    notifications.send_verification_email(user, notifications.create_verification_token(db, user), base=base)
    return {"detail": f"Te mandamos otro mail a {user.email}"}


# Hash de relleno: si el usuario no existe se verifica igual contra esto,
# asi la respuesta tarda lo mismo y no se puede saber que usuarios existen.
_DUMMY_HASH = hash_password("clave-de-relleno-no-usar")


@app.post("/auth/login", response_model=schemas.TokenOut)
def login(data: schemas.LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    username = data.username.strip().lower()[:64]
    ratelimit.check_login_allowed(ip, username)
    user = db.scalar(select(User).where(User.username == username))
    ok = verify_password(data.password, user.password_hash if user else _DUMMY_HASH) and user is not None \
        and not user.is_managed
    if not ok:
        ratelimit.record_login_failure(ip, username)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Usuario o clave incorrectos")
    ratelimit.record_login_success(ip, username)
    if user.suspended_at is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SUSPENDED)
    user.last_login_at = now_utc()
    db.commit()
    return schemas.TokenOut(access_token=create_token(user.id))


FORGOT_MESSAGE = (
    "Si hay una cuenta con ese mail, te mandamos un link para elegir una nueva contrase\u00f1a. "
    "Revis\u00e1 tambi\u00e9n la carpeta de spam."
)


@app.post("/auth/forgot", status_code=202)
def forgot_password(data: schemas.ForgotIn, request: Request, db: Session = Depends(get_db)):
    """Siempre responde lo mismo, exista o no el mail (no revela que cuentas hay)."""
    email = data.email.strip().lower()
    if not ratelimit.check_forgot(ratelimit.client_ip(request), email):
        return {"detail": FORGOT_MESSAGE}
    user = db.scalar(select(User).where(User.email == email))
    if user is not None and not user.is_managed:
        token = notifications.create_reset_token(db, user)
        notifications.send_reset_email(user, token, base=None if notifications.PUBLIC_BASE_URL else base_url(request))
    return {"detail": FORGOT_MESSAGE}


@app.post("/auth/reset", response_model=schemas.TokenOut)
def reset_password(data: schemas.ResetIn, db: Session = Depends(get_db)):
    user = notifications.consume_reset_token(db, data.token.strip())
    if user is None:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El link no es v\u00e1lido o ya venci\u00f3. Ped\u00ed uno nuevo.")
    user.password_hash = hash_password(data.password)
    db.commit()
    return schemas.TokenOut(access_token=create_token(user.id))


@app.get("/me", response_model=schemas.MeOut)
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return with_counts(db, user)


def with_counts(db: Session, user: User) -> User:
    user.pending_requests = db.scalar(
        select(func.count()).select_from(Follow)
        .where(Follow.followed_id == user.id, Follow.status == "pending")
    ) or 0
    return user


@app.patch("/me", response_model=schemas.MeOut)
def update_me(data: schemas.MeUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    privacy = changes.pop("privacy", None)
    if changes.pop("clear_birthday", False):
        user.birthday = None
    if "display_name" in changes:
        changes["display_name"] = changes["display_name"].strip()
    for key, value in changes.items():
        setattr(user, key, value)
    if privacy is not None:
        user.account_private = privacy == "private"
        user.list_public = privacy == "public"
        if privacy != "private":
            # al abrir la cuenta, las solicitudes pendientes quedan aceptadas
            db.execute(
                Follow.__table__.update()
                .where(Follow.followed_id == user.id, Follow.status == "pending")
                .values(status="accepted")
            )
    db.commit()
    db.refresh(user)
    return with_counts(db, user)


@app.get("/me/share-link", response_model=schemas.ShareLinkOut)
def my_share_link(request: Request, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    url = f"{base_url(request)}/l/{user.username}"
    if user.account_private:
        return {"url": f"{base_url(request)}/s/{ensure_share_token(db, user)}", "secret": True}
    return {"url": url, "secret": False}


@app.post("/me/share-link/rotate", response_model=schemas.ShareLinkOut)
def rotate_share_link(request: Request, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    """Link secreto nuevo: el anterior deja de funcionar (los seguidores siguen viendo)."""
    user.share_token = secrets.token_urlsafe(16)
    db.commit()
    return my_share_link(request, user, db)


@app.get("/me/follow-requests", response_model=list[schemas.UserOut])
def follow_requests(user: User = Depends(acting_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(User).join(Follow, Follow.follower_id == User.id)
        .where(Follow.followed_id == user.id, Follow.status == "pending")
        .order_by(Follow.created_at.desc())
    ).all()


@app.post("/me/follow-requests/{username}/accept", status_code=204)
def accept_request(username: str, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    other = get_user_by_username(db, username)
    f = follow_row(db, other.id, user.id)
    if f is None or f.status != "pending":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No hay solicitud de esa persona")
    f.status = "accepted"
    db.commit()
    return Response(status_code=204)


@app.delete("/me/follow-requests/{username}", status_code=204)
def reject_request(username: str, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    other = get_user_by_username(db, username)
    f = follow_row(db, other.id, user.id)
    if f is not None and f.status == "pending":
        db.delete(f)
        db.commit()
    return Response(status_code=204)


@app.get("/me/followers", response_model=list[schemas.UserOut])
def my_followers(user: User = Depends(acting_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(User).join(Follow, Follow.follower_id == User.id)
        .where(Follow.followed_id == user.id, Follow.status == "accepted")
        .order_by(User.display_name)
    ).all()


@app.delete("/me/followers/{username}", status_code=204)
def remove_follower(username: str, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    """Sacar a alguien de mis seguidores (en una cuenta privada deja de ver la lista)."""
    other = get_user_by_username(db, username)
    f = follow_row(db, other.id, user.id)
    if f is not None:
        db.delete(f)
        db.commit()
    return Response(status_code=204)


@app.post("/me/avatar", response_model=schemas.UserOut)
async def upload_avatar(
    file: UploadFile = File(...),
    user: User = Depends(acting_user),
    db: Session = Depends(get_db),
):
    data = await images.read_limited(file)
    content = images.process_image(data, square=images.AVATAR_SIDE)
    new_name = images.save_image(content)
    old_name = user.avatar_filename
    user.avatar_filename = new_name
    db.commit()
    db.refresh(user)
    images.delete_image(old_name)
    return user


@app.delete("/me/avatar", status_code=204)
def delete_avatar(user: User = Depends(acting_user), db: Session = Depends(get_db)):
    old_name = user.avatar_filename
    user.avatar_filename = None
    db.commit()
    images.delete_image(old_name)
    return Response(status_code=204)


# ---------- mi lista ----------

MAX_IMAGES = 6
WISH_ORDER = (Wish.position, Wish.created_at.desc(), Wish.id.desc())


def sync_cover(wish: Wish) -> None:
    """La portada (image_filename) es siempre la primera foto."""
    for i, img in enumerate(wish.images):
        img.position = i
    wish.image_filename = wish.images[0].filename if wish.images else None


def add_wish_image(db: Session, wish: Wish, content: bytes, as_cover: bool = False) -> None:
    if len(wish.images) >= MAX_IMAGES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Hasta {MAX_IMAGES} fotos por deseo")
    img = WishImage(filename=images.save_image(content))
    if as_cover:
        wish.images.insert(0, img)
    else:
        wish.images.append(img)
    sync_cover(wish)
    db.commit()
    db.refresh(wish)


def drop_reservations(db: Session, wish: Wish, request: Request) -> None:
    """El duenio saca un deseo: se liberan las reservas sin comprar y se avisa a quien reservo."""
    rows = db.scalars(
        select(Reservation).where(Reservation.wish_id == wish.id, Reservation.status.in_(HOLDING))
    ).all()
    base = None if notifications.PUBLIC_BASE_URL else base_url(request)
    for r in rows:
        if r.status == "active" and as_utc(r.expires_at) <= now_utc():
            r.status = "expired"
            continue
        reserver = db.get(User, r.reserver_id)
        bought = r.status == "gifted"
        if not bought:
            r.status = "released"
        if reserver is not None:
            notifications.send_wish_removed_notice(reserver, wish.owner, wish.title, bought, base=base)


@app.get("/wishes/mine", response_model=list[schemas.WishOwnOut])
def my_wishes(user: User = Depends(acting_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(Wish).where(Wish.owner_id == user.id, Wish.status == "active").order_by(*WISH_ORDER)
    ).all()


@app.get("/wishes/archived", response_model=list[schemas.WishOwnOut])
def my_archived(user: User = Depends(acting_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(Wish).where(Wish.owner_id == user.id, Wish.status == "archived")
        .order_by(Wish.archived_at.desc())
    ).all()


@app.post("/wishes", response_model=schemas.WishOwnOut, status_code=201)
def create_wish(data: schemas.WishIn, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    top = db.scalar(select(func.min(Wish.position)).where(Wish.owner_id == user.id, Wish.status == "active"))
    wish = Wish(owner_id=user.id, position=(top - 1) if top is not None else 0, **data.model_dump())
    db.add(wish)
    db.commit()
    db.refresh(wish)
    return wish


@app.put("/wishes/order", status_code=204)
def reorder_wishes(data: schemas.WishOrderIn, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    """Recibe los ids de mi lista en el orden nuevo."""
    mine = {w.id: w for w in db.scalars(
        select(Wish).where(Wish.owner_id == user.id, Wish.status == "active")
    ).all()}
    if len(set(data.ids)) != len(data.ids) or not set(data.ids) <= set(mine):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "La lista cambio, recarga la pagina")
    # los que no vinieron (cargados en otra pestania) quedan al final, en su orden
    rest = [w.id for w in sorted(mine.values(), key=lambda w: (w.position, -w.id)) if w.id not in set(data.ids)]
    for i, wid in enumerate(list(data.ids) + rest):
        mine[wid].position = i
    db.commit()
    return Response(status_code=204)


@app.patch("/wishes/{wish_id}", response_model=schemas.WishOwnOut)
def update_wish(
    wish_id: int, data: schemas.WishUpdate, user: User = Depends(acting_user), db: Session = Depends(get_db)
):
    wish = get_own_wish(db, wish_id, user)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(wish, key, value)
    db.commit()
    db.refresh(wish)
    return wish


@app.post("/wishes/{wish_id}/archive", status_code=204)
def archive_wish(wish_id: int, request: Request, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    """Ya no lo quiero: sale de la lista (se puede devolver) y se libera la reserva."""
    wish = get_own_wish(db, wish_id, user)
    if wish.status != "active":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ese deseo no est\u00e1 en tu lista")
    drop_reservations(db, wish, request)
    wish.status = "archived"
    wish.archived_at = now_utc()
    db.commit()
    return Response(status_code=204)


@app.post("/wishes/{wish_id}/restore", response_model=schemas.WishOwnOut)
def restore_wish(wish_id: int, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    wish = get_own_wish(db, wish_id, user, ("archived",))
    if wish.status != "archived":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ese deseo no est\u00e1 archivado")
    top = db.scalar(select(func.min(Wish.position)).where(Wish.owner_id == user.id, Wish.status == "active"))
    wish.status = "active"
    wish.archived_at = None
    wish.position = (top - 1) if top is not None else 0
    db.commit()
    db.refresh(wish)
    return wish


@app.delete("/wishes/{wish_id}", status_code=204)
def delete_wish(wish_id: int, request: Request, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    wish = get_own_wish(db, wish_id, user, ("active", "archived"))
    if wish.status == "active":
        drop_reservations(db, wish, request)
    files = [img.filename for img in wish.images]
    if wish.image_filename and wish.image_filename not in files:
        files.append(wish.image_filename)
    db.delete(wish)
    db.commit()
    for f in files:
        images.delete_image(f)
    return Response(status_code=204)


@app.post("/wishes/{wish_id}/images", response_model=schemas.WishOwnOut, status_code=201)
async def add_image(
    wish_id: int,
    file: UploadFile = File(...),
    user: User = Depends(acting_user),
    db: Session = Depends(get_db),
):
    """Suma una foto al final (la primera de un deseo queda de portada)."""
    wish = get_own_wish(db, wish_id, user)
    if len(wish.images) >= MAX_IMAGES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Hasta {MAX_IMAGES} fotos por deseo")
    content = images.process_image(await images.read_limited(file))
    add_wish_image(db, wish, content)
    return wish


@app.delete("/wishes/{wish_id}/images/{image_id}", response_model=schemas.WishOwnOut)
def remove_image(wish_id: int, image_id: int, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    wish = get_own_wish(db, wish_id, user)
    img = next((i for i in wish.images if i.id == image_id), None)
    if img is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    wish.images.remove(img)
    sync_cover(wish)
    db.commit()
    db.refresh(wish)
    images.delete_image(img.filename)
    return wish


@app.post("/wishes/{wish_id}/images/{image_id}/cover", response_model=schemas.WishOwnOut)
def set_cover(wish_id: int, image_id: int, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    wish = get_own_wish(db, wish_id, user)
    img = next((i for i in wish.images if i.id == image_id), None)
    if img is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    wish.images.remove(img)
    wish.images.insert(0, img)
    sync_cover(wish)
    db.commit()
    db.refresh(wish)
    return wish


# Compatibilidad: subir "la foto" reemplaza la portada
@app.post("/wishes/{wish_id}/image", response_model=schemas.WishOwnOut)
async def upload_wish_image(
    wish_id: int,
    file: UploadFile = File(...),
    user: User = Depends(acting_user),
    db: Session = Depends(get_db),
):
    wish = get_own_wish(db, wish_id, user)
    content = images.process_image(await images.read_limited(file))
    old = wish.images[0] if wish.images else None
    if old is not None:
        wish.images.remove(old)
    add_wish_image(db, wish, content, as_cover=True)
    if old is not None:
        images.delete_image(old.filename)
    return wish


@app.delete("/wishes/{wish_id}/image", status_code=204)
def delete_wish_image(wish_id: int, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    """Compatibilidad: borra la portada (la siguiente foto pasa a serlo)."""
    wish = get_own_wish(db, wish_id, user)
    if wish.images:
        img = wish.images[0]
        wish.images.remove(img)
        sync_cover(wish)
        db.commit()
        images.delete_image(img.filename)
    return Response(status_code=204)


@app.get("/uploads/{filename}")
def get_upload(filename: str):
    # Sin autenticacion: los <img> no mandan el token. Los nombres son aleatorios (128 bits).
    path = images.path_for(filename)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Imagen no encontrada")
    return FileResponse(
        path,
        media_type="image/webp",
        headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"},
    )


@app.post("/wishes/{wish_id}/received", status_code=204)
def mark_received(wish_id: int, user: User = Depends(acting_user), db: Session = Depends(get_db)):
    """El que recibe lo saca de su lista (queda en historial)."""
    wish = get_own_wish(db, wish_id, user)
    wish.status = "received"
    wish.received_at = now_utc()
    db.commit()
    return Response(status_code=204)


# ---------- usuarios y seguimiento ----------

@app.get("/users/search", response_model=list[schemas.UserSearchOut])
def search_users(q: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = q.strip().lstrip("@").lower()
    if len(q) < 2:
        return []
    like = f"%{q}%"
    users = db.scalars(
        select(User)
        .where(User.id != user.id, User.account_private.is_(False), User.suspended_at.is_(None),
               User.is_managed.is_(False),
               or_(User.username.ilike(like), User.display_name.ilike(like)))
        .order_by(User.username)
        .limit(50)
    ).all()
    ids = [u.id for u in users]
    followed = set(db.scalars(
        select(Follow.followed_id).where(Follow.follower_id == user.id, Follow.status == "accepted")
    ).all())
    follows_me = set(db.scalars(
        select(Follow.follower_id).where(Follow.followed_id == user.id, Follow.status == "accepted",
                                         Follow.follower_id.in_(ids))
    ).all()) if ids else set()
    mutual: dict[int, int] = {}
    if ids and followed:
        rows = db.execute(
            select(Follow.followed_id, func.count())
            .where(Follow.followed_id.in_(ids), Follow.follower_id.in_(followed), Follow.status == "accepted")
            .group_by(Follow.followed_id)
        ).all()
        mutual = {fid: n for fid, n in rows}
    out = [
        schemas.UserSearchOut(
            id=u.id, username=u.username, display_name=u.display_name,
            avatar_filename=u.avatar_filename, following=u.id in followed,
            follows_me=u.id in follows_me, mutual=mutual.get(u.id, 0),
        )
        for u in users
    ]
    # primero el usuario exacto, despues los mas conectados conmigo
    out.sort(key=lambda r: (r.username != q, not r.following, not r.follows_me, -r.mutual, r.username))
    return out[:20]


@app.get("/following", response_model=list[schemas.UserOut])
def following(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(User)
        .join(Follow, Follow.followed_id == User.id)
        .where(Follow.follower_id == user.id, Follow.status == "accepted")
        .order_by(User.display_name)
    ).all()


@app.post("/users/{username}/follow", response_model=schemas.FollowOut)
def follow(
    username: str,
    data: schemas.FollowIn | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Cuenta abierta: sigue directo. Privada: queda pendiente, salvo con el link secreto (k)."""
    target = get_user_by_username(db, username)
    if target.id == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No podes seguirte a vos mismo")
    wanted = "accepted"
    if target.account_private and not valid_share_key(target, data.k if data else None):
        wanted = "pending"
    f = follow_row(db, user.id, target.id)
    if f is None:
        f = Follow(follower_id=user.id, followed_id=target.id, status=wanted)
        db.add(f)
    elif f.status == "pending" and wanted == "accepted":
        f.status = "accepted"
    db.commit()
    return {"status": f.status}


@app.delete("/users/{username}/follow", status_code=204)
def unfollow(username: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = get_user_by_username(db, username)
    f = db.get(Follow, (user.id, target.id))
    if f is not None:
        db.delete(f)
        db.commit()
    return Response(status_code=204)


@app.get("/users/{username}", response_model=schemas.ProfileOut)
def get_user(username: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = get_user_by_username(db, username)
    mine = follow_row(db, user.id, target.id)
    theirs = follow_row(db, target.id, user.id)
    visible = can_view(db, user, target)
    return schemas.ProfileOut(
        id=target.id, username=target.username, display_name=target.display_name,
        avatar_filename=target.avatar_filename,
        private=target.account_private,
        can_view=visible,
        follow_status=mine.status if mine else None,
        follows_me=theirs is not None and theirs.status == "accepted",
        is_managed=target.is_managed,
        managed_by=managed_by(db, target),
        i_manage=is_manager(db, user, target),
        managed_lists=[m for m in managed_lists_of(db, target) if can_view(db, user, m)],
        birthday=target.birthday if visible else None,
        sizes=sizes_for_viewer(db, user, target) if visible else None,
    )


@app.get("/users/{username}/wishes", response_model=list[schemas.WishPublicOut])
def user_wishes(username: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = get_user_by_username(db, username)
    if target.id == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Para tu lista usa /wishes/mine")
    require_view(db, user, target)
    wishes = db.scalars(
        select(Wish)
        .where(Wish.owner_id == target.id, Wish.status == "active")
        .order_by(*WISH_ORDER)
    ).all()
    reservations = holding_reservations(db, [w.id for w in wishes])
    out = []
    for w in wishes:
        r = reservations.get(w.id)
        if r is None:
            availability, until = "available", None
        elif r.reserver_id == user.id:
            availability = "gifted_by_me" if r.status == "gifted" else "reserved_by_me"
            until = r.expires_at if r.status == "active" else None
        else:
            availability, until = "reserved", None
        out.append(schemas.WishPublicOut(
            id=w.id, title=w.title, description=w.description, url=w.url,
            price_estimate=w.price_estimate, priority=w.priority, created_at=w.created_at,
            image_filename=w.image_filename, images=w.images,
            availability=availability, reserved_until=until,
        ))
    return out


# ---------- reservas ----------

@app.post("/wishes/{wish_id}/reserve", response_model=schemas.MyReservationOut, status_code=201)
def reserve(
    wish_id: int,
    data: schemas.ReserveIn | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    wish = get_others_wish(db, wish_id, user, lock=True)
    if holding_reservations(db, [wish.id]).get(wish.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ese deseo ya esta reservado")
    days = (data.days if data and data.days else RESERVATION_DAYS)
    res = Reservation(wish_id=wish.id, reserver_id=user.id, status="active",
                      expires_at=now_utc() + timedelta(days=days))
    db.add(res)
    db.commit()
    db.refresh(res)
    return schemas.MyReservationOut(
        reservation_id=res.id, status="active", expires_at=res.expires_at,
        wish=wish, owner=wish.owner,
    )


@app.delete("/wishes/{wish_id}/reserve", status_code=204)
def release(wish_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    res = my_reservation(db, wish_id, user)
    res.status = "released"
    db.commit()
    return Response(status_code=204)


@app.post("/wishes/{wish_id}/gifted", status_code=204)
def mark_gifted(wish_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """El que reservo ya lo compro/regalo: la reserva deja de vencer."""
    res = my_reservation(db, wish_id, user)
    res.status = "gifted"
    db.commit()
    return Response(status_code=204)


@app.get("/reservations/mine", response_model=list[schemas.MyReservationOut])
def my_reservations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Reservation)
        .join(Wish, Wish.id == Reservation.wish_id)
        .where(
            Reservation.reserver_id == user.id, Reservation.status.in_(HOLDING),
            or_(Wish.status == "active", (Wish.status == "archived") & (Reservation.status == "gifted")),
        )
        .order_by(Reservation.expires_at)
    ).all()
    valid = holding_reservations(db, [r.wish_id for r in rows])
    return [
        schemas.MyReservationOut(
            reservation_id=r.id, status=r.status, expires_at=r.expires_at,
            wish_removed=r.wish.status == "archived",
            wish=r.wish, owner=r.wish.owner,
        )
        for r in rows
        if r.wish_id in valid and valid[r.wish_id].id == r.id
    ]


# ---------- autocompletar desde link ----------

_rate: dict[int, list[float]] = {}


def rate_limit(user_id: int, limit: int = 30, window: float = 60.0) -> None:
    now = time.monotonic()
    recent = [t for t in _rate.get(user_id, []) if now - t < window]
    if len(recent) >= limit:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Demasiados pedidos, espera un minuto")
    recent.append(now)
    _rate[user_id] = recent


@app.post("/link-preview", response_model=schemas.LinkPreviewOut)
async def link_preview(data: schemas.LinkIn, user: User = Depends(current_user)):
    rate_limit(user.id)
    try:
        return await linkpreview.preview(data.url)
    except linkpreview.FetchError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e))


@app.post("/wishes/{wish_id}/image-from-url", response_model=schemas.WishOwnOut)
async def wish_image_from_url(
    wish_id: int, data: schemas.LinkIn, user: User = Depends(acting_user), db: Session = Depends(get_db)
):
    wish = get_own_wish(db, wish_id, user)
    rate_limit(user.id)
    try:
        raw = await linkpreview.fetch_image(data.url, images.MAX_UPLOAD_BYTES)
    except linkpreview.FetchError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e))
    content = images.process_image(raw)
    add_wish_image(db, wish, content, as_cover=True)
    return wish


# ---------- lista publica y vista previa para compartir ----------

def public_user(db: Session, username: str, k: str | None = None) -> User:
    """Lista que se puede ver sin cuenta: publica, o privada con el link secreto."""
    username = username.lower()
    user = db.scalar(select(User).where(User.username == username)) if USERNAME_RE.match(username) else None
    if user is None or not can_view(db, None, user, k):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lista no encontrada o privada")
    return user


def active_wishes(db: Session, user: User) -> list[Wish]:
    return db.scalars(
        select(Wish).where(Wish.owner_id == user.id, Wish.status == "active").order_by(*WISH_ORDER)
    ).all()


def base_url(request: Request) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    if proto not in ("http", "https"):
        proto = "https"
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "localhost"
    host = host.split(",")[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", host):
        host = "localhost"
    return f"{proto}://{host}"


@app.get("/public/users/{username}", response_model=schemas.PublicListOut)
def public_list(username: str, k: str | None = None, db: Session = Depends(get_db)):
    user = public_user(db, username, k)
    wishes = active_wishes(db, user)
    reserved = holding_reservations(db, [w.id for w in wishes])
    return schemas.PublicListOut(
        user=user,
        managed_by=managed_by(db, user),
        birthday=user.birthday,
        sizes=sizes_for_viewer(db, None, user),
        wishes=[
            schemas.PublicWishOut(
                id=w.id, title=w.title, description=w.description, url=w.url,
                price_estimate=w.price_estimate, priority=w.priority, created_at=w.created_at,
                image_filename=w.image_filename, images=w.images, reserved=w.id in reserved,
            )
            for w in wishes
        ],
    )


def _card_version(user: User, wishes: list[Wish]) -> str:
    key = "|".join([user.display_name, user.avatar_filename or "", str(len(wishes))]
                   + [w.image_filename or "" for w in wishes[:4]])
    return hashlib.sha256(key.encode()).hexdigest()[:12]


@app.get("/share/{username}/og.jpg")
def share_image(username: str, k: str | None = None, db: Session = Depends(get_db)):
    user = public_user(db, username, k)
    wishes = active_wishes(db, user)
    content = ogcard.render(user, len(wishes), [w.image_filename for w in wishes if w.image_filename])
    return Response(content, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=600"})


SHARE_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Concedido">
<meta property="og:locale" content="es_AR">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
{image_tags}
<meta name="twitter:card" content="{card}">
</head>
<body>
<p><a href="{spa}">Abrir {title}</a></p>
<script>location.replace({spa_js});</script>
</body>
</html>
"""


def db_session_of(obj) -> Session:
    from sqlalchemy.orm import object_session
    return object_session(obj)


def render_share(user: User, base: str, k: str | None = None) -> HTMLResponse:
    """Pagina con Open Graph (WhatsApp) que salta a la web. Con k es la del link secreto."""
    wishes = active_wishes(db_session_of(user), user)
    name = user.display_name.strip()
    n = len(wishes)
    count = "1 deseo" if n == 1 else f"{n} deseos"
    title = f"Lista de deseos de {name}"
    desc = f"{count}. Mir\u00e1 qu\u00e9 le gustar\u00eda y reserv\u00e1 un regalo sin repetir."
    v = _card_version(user, wishes)
    if k:
        image = f"{base}/api/share-secret/{k}/og.jpg?v={v}"
        canonical = f"{base}/s/{k}"
        spa = f"/#/s/{k}"
    else:
        image = f"{base}/api/share/{user.username}/og.jpg?v={v}"
        canonical = f"{base}/l/{user.username}"
        spa = f"/#/l/{user.username}"
    image_tags = "\n".join([
        f'<meta property="og:image" content="{html.escape(image)}">',
        '<meta property="og:image:type" content="image/jpeg">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        f'<meta property="og:image:alt" content="{html.escape(title)}">',
    ])
    page = SHARE_TEMPLATE.format(
        title=html.escape(title), desc=html.escape(desc), url=html.escape(canonical),
        image_tags=image_tags, card="summary_large_image", spa=html.escape(spa), spa_js=f'"{spa}"',
    )
    headers = {"Cache-Control": "no-cache"}
    if k:
        headers["X-Robots-Tag"] = "noindex, nofollow"
    return HTMLResponse(page, headers=headers)


def share_not_found(base: str, spa: str) -> HTMLResponse:
    page = SHARE_TEMPLATE.format(
        title="Concedido", desc="Tu deseo, mi regalo. Listas de deseos para regalar sin repetir.", url=html.escape(base + "/"),
        image_tags="", card="summary", spa=html.escape(spa), spa_js=f'"{spa}"',
    )
    return HTMLResponse(page, status_code=404)


SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def user_by_secret(db: Session, token: str) -> User:
    """Dueno de un link secreto (solo cuentas privadas; las abiertas usan /l/usuario)."""
    user = db.scalar(select(User).where(User.share_token == token)) if SECRET_RE.match(token) else None
    if user is None or not user.account_private or not valid_share_key(user, token):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lista no encontrada o privada")
    return user


@app.get("/share/{username}", response_class=HTMLResponse)
def share_page(username: str, request: Request, k: str | None = None, db: Session = Depends(get_db)):
    base = base_url(request)
    if k is not None and not SECRET_RE.match(k):
        k = None
    try:
        user = public_user(db, username, k)
    except HTTPException:
        # La web muestra "no existe o es privada" (o la lista, si quien entra tiene cuenta)
        name = username.lower()
        return share_not_found(base, f"/#/l/{name}" if USERNAME_RE.match(name) else "/")
    # links viejos /l/usuario?k=... siguen andando y pasan al formato nuevo
    return render_share(user, base, k if user.account_private else None)


@app.get("/share-secret/{token}", response_class=HTMLResponse)
def share_secret_page(token: str, request: Request, db: Session = Depends(get_db)):
    base = base_url(request)
    try:
        user = user_by_secret(db, token)
    except HTTPException:
        return share_not_found(base, "/#/s/invalido")
    return render_share(user, base, token)


@app.get("/share-secret/{token}/og.jpg")
def share_secret_image(token: str, db: Session = Depends(get_db)):
    user = user_by_secret(db, token)
    wishes = active_wishes(db, user)
    content = ogcard.render(user, len(wishes), [w.image_filename for w in wishes if w.image_filename])
    return Response(content, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})


@app.get("/public/s/{token}", response_model=schemas.PublicListOut)
def public_list_secret(token: str, db: Session = Depends(get_db)):
    user = user_by_secret(db, token)
    return public_list(user.username, token, db)


@app.get("/share-invite/{code}", response_class=HTMLResponse)
def share_invite(code: str, request: Request, db: Session = Depends(get_db)):
    """Vista previa del link de invitacion al amigo invisible (nginx lo sirve en /i/<codigo>)."""
    from .groups import CODE_RE
    from .models import Group, GroupMember

    base = base_url(request)
    group = db.scalar(select(Group).where(Group.invite_code == code)) if CODE_RE.match(code) else None
    if group is None:
        page = SHARE_TEMPLATE.format(
            title="Concedido", desc="Invitaci\u00f3n no v\u00e1lida.", url=html.escape(base + "/"),
            image_tags="", card="summary", spa="/", spa_js='"/"',
        )
        return HTMLResponse(page, status_code=404)
    count = db.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id)) or 0
    parts = [f"Organiza {group.owner.display_name.strip()}"]
    if group.budget_max is not None:
        parts.append(f"tope ${int(group.budget_max):,}".replace(",", "."))
    if group.event_date:
        parts.append(group.event_date.strftime("%d/%m"))
    parts.append("1 persona anotada" if count == 1 else f"{count} personas anotadas")
    title = f"Amigo invisible: {group.name}"
    desc = " \u00b7 ".join(parts) + ". Sumate y arm\u00e1 tu lista de deseos."
    spa = f"/#/i/{group.invite_code}"
    page = SHARE_TEMPLATE.format(
        title=html.escape(title), desc=html.escape(desc), url=html.escape(f"{base}/i/{group.invite_code}"),
        image_tags="", card="summary", spa=html.escape(spa), spa_js=f'"{spa}"',
    )
    return HTMLResponse(page, headers={"Cache-Control": "no-cache"})
