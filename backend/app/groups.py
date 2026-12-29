"""Amigo invisible: grupos, invitaciones y sorteo.

Regla de privacidad: cada miembro ve solo a quien le toco a el. Ningun endpoint
devuelve el resultado de otros, tampoco al organizador.
"""
import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import notifications, schemas
from .auth import current_user
from .db import get_db
from .models import Assignment, Group, GroupMember, User

router = APIRouter()

MIN_MEMBERS = 3
MAX_MEMBERS = 100
MAX_GROUPS_PER_OWNER = 50
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{16}$")


# ---------- helpers ----------

def _new_code() -> str:
    return secrets.token_urlsafe(12)  # 16 caracteres


def _member_ids(db: Session, group_id: int) -> list[int]:
    return list(db.scalars(
        select(GroupMember.user_id).where(GroupMember.group_id == group_id)
        .order_by(GroupMember.joined_at, GroupMember.user_id)
    ).all())


def _is_member(db: Session, group_id: int, user_id: int) -> bool:
    return db.get(GroupMember, (group_id, user_id)) is not None


def _get_member_group(db: Session, group_id: int, user: User, lock: bool = False) -> Group:
    stmt = select(Group).where(Group.id == group_id)
    if lock:
        stmt = stmt.with_for_update()
    group = db.scalar(stmt)
    if group is None or not _is_member(db, group_id, user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grupo no encontrado")
    return group


def _require_owner(group: Group, user: User) -> None:
    if group.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo el organizador puede hacer esto")


def _my_receiver(db: Session, group: Group, user: User) -> User | None:
    if group.status != "drawn":
        return None
    a = db.scalar(select(Assignment).where(Assignment.group_id == group.id, Assignment.giver_id == user.id))
    return db.get(User, a.receiver_id) if a else None


def _summary(db: Session, group: Group, user: User) -> dict:
    count = db.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id))
    receiver = _my_receiver(db, group, user)
    return dict(
        id=group.id, name=group.name, budget_max=group.budget_max, event_date=group.event_date,
        status=group.status, member_count=count or 0, is_owner=group.owner_id == user.id,
        my_receiver=schemas.UserOut.model_validate(receiver) if receiver else None,
    )


def _detail(db: Session, group: Group, user: User) -> schemas.GroupDetailOut:
    ids = _member_ids(db, group.id)
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids))).all()} if ids else {}
    return schemas.GroupDetailOut(
        **_summary(db, group, user),
        owner=schemas.UserOut.model_validate(group.owner),
        members=[schemas.UserOut.model_validate(users[i]) for i in ids if i in users],
        invite_code=group.invite_code,
        created_at=group.created_at,
        drawn_at=group.drawn_at,
    )


def _group_by_code(db: Session, code: str, lock: bool = False) -> Group:
    group = None
    if CODE_RE.match(code):
        stmt = select(Group).where(Group.invite_code == code)
        if lock:
            stmt = stmt.with_for_update()
        group = db.scalar(stmt)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitacion no valida")
    return group


# ---------- grupos ----------

@router.get("/groups", response_model=list[schemas.GroupSummaryOut])
def my_groups(user: User = Depends(current_user), db: Session = Depends(get_db)):
    groups = db.scalars(
        select(Group).join(GroupMember, GroupMember.group_id == Group.id)
        .where(GroupMember.user_id == user.id)
        .order_by(Group.created_at.desc(), Group.id.desc())
    ).all()
    return [schemas.GroupSummaryOut(**_summary(db, g, user)) for g in groups]


@router.post("/groups", response_model=schemas.GroupDetailOut, status_code=201)
def create_group(data: schemas.GroupIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned = db.scalar(select(func.count()).select_from(Group).where(Group.owner_id == user.id))
    if (owned or 0) >= MAX_GROUPS_PER_OWNER:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Llegaste al maximo de grupos")
    group = Group(
        name=data.name.strip(), owner_id=user.id, budget_max=data.budget_max,
        event_date=data.event_date, invite_code=_new_code(), status="open",
    )
    db.add(group)
    db.flush()
    db.add(GroupMember(group_id=group.id, user_id=user.id))
    db.commit()
    db.refresh(group)
    return _detail(db, group, user)


@router.get("/groups/{group_id}", response_model=schemas.GroupDetailOut)
def get_group(group_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _detail(db, _get_member_group(db, group_id, user), user)


@router.patch("/groups/{group_id}", response_model=schemas.GroupDetailOut)
def update_group(
    group_id: int, data: schemas.GroupUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    group = _get_member_group(db, group_id, user)
    _require_owner(group, user)
    for key, value in data.model_dump(exclude_unset=True).items():
        if key == "name":
            if value is None:
                continue
            value = value.strip()
        setattr(group, key, value)
    db.commit()
    db.refresh(group)
    return _detail(db, group, user)


@router.delete("/groups/{group_id}", status_code=204)
def delete_group(group_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    group = _get_member_group(db, group_id, user)
    _require_owner(group, user)
    db.execute(delete(Assignment).where(Assignment.group_id == group.id))
    db.execute(delete(GroupMember).where(GroupMember.group_id == group.id))
    db.delete(group)
    db.commit()
    return Response(status_code=204)


@router.delete("/groups/{group_id}/members/{member_id}", status_code=204)
def remove_member(group_id: int, member_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Salir del grupo (member_id = uno mismo) o, si sos organizador, sacar a alguien."""
    group = _get_member_group(db, group_id, user, lock=True)
    if member_id != user.id:
        _require_owner(group, user)
    if member_id == group.owner_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El organizador no puede salir; puede borrar el grupo")
    if group.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya se sorteo: primero hay que rehacer el sorteo")
    m = db.get(GroupMember, (group.id, member_id))
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No es miembro del grupo")
    db.delete(m)
    db.commit()
    return Response(status_code=204)


@router.post("/groups/{group_id}/draw", response_model=schemas.GroupDetailOut)
def draw(group_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    group = _get_member_group(db, group_id, user, lock=True)
    _require_owner(group, user)
    if group.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "El grupo ya se sorteo")
    ids = _member_ids(db, group.id)
    if len(ids) < MIN_MEMBERS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Hacen falta al menos {MIN_MEMBERS} personas para sortear")

    # Un solo ciclo al azar: nadie se saca a si mismo y no hay parejas cruzadas (A<->B)
    secrets.SystemRandom().shuffle(ids)
    n = len(ids)
    for i in range(n):
        db.add(Assignment(group_id=group.id, giver_id=ids[i], receiver_id=ids[(i + 1) % n]))
    group.status = "drawn"
    group.drawn_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(group)
    notifications.notify_draw(db, group)
    return _detail(db, group, user)


@router.post("/groups/{group_id}/reset", response_model=schemas.GroupDetailOut)
def reset_draw(group_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Deshace el sorteo: el grupo vuelve a aceptar gente y se puede sortear de nuevo."""
    group = _get_member_group(db, group_id, user, lock=True)
    _require_owner(group, user)
    db.execute(delete(Assignment).where(Assignment.group_id == group.id))
    group.status = "open"
    group.drawn_at = None
    db.commit()
    db.refresh(group)
    return _detail(db, group, user)


@router.post("/groups/{group_id}/new-invite", response_model=schemas.GroupDetailOut)
def new_invite(group_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Genera otro link de invitacion (el anterior deja de funcionar)."""
    group = _get_member_group(db, group_id, user)
    _require_owner(group, user)
    group.invite_code = _new_code()
    db.commit()
    db.refresh(group)
    return _detail(db, group, user)


# ---------- invitaciones ----------

@router.get("/invites/{code}", response_model=schemas.InviteOut)
def invite_info(code: str, db: Session = Depends(get_db)):
    group = _group_by_code(db, code)
    count = db.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id))
    return schemas.InviteOut(
        name=group.name, owner=schemas.UserOut.model_validate(group.owner), member_count=count or 0,
        budget_max=group.budget_max, event_date=group.event_date, status=group.status,
    )


@router.post("/invites/{code}/join", response_model=schemas.GroupDetailOut)
def join(code: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    group = _group_by_code(db, code, lock=True)
    if _is_member(db, group.id, user.id):
        return _detail(db, group, user)
    if group.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "Este grupo ya se sorteo; pedile al organizador que lo rehaga")
    count = db.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id))
    if (count or 0) >= MAX_MEMBERS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El grupo esta lleno")
    db.add(GroupMember(group_id=group.id, user_id=user.id))
    db.commit()
    return _detail(db, group, user)
