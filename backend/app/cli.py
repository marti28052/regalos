"""Comandos de administracion (se corren en el servidor).

    docker compose exec backend python -m app.cli make-admin <usuario>
    docker compose exec backend python -m app.cli remove-admin <usuario>
    docker compose exec backend python -m app.cli reset-2fa <usuario>
    docker compose exec backend python -m app.cli list-admins
"""
import sys

from sqlalchemy import select

from .db import SessionLocal
from .main import ensure_columns
from .models import User


def main(argv: list[str]) -> int:
    if len(argv) < 1 or argv[0] not in ("make-admin", "remove-admin", "reset-2fa", "list-admins"):
        print(__doc__)
        return 2
    ensure_columns()
    cmd = argv[0]
    with SessionLocal() as db:
        if cmd == "list-admins":
            for u in db.scalars(select(User).where(User.is_admin.is_(True)).order_by(User.username)):
                print(f"{u.username}  2FA={'si' if u.totp_enabled else 'no'}")
            return 0
        if len(argv) != 2:
            print(__doc__)
            return 2
        u = db.scalar(select(User).where(User.username == argv[1].strip().lstrip("@").lower()))
        if u is None:
            print(f"No existe el usuario {argv[1]}")
            return 1
        if cmd == "make-admin":
            u.is_admin = True
            msg = f"{u.username} ahora es admin. Entra a /admin desde la red permitida y configura el 2FA."
        elif cmd == "remove-admin":
            u.is_admin = False
            u.totp_enabled = False
            u.totp_secret = None
            msg = f"{u.username} ya no es admin."
        else:
            u.totp_enabled = False
            u.totp_secret = None
            u.totp_last_step = None
            msg = f"2FA de {u.username} reiniciado: la proxima vez que entre a /admin vuelve a escanear el QR."
        db.commit()
        print(msg)
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
