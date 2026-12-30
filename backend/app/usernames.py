"""Nombres de usuario que no se pueden registrar (evita hacerse pasar por el sitio)."""
import re

RESERVED = {
    "admin", "administrador", "administrator", "root", "superuser", "sudo",
    "soporte", "support", "ayuda", "help", "contacto", "contact", "info",
    "concedido", "consedido", "regalos", "oficial", "official", "staff", "equipo", "team",
    "moderador", "moderator", "mod", "sistema", "system", "seguridad", "security",
    "legal", "privacidad", "privacy", "terminos", "terms",
    "api", "www", "mail", "correo", "email", "avisos", "noreply", "no-reply", "postmaster",
    "webmaster", "hostmaster", "abuse",
    "login", "logout", "registro", "register", "signup", "perfil", "profile", "settings",
    "me", "mine", "share", "static", "uploads", "verify", "reset", "null", "undefined",
}
RESERVED_PREFIXES = ("concedido", "consedido", "admin", "soporte", "support", "oficial", "official")


def _key(username: str) -> str:
    return re.sub(r"[._-]", "", username.lower())


def is_reserved(username: str) -> bool:
    u = username.lower()
    k = _key(u)
    return u in RESERVED or k in RESERVED or k.startswith(RESERVED_PREFIXES)
