"""Mails de la app: recuperar clave, resultado del sorteo y reservas por vencer."""
import hashlib
import logging
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import mailer
from .db import SessionLocal
from .models import Assignment, EmailVerification, Group, PasswordReset, Reservation, User, Wish

log = logging.getLogger("notifications")

PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
RESET_TTL = timedelta(hours=1)
VERIFY_TTL = timedelta(hours=48)
REMINDER_BEFORE = timedelta(hours=int(os.getenv("REMINDER_HOURS_BEFORE", "24") or 24))
REMINDER_INTERVAL = int(os.getenv("REMINDER_INTERVAL_SECONDS", "900") or 900)
# Mails de administradores (separados por coma) que reciben un aviso por cada registro
ADMIN_EMAILS = [e.strip() for e in os.getenv("ADMIN_EMAILS", "").split(",") if "@" in e]


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def app_url(path: str, base: str | None = None) -> str:
    return (base or PUBLIC_BASE_URL or "http://localhost").rstrip("/") + path


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def money(v) -> str:
    return "$ " + f"{int(round(float(v))):,}".replace(",", ".")


# ---------- recuperar clave ----------

def create_reset_token(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(PasswordReset(user_id=user.id, token_hash=_hash(token), expires_at=now_utc() + RESET_TTL))
    db.commit()
    return token


def send_reset_email(user: User, token: str, base: str | None = None) -> None:
    url = app_url(f"/#/reset/{token}", base)
    msg = mailer.build(
        to=user.email,
        subject="Recuper\u00e1 tu contrase\u00f1a de Concedido",
        title="Recuper\u00e1 tu contrase\u00f1a",
        paragraphs_text=[
            f"Hola {user.display_name.strip()}:",
            f"Pediste cambiar la contrase\u00f1a de tu cuenta @{user.username}. "
            "Toc\u00e1 el bot\u00f3n para elegir una nueva. El link vence en 1 hora y sirve una sola vez.",
            "Si no fuiste vos, ignor\u00e1 este mail: tu contrase\u00f1a no cambia.",
        ],
        button=("Elegir nueva contrase\u00f1a", url),
    )
    mailer.send_async(msg)


def consume_reset_token(db: Session, token: str) -> User | None:
    """Devuelve el usuario si el token es valido; lo marca usado e invalida los demas."""
    reset = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == _hash(token)).with_for_update())
    if reset is None or reset.used_at is not None or as_utc(reset.expires_at) <= now_utc():
        return None
    user = db.get(User, reset.user_id)
    if user is None:
        return None
    db.execute(
        update(PasswordReset)
        .where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
        .values(used_at=now_utc())
    )
    return user


# ---------- confirmar mail ----------

def create_verification_token(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(EmailVerification(user_id=user.id, token_hash=_hash(token), expires_at=now_utc() + VERIFY_TTL))
    db.commit()
    return token


def send_verification_email(user: User, token: str, base: str | None = None) -> None:
    url = app_url(f"/#/verify/{token}", base)
    msg = mailer.build(
        to=user.email,
        subject="Confirm\u00e1 tu mail en Concedido",
        title="Confirm\u00e1 tu mail",
        paragraphs_text=[
            f"Hola {user.display_name.strip()}, \u00a1bienvenido/a a Concedido!",
            f"Para terminar de crear tu cuenta @{user.username}, confirm\u00e1 que este mail es tuyo. "
            "As\u00ed te pueden llegar los avisos del amigo invisible y de tus reservas.",
            "El link vence en 48 horas.",
            "Si no creaste esta cuenta, ignor\u00e1 este mail.",
        ],
        button=("Confirmar mi mail", url),
    )
    mailer.send_async(msg)


def send_wish_removed_notice(reserver: User, owner: User, title: str, already_bought: bool,
                             base: str | None = None) -> None:
    """El duenio saco de su lista algo que esta persona habia reservado (al duenio no se le dice)."""
    if not can_notify(reserver):
        return
    name = owner.display_name.strip()
    if already_bought:
        paragraphs = [
            f"{name} sac\u00f3 \u201c{title}\u201d de su lista de deseos.",
            "Vos ya lo hab\u00edas marcado como comprado, as\u00ed que tu reserva sigue en Mis reservas. "
            "Quiz\u00e1s ya lo consigui\u00f3 por otro lado: si todav\u00eda pod\u00e9s cambiarlo, es un buen momento.",
            f"{name} no sabe que lo reservaste.",
        ]
        subject = f"{name} sac\u00f3 de su lista algo que ya compraste"
    else:
        paragraphs = [
            f"{name} sac\u00f3 \u201c{title}\u201d de su lista de deseos, as\u00ed que liberamos tu reserva.",
            "Mejor no lo compres: fijate qu\u00e9 otra cosa le gustar\u00eda.",
            f"{name} no sabe que lo hab\u00edas reservado.",
        ]
        subject = f"{name} ya no quiere \u201c{title}\u201d"
    msg = mailer.build(
        to=reserver.email, subject=subject, title="Cambio en una lista",
        paragraphs_text=paragraphs,
        button=(f"Ver la lista de {name}", app_url(f"/#/u/{owner.username}", base)),
    )
    mailer.send_async(msg)


def send_email_taken_notice(user: User, base: str | None = None) -> None:
    """Alguien intento crear una cuenta nueva con el mail de una cuenta existente."""
    msg = mailer.build(
        to=user.email,
        subject="Intentaron crear una cuenta con tu mail",
        title="¿Quisiste crear otra cuenta?",
        paragraphs_text=[
            f"Hola {user.display_name.strip()}, alguien intentó crear una cuenta nueva en Concedido "
            f"con este mail, pero ya tenés una: @{user.username}.",
            "Si fuiste vos, entrá con ese usuario. Si no recordás la contraseña, podés crear una nueva.",
            "Si no fuiste vos, no hace falta que hagas nada: tu cuenta sigue igual.",
        ],
        button=("Entrar a Concedido", app_url("/#/login", base)),
    )
    mailer.send_async(msg)


def consume_verification_token(db: Session, token: str) -> User | None:
    v = db.scalar(select(EmailVerification).where(EmailVerification.token_hash == _hash(token)).with_for_update())
    if v is None or v.used_at is not None or as_utc(v.expires_at) <= now_utc():
        return None
    user = db.get(User, v.user_id)
    if user is None:
        return None
    db.execute(
        update(EmailVerification)
        .where(EmailVerification.user_id == user.id, EmailVerification.used_at.is_(None))
        .values(used_at=now_utc())
    )
    return user


def can_notify(user: User) -> bool:
    """Avisos automaticos solo a mails confirmados que no los apagaron."""
    return user.notify_email and user.email_verified_at is not None and user.suspended_at is None


# ---------- avisos a administradores ----------

def notify_admins_signup(user: User, total_users: int) -> int:
    if not ADMIN_EMAILS:
        return 0
    when = now_utc().astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M")
    privacy = {"public": "p\u00fablica", "registered": "solo usuarios registrados",
               "private": "privada"}.get(user.privacy, user.privacy)
    for admin in ADMIN_EMAILS:
        msg = mailer.build(
            to=admin,
            subject=f"Nuevo usuario en Concedido: {user.display_name.strip()} (@{user.username})",
            title="Se registr\u00f3 alguien nuevo",
            paragraphs_text=[
                f"Nombre: {user.display_name.strip()}",
                f"Usuario: @{user.username}",
                f"Mail: {user.email}",
                f"Lista: {privacy}",
                f"Fecha: {when} (hora de Argentina)",
                f"Ya son {total_users} usuario{'s' if total_users != 1 else ''} en total.",
            ],
            button=("Ver su lista", app_url(f"/#/u/{user.username}")),
            footer="Recib\u00eds este aviso porque tu mail est\u00e1 en ADMIN_EMAILS.",
        )
        mailer.send_async(msg)
    return len(ADMIN_EMAILS)


# ---------- amigo invisible ----------

def notify_draw(db: Session, group: Group) -> int:
    pairs = db.execute(
        select(Assignment.giver_id, Assignment.receiver_id).where(Assignment.group_id == group.id)
    ).all()
    ids = {i for pair in pairs for i in pair}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids))).all()} if ids else {}
    sent = 0
    for giver_id, receiver_id in pairs:
        giver, receiver = users.get(giver_id), users.get(receiver_id)
        if giver is None or receiver is None or not can_notify(giver):
            continue
        details = []
        if group.budget_max is not None:
            details.append(f"Tope: {money(group.budget_max)}.")
        if group.event_date:
            details.append(f"Fecha del intercambio: {group.event_date.strftime('%d/%m/%Y')}.")
        msg = mailer.build(
            to=giver.email,
            subject=f"Amigo invisible \"{group.name}\": ya se sorte\u00f3",
            title="\u00a1Ya se hizo el sorteo!",
            paragraphs_text=[
                f"Hola {giver.display_name.strip()}:",
                f"En el amigo invisible \"{group.name}\" te toc\u00f3 regalarle a {receiver.display_name.strip()} (@{receiver.username}).",
                " ".join(details) if details else "Mir\u00e1 su lista de deseos para elegir algo que le guste.",
                "Es secreto: nadie m\u00e1s sabe a qui\u00e9n le toc\u00f3 a cada uno.",
            ],
            button=("Ver su lista", app_url(f"/#/g/{group.id}")),
        )
        mailer.send_async(msg)
        sent += 1
    return sent


# ---------- reservas por vencer ----------

def send_expiring_reminders(db: Session) -> int:
    now = now_utc()
    rows = db.scalars(
        select(Reservation)
        .join(Wish, Wish.id == Reservation.wish_id)
        .where(
            Reservation.status == "active",
            Reservation.reminder_sent_at.is_(None),
            Wish.status == "active",
        )
    ).all()
    sent = 0
    for r in rows:
        exp = as_utc(r.expires_at)
        if not (now < exp <= now + REMINDER_BEFORE):
            continue
        reserver = db.get(User, r.reserver_id)
        wish = r.wish
        owner = db.get(User, wish.owner_id) if wish else None
        r.reminder_sent_at = now
        if reserver is None or owner is None or not can_notify(reserver):
            continue
        hours = max(1, int((exp - now).total_seconds() // 3600))
        msg = mailer.build(
            to=reserver.email,
            subject=f"Tu reserva de \"{wish.title}\" vence pronto",
            title="\u00bfYa lo compraste?",
            paragraphs_text=[
                f"Hola {reserver.display_name.strip()}:",
                f"Reservaste \"{wish.title}\" de la lista de {owner.display_name.strip()} y la reserva vence en unas {hours} horas.",
                "Si ya lo compraste, marcalo como comprado as\u00ed nadie m\u00e1s lo regala. "
                "Si no vas a poder, liberala para que otra persona pueda elegirlo.",
            ],
            button=("Ver mis reservas", app_url("/#/reservations")),
        )
        mailer.send_async(msg)
        sent += 1
    db.commit()
    return sent


def _reminder_loop(stop: threading.Event) -> None:
    while not stop.wait(REMINDER_INTERVAL):
        try:
            with SessionLocal() as db:
                n = send_expiring_reminders(db)
                if n:
                    log.info("avisos de reserva por vencer enviados: %s", n)
        except Exception:
            log.exception("fallo la tarea de avisos de reservas")


def start_scheduler() -> threading.Event:
    stop = threading.Event()
    if os.getenv("DISABLE_SCHEDULER") != "1":
        threading.Thread(target=_reminder_loop, args=(stop,), daemon=True, name="reminders").start()
    return stop
