"""Panel de administracion.

Acceso: cuenta con is_admin (se marca con `python -m app.cli make-admin <usuario>`),
desde una IP privada o de ADMIN_ALLOW_IPS, y con un codigo TOTP (Google Authenticator).
Con eso se obtiene un token de admin corto (X-Admin-Token) para el resto de las llamadas.

El admin NO ve contenido de los usuarios (deseos, fotos, reservas): solo datos de la cuenta
y cantidades.
"""
import base64
import io
import ipaddress
import os
import time
from datetime import datetime, timedelta, timezone

import jwt
import pyotp
import qrcode
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import images, notifications, ratelimit
from .auth import JWT_ALG, JWT_SECRET, current_user
from .db import get_db
from .models import (AdminAction, Assignment, EmailVerification, Group, GroupMember, ListManager,
                     Reservation, User, Wish, WishImage)

router = APIRouter(prefix="/admin", tags=["admin"])

ADMIN_TOKEN_MINUTES = int(os.getenv("ADMIN_SESSION_MINUTES", "30"))
TOTP_ISSUER = os.getenv("ADMIN_TOTP_ISSUER", "Concedido")
PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7", "fe80::/10",
)]
NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


def _allowed_nets() -> list:
    nets = list(PRIVATE_NETS)
    for item in os.getenv("ADMIN_ALLOW_IPS", "").replace(",", " ").split():
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            pass
    return nets


def ip_allowed(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr in n for n in _allowed_nets())


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# ---------- dependencias ----------

def admin_user(request: Request, user: User = Depends(current_user)) -> User:
    """Cuenta admin y red permitida. Si no, 404 (el panel 'no existe')."""
    if not user.is_admin or not ip_allowed(ratelimit.client_ip(request)):
        raise NOT_FOUND
    return user


def admin_session(
    request: Request,
    user: User = Depends(admin_user),
    x_admin_token: str | None = Header(default=None),
) -> User:
    """Ademas: token de admin vigente (sale de /admin/session con el codigo 2FA)."""
    expired = HTTPException(status.HTTP_401_UNAUTHORIZED, "La sesi\u00f3n de admin venci\u00f3. Ingres\u00e1 el c\u00f3digo de nuevo.",
                            headers={"X-Admin-Session": "expired"})
    if not x_admin_token:
        raise expired
    try:
        payload = jwt.decode(x_admin_token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.PyJWTError:
        raise expired
    if payload.get("scope") != "admin" or payload.get("sub") != str(user.id) or not user.totp_enabled:
        raise expired
    return user


def admin_token(user: User) -> dict:
    exp = now_utc() + timedelta(minutes=ADMIN_TOKEN_MINUTES)
    token = jwt.encode({"sub": str(user.id), "scope": "admin", "exp": exp}, JWT_SECRET, algorithm=JWT_ALG)
    return {"token": token, "expires_at": exp.isoformat()}


def log(db: Session, request: Request, admin: User, action: str, target: User | None = None,
        detail: str | None = None) -> None:
    db.add(AdminAction(
        admin_id=admin.id, admin_username=admin.username, action=action,
        target_user_id=target.id if target else None, target_username=target.username if target else None,
        detail=(detail or None) and detail[:300], ip=ratelimit.client_ip(request)[:64],
    ))


# ---------- 2FA ----------

class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=8, pattern=r"^\s*\d{6}\s*$")


def check_totp(db: Session, user: User, code: str) -> None:
    """Valida el codigo (30 s de tolerancia) y no deja reusar el mismo."""
    ratelimit.check_admin_code(user.id)
    totp = pyotp.TOTP(user.totp_secret or "")
    code = code.strip()
    now_step = int(time.time()) // 30
    for step in (now_step, now_step - 1, now_step + 1):
        if user.totp_secret and totp.at(step * 30) == code:
            if user.totp_last_step is not None and step <= user.totp_last_step:
                break
            user.totp_last_step = step
            db.commit()
            ratelimit.reset_admin_code(user.id)
            return
    ratelimit.record_admin_code_failure(user.id)
    raise HTTPException(status.HTTP_400_BAD_REQUEST, "C\u00f3digo incorrecto o ya usado. Esper\u00e1 el siguiente.")


@router.get("/status")
def admin_status(user: User = Depends(admin_user)):
    return {"username": user.username, "totp_enabled": user.totp_enabled,
            "session_minutes": ADMIN_TOKEN_MINUTES}


@router.post("/2fa/setup")
def totp_setup(user: User = Depends(admin_user), db: Session = Depends(get_db)):
    """Primera vez: genera el secreto y el QR. Queda activo al confirmar un codigo."""
    if user.totp_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "El 2FA ya est\u00e1 configurado")
    user.totp_secret = pyotp.random_base32()
    db.commit()
    uri = pyotp.TOTP(user.totp_secret).provisioning_uri(name=user.username, issuer_name=TOTP_ISSUER)
    img = qrcode.make(uri, box_size=6, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return {"secret": user.totp_secret, "otpauth_uri": uri,
            "qr": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}


@router.post("/2fa/enable")
def totp_enable(data: CodeIn, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    if user.totp_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "El 2FA ya est\u00e1 configurado")
    if not user.totp_secret:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Primero gener\u00e1 el QR")
    check_totp(db, user, data.code)
    user.totp_enabled = True
    log(db, request, user, "2fa_enabled", user)
    db.commit()
    return admin_token(user)


@router.post("/session")
def admin_login(data: CodeIn, request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)):
    if not user.totp_enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Configur\u00e1 primero el 2FA")
    check_totp(db, user, data.code)
    log(db, request, user, "login")
    db.commit()
    return admin_token(user)


# ---------- estadisticas ----------

def _count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


@router.get("/stats")
def stats(admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    now = now_utc()
    since30 = now - timedelta(days=30)
    days = db.execute(
        select(func.date(User.created_at), func.count()).where(User.created_at >= since30)
        .group_by(func.date(User.created_at)).order_by(func.date(User.created_at))
    ).all()
    return {
        "users": {
            "total": _count(db, User),
            "last_7_days": _count(db, User, User.created_at >= now - timedelta(days=7)),
            "last_30_days": _count(db, User, User.created_at >= since30),
            "verified": _count(db, User, User.email_verified_at.is_not(None)),
            "suspended": _count(db, User, User.suspended_at.is_not(None)),
            "active_30_days": _count(db, User, User.last_login_at >= since30),
            "public": _count(db, User, User.account_private.is_(False), User.list_public.is_(True)),
            "registered": _count(db, User, User.account_private.is_(False), User.list_public.is_(False)),
            "private": _count(db, User, User.account_private.is_(True)),
            "managed_lists": _count(db, User, User.is_managed.is_(True)),
        },
        "signups_by_day": [{"day": str(d), "count": n} for d, n in days],
        "wishes": {
            "active": _count(db, Wish, Wish.status == "active"),
            "archived": _count(db, Wish, Wish.status == "archived"),
            "received": _count(db, Wish, Wish.status == "received"),
            "photos": _count(db, WishImage),
        },
        "reservations": {
            "active": _count(db, Reservation, Reservation.status == "active", Reservation.expires_at > now),
            "gifted": _count(db, Reservation, Reservation.status == "gifted"),
        },
        "groups": {
            "total": _count(db, Group),
            "drawn": _count(db, Group, Group.status == "drawn"),
        },
    }


# ---------- usuarios ----------

def _user_row(db: Session, u: User) -> dict:
    return {
        "id": u.id, "username": u.username, "display_name": u.display_name, "email": u.email,
        "created_at": u.created_at, "last_login_at": u.last_login_at,
        "email_verified": u.email_verified_at is not None, "privacy": u.privacy,
        "is_admin": u.is_admin, "suspended": u.suspended_at is not None,
        "suspended_at": u.suspended_at, "suspended_reason": u.suspended_reason,
        "wishes": _count(db, Wish, Wish.owner_id == u.id, Wish.status == "active"),
        "is_managed": u.is_managed,
    }


@router.get("/users")
def list_users(
    q: str = "", filter: str = "all", page: int = 1,
    admin: User = Depends(admin_session), db: Session = Depends(get_db),
):
    per_page = 25
    stmt = select(User)
    q = q.strip().lstrip("@").lower()[:100]
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(User.username.ilike(like), User.display_name.ilike(like), User.email.ilike(like)))
    if filter == "suspended":
        stmt = stmt.where(User.suspended_at.is_not(None))
    elif filter == "unverified":
        stmt = stmt.where(User.email_verified_at.is_(None))
    elif filter == "admins":
        stmt = stmt.where(User.is_admin.is_(True))
    elif filter == "managed":
        stmt = stmt.where(User.is_managed.is_(True))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = max(1, page)
    rows = db.scalars(stmt.order_by(User.created_at.desc(), User.id.desc())
                      .offset((page - 1) * per_page).limit(per_page)).all()
    return {"total": total, "page": page, "per_page": per_page, "users": [_user_row(db, u) for u in rows]}


def _target(db: Session, user_id: int, admin: User, allow_admins: bool = False) -> User:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    if not allow_admins and (u.is_admin or u.id == admin.id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "No se puede hacer esto con una cuenta admin desde el panel. Us\u00e1 el comando en el servidor.")
    return u


@router.get("/users/{user_id}")
def get_user(user_id: int, admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    u = _target(db, user_id, admin, allow_admins=True)
    row = _user_row(db, u)
    row.update({
        "archived_wishes": _count(db, Wish, Wish.owner_id == u.id, Wish.status == "archived"),
        "received_wishes": _count(db, Wish, Wish.owner_id == u.id, Wish.status == "received"),
        "reservations_made": _count(db, Reservation, Reservation.reserver_id == u.id,
                                    Reservation.status.in_(("active", "gifted"))),
        "groups": _count(db, GroupMember, GroupMember.user_id == u.id),
        "notify_email": u.notify_email,
        "actions": [
            {"at": a.created_at, "admin": a.admin_username, "action": a.action, "detail": a.detail}
            for a in db.scalars(select(AdminAction).where(AdminAction.target_user_id == u.id)
                                .order_by(AdminAction.created_at.desc()).limit(20)).all()
        ],
    })
    return row


class SuspendIn(BaseModel):
    reason: str = Field(default="", max_length=300)


@router.post("/users/{user_id}/suspend", status_code=204)
def suspend(user_id: int, data: SuspendIn, request: Request,
            admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    u = _target(db, user_id, admin)
    if u.suspended_at is None:
        u.suspended_at = now_utc()
        u.suspended_reason = data.reason.strip() or None
        log(db, request, admin, "suspend", u, data.reason.strip())
        db.commit()
    return Response(status_code=204)


@router.post("/users/{user_id}/reactivate", status_code=204)
def reactivate(user_id: int, request: Request, admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    u = _target(db, user_id, admin)
    if u.suspended_at is not None:
        u.suspended_at = None
        u.suspended_reason = None
        log(db, request, admin, "reactivate", u)
        db.commit()
    return Response(status_code=204)


@router.post("/users/{user_id}/password-reset", status_code=202)
def send_password_reset(user_id: int, request: Request,
                        admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    u = _target(db, user_id, admin, allow_admins=True)
    if u.is_managed:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Es una lista administrada: no tiene mail ni contrase\u00f1a")
    token = notifications.create_reset_token(db, u)
    notifications.send_reset_email(u, token, base=None if notifications.PUBLIC_BASE_URL else str(request.base_url).rstrip("/"))
    log(db, request, admin, "password_reset_sent", u)
    db.commit()
    return {"detail": f"Le mandamos a {u.email} un link para elegir una contrase\u00f1a nueva."}


@router.post("/users/{user_id}/verify-email", status_code=204)
def verify_email(user_id: int, request: Request, admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    u = _target(db, user_id, admin, allow_admins=True)
    if u.email_verified_at is None:
        u.email_verified_at = now_utc()
        db.execute(EmailVerification.__table__.delete().where(EmailVerification.user_id == u.id))
        log(db, request, admin, "verify_email", u)
        db.commit()
    return Response(status_code=204)


class DeleteIn(BaseModel):
    confirm_username: str


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: int, data: DeleteIn, request: Request,
                admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    """Borra la cuenta y todo lo suyo. Sus grupos de amigo invisible pasan a otro miembro."""
    u = _target(db, user_id, admin)
    if data.confirm_username.strip().lstrip("@").lower() != u.username:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El usuario escrito no coincide")
    # listas administradas que quedarian sin nadie: se borran tambien
    orphans = []
    for lst in db.scalars(select(User).join(ListManager, ListManager.list_user_id == User.id)
                          .where(ListManager.manager_id == u.id, ListManager.status == "accepted")).all():
        others = db.scalar(select(func.count()).select_from(ListManager).where(
            ListManager.list_user_id == lst.id, ListManager.manager_id != u.id, ListManager.status == "accepted"))
        if not others:
            orphans.append(lst)
    files = [f for (f,) in db.execute(
        select(WishImage.filename).join(Wish, Wish.id == WishImage.wish_id).where(Wish.owner_id == u.id)
    ).all()]
    files += [f for (f,) in db.execute(
        select(Wish.image_filename).where(Wish.owner_id == u.id, Wish.image_filename.is_not(None))
    ).all() if f not in files]
    if u.avatar_filename:
        files.append(u.avatar_filename)
    for lst in orphans:
        files += [f for (f,) in db.execute(select(WishImage.filename).join(Wish, Wish.id == WishImage.wish_id)
                                          .where(Wish.owner_id == lst.id)).all()]
        if lst.avatar_filename:
            files.append(lst.avatar_filename)
    moved = 0
    for g in db.scalars(select(Group).where(Group.owner_id == u.id)).all():
        heir = db.scalar(select(GroupMember.user_id).where(GroupMember.group_id == g.id, GroupMember.user_id != u.id)
                         .order_by(GroupMember.joined_at))
        if heir is not None:
            g.owner_id = heir
            moved += 1
        else:
            db.delete(g)
    log(db, request, admin, "delete_user", u,
        f"{u.email}" + (f"; {moved} grupo(s) pasaron a otro miembro" if moved else ""))
    db.flush()
    for lst in orphans:
        db.delete(lst)
    db.delete(u)
    db.commit()
    for f in files:
        images.delete_image(f)
    return Response(status_code=204)


@router.get("/actions")
def actions(admin: User = Depends(admin_session), db: Session = Depends(get_db)):
    rows = db.scalars(select(AdminAction).order_by(AdminAction.created_at.desc(), AdminAction.id.desc()).limit(100)).all()
    return [{"at": a.created_at, "admin": a.admin_username, "action": a.action,
             "target": a.target_username, "detail": a.detail, "ip": a.ip} for a in rows]
