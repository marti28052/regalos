from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, false, func, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    avatar_filename: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # si es True, la lista se puede ver sin cuenta en /l/<usuario>
    list_public: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Cuenta privada: no aparece en la busqueda; la ven solo los seguidores aprobados
    # y quien tenga el link secreto (share_token). Si es privada, list_public no se usa.
    account_private: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    share_token: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)

    @property
    def privacy(self) -> str:
        if self.account_private:
            return "private"
        return "public" if self.list_public else "registered"
    # avisos por mail (sorteo, reserva por vencer); recuperar clave llega siempre
    notify_email: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # None = mail sin confirmar
    email_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # administracion: is_admin solo se cambia con el comando app.cli (nunca desde la web)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    suspended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_reason: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    # 2FA del panel de admin (TOTP); totp_enabled se activa al confirmar el primer codigo
    totp_secret: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    totp_last_step: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Lista administrada para otra persona (chico, abuela, mascota): sin mail ni clave,
    # nadie entra como ella; la manejan sus administradores (ListManager).
    is_managed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    birthday: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    # talles: "list" = los ve quien ve la lista; "members" = solo usuarios con cuenta que la ven
    sizes_visibility: Mapped[str] = mapped_column(String(10), default="members", server_default="members")


class ListManager(Base):
    """Quien administra una lista administrada. status: accepted | pending (invitacion)."""

    __tablename__ = "list_managers"

    list_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    status: Mapped[str] = mapped_column(String(10), default="accepted")
    invited_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserSize(Base):
    """Un talle o medida (remera, calzado...) de un usuario o lista administrada."""

    __tablename__ = "user_sizes"
    __table_args__ = (UniqueConstraint("user_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(20))
    value: Mapped[str] = mapped_column(String(300))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AdminAction(Base):
    """Registro de lo que hace un admin (sin FK al usuario afectado: puede haberse borrado)."""

    __tablename__ = "admin_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    admin_username: Mapped[str] = mapped_column(String(30))
    action: Mapped[str] = mapped_column(String(40))
    target_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    target_username: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    detail: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    ip: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class Follow(Base):
    __tablename__ = "follows"

    follower_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    followed_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    # "accepted" o "pending" (solicitud a una cuenta privada)
    status: Mapped[str] = mapped_column(String(10), default="accepted", server_default="accepted")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Wish(Base):
    __tablename__ = "wishes"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    price_estimate: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    # 1 = alta, 2 = media, 3 = baja
    priority: Mapped[int] = mapped_column(Integer, default=2)
    # nombre del archivo en UPLOAD_DIR (ej: abc123.webp), None si no tiene foto
    image_filename: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # active | received | archived ("ya no lo quiero": no se ve, se puede devolver)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    received_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # orden que eligio el duenio (menor = arriba)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    owner: Mapped[User] = relationship()
    # todas las fotos; la primera es la portada y su archivo esta tambien en image_filename
    images: Mapped[list["WishImage"]] = relationship(
        order_by="WishImage.position", cascade="all, delete-orphan", lazy="selectin",
    )


class WishImage(Base):
    __tablename__ = "wish_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    wish_id: Mapped[int] = mapped_column(ForeignKey("wishes.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Reservation(Base):
    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    wish_id: Mapped[int] = mapped_column(ForeignKey("wishes.id", ondelete="CASCADE"), index=True)
    reserver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # active   -> reservado, vence en expires_at
    # gifted   -> el que reservo ya lo compro/regalo, no vence
    # released -> liberado a mano
    # expired  -> vencio sin concretarse
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # cuando se mando el aviso de "tu reserva vence pronto" (para no repetirlo)
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    wish: Mapped[Wish] = relationship()


# ---------- amigo invisible ----------

class Group(Base):
    __tablename__ = "gift_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    budget_max: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    event_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    invite_code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    # open -> se puede sumar gente | drawn -> ya se sorteo
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    drawn_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    owner: Mapped[User] = relationship()


class GroupMember(Base):
    __tablename__ = "gift_group_members"

    group_id: Mapped[int] = mapped_column(ForeignKey("gift_groups.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Assignment(Base):
    """Resultado del sorteo: giver le regala a receiver."""

    __tablename__ = "gift_assignments"
    __table_args__ = (
        UniqueConstraint("group_id", "giver_id"),
        UniqueConstraint("group_id", "receiver_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("gift_groups.id", ondelete="CASCADE"), index=True)
    giver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    receiver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))


class PasswordReset(Base):
    """Token para recuperar la clave. Se guarda solo el hash: un robo de la base no sirve para entrar."""

    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class EmailVerification(Base):
    """Token para confirmar el mail. Se guarda solo el hash."""

    __tablename__ = "email_verifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
