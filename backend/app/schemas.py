from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from .images import image_url as build_image_url

USERNAME_RE = r"^[a-z0-9_.-]{3,30}$"
EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class RegisterIn(BaseModel):
    username: str = Field(pattern=USERNAME_RE)

    @field_validator("username", mode="before")
    @classmethod
    def _norm_username(cls, v):
        return v.strip().lstrip("@").lower() if isinstance(v, str) else v

    display_name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=EMAIL_RE, max_length=255)
    password: str = Field(min_length=8, max_length=64)
    # se pregunta al registrarse; se puede cambiar despues en Mi perfil
    list_public: bool = True
    # si viene, manda sobre list_public: public | registered | private
    privacy: Optional[Literal["public", "registered", "private"]] = None


class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    display_name: str
    avatar_filename: Optional[str] = Field(default=None, exclude=True)

    @computed_field
    @property
    def avatar_url(self) -> Optional[str]:
        return build_image_url(self.avatar_filename)


class MeOut(UserOut):
    email: str
    birthday: Optional[date] = None
    list_public: bool
    privacy: str
    notify_email: bool
    pending_requests: int = 0
    email_verified_at: Optional[datetime] = Field(default=None, exclude=True)

    @computed_field
    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None


class VerifyIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class MeUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    birthday: Optional[date] = None
    clear_birthday: bool = False
    list_public: Optional[bool] = None
    privacy: Optional[Literal["public", "registered", "private"]] = None
    notify_email: Optional[bool] = None


class ForgotIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=8, max_length=64)


class UserSearchOut(UserOut):
    following: bool
    follows_me: bool = False
    # cuantas de las personas que sigo tambien siguen a este usuario
    mutual: int = 0


class SizeOut(BaseModel):
    key: str
    value: str
    updated_at: datetime


class ProfileOut(UserOut):
    """Perfil de otro usuario. Si can_view es False no se muestran sus deseos."""
    private: bool
    can_view: bool
    follow_status: Optional[Literal["accepted", "pending"]] = None
    follows_me: bool = False
    # lista administrada para otra persona
    is_managed: bool = False
    managed_by: list[UserOut] = []
    i_manage: bool = False
    # listas que administra este usuario (las que quien mira puede ver)
    managed_lists: list[UserOut] = []
    birthday: Optional[date] = None
    sizes: Optional[list[SizeOut]] = None


class FollowIn(BaseModel):
    k: Optional[str] = Field(default=None, max_length=64)


class FollowOut(BaseModel):
    status: Literal["accepted", "pending"]


class ShareLinkOut(BaseModel):
    url: str
    secret: bool


class UsernameCheckOut(BaseModel):
    available: bool
    detail: str


class WishIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    url: Optional[str] = Field(default=None, max_length=500, pattern=r"^https?://")
    price_estimate: Optional[float] = Field(default=None, ge=0)
    priority: int = Field(default=2, ge=1, le=3)


class WishUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    url: Optional[str] = Field(default=None, max_length=500, pattern=r"^https?://")
    price_estimate: Optional[float] = Field(default=None, ge=0)
    priority: Optional[int] = Field(default=None, ge=1, le=3)


class WishImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str = Field(exclude=True)

    @computed_field
    @property
    def url(self) -> Optional[str]:
        return build_image_url(self.filename)


class WishOwnOut(BaseModel):
    """Vista del duenio: no muestra reservas para no arruinar la sorpresa."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: Optional[str]
    url: Optional[str]
    price_estimate: Optional[float]
    priority: int
    created_at: datetime
    archived_at: Optional[datetime] = None
    image_filename: Optional[str] = Field(default=None, exclude=True)
    images: list[WishImageOut] = []

    @computed_field
    @property
    def image_url(self) -> Optional[str]:
        return build_image_url(self.image_filename)


Availability = Literal["available", "reserved", "reserved_by_me", "gifted_by_me"]


class WishPublicOut(WishOwnOut):
    availability: Availability
    reserved_until: Optional[datetime] = None


class ReserveIn(BaseModel):
    days: Optional[int] = Field(default=None, ge=1, le=30)


class WishOrderIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


class MyReservationOut(BaseModel):
    reservation_id: int
    status: Literal["active", "gifted"]
    expires_at: datetime
    # el duenio lo saco de su lista despues de que lo compraste
    wish_removed: bool = False
    wish: WishOwnOut
    owner: UserOut


class PublicWishOut(WishOwnOut):
    reserved: bool


class PublicListOut(BaseModel):
    user: UserOut
    wishes: list[PublicWishOut]
    managed_by: list[UserOut] = []
    birthday: Optional[date] = None
    sizes: Optional[list[SizeOut]] = None


class LinkIn(BaseModel):
    url: str = Field(min_length=8, max_length=2000, pattern=r"^https?://")


class LinkPreviewOut(BaseModel):
    url: str
    title: Optional[str] = None
    description: Optional[str] = None
    image_url: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    site: Optional[str] = None


# ---------- amigo invisible ----------

class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    budget_max: Optional[float] = Field(default=None, ge=0)
    event_date: Optional[date] = None


class GroupUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    budget_max: Optional[float] = Field(default=None, ge=0)
    event_date: Optional[date] = None


class GroupSummaryOut(BaseModel):
    id: int
    name: str
    budget_max: Optional[float]
    event_date: Optional[date]
    status: Literal["open", "drawn"]
    member_count: int
    is_owner: bool
    my_receiver: Optional[UserOut] = None


class GroupDetailOut(GroupSummaryOut):
    owner: UserOut
    members: list[UserOut]
    invite_code: str
    created_at: datetime
    drawn_at: Optional[datetime]


class InviteOut(BaseModel):
    name: str
    owner: UserOut
    member_count: int
    budget_max: Optional[float]
    event_date: Optional[date]
    status: Literal["open", "drawn"]
