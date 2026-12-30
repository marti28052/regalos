"""Limites de intentos para login y registro (en memoria).

Reglas de login (ventana deslizante):
  - misma IP + mismo usuario: LOGIN_MAX_FAILS_PAIR fallos en LOGIN_WINDOW -> bloqueo LOGIN_LOCK
  - misma IP, cualquier usuario: LOGIN_MAX_FAILS_IP fallos en LOGIN_WINDOW
  - mismo usuario, cualquier IP (ataque distribuido lento): LOGIN_MAX_FAILS_USER en 1 hora
Un login correcto borra los fallos de esa IP + usuario.

Registro: REGISTER_MAX_PER_IP altas por IP por hora.

Nota: el estado vive en memoria del proceso. Con un solo worker de uvicorn
(como hoy) alcanza; si se escala a varios workers o replicas, mover a Redis.
"""
import math
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request, status


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


LOGIN_WINDOW = _env_int("LOGIN_WINDOW_SECONDS", 15 * 60)
LOGIN_LOCK = _env_int("LOGIN_LOCK_SECONDS", 15 * 60)
LOGIN_MAX_FAILS_PAIR = _env_int("LOGIN_MAX_FAILS_PAIR", 5)
LOGIN_MAX_FAILS_IP = _env_int("LOGIN_MAX_FAILS_IP", 20)
LOGIN_MAX_FAILS_USER = _env_int("LOGIN_MAX_FAILS_USER", 50)
USER_WINDOW = 60 * 60
REGISTER_MAX_PER_IP = _env_int("REGISTER_MAX_PER_IP", 10)
REGISTER_WINDOW = 60 * 60
FORGOT_MAX_PER_IP = _env_int("FORGOT_MAX_PER_IP", 10)
FORGOT_MAX_PER_EMAIL = _env_int("FORGOT_MAX_PER_EMAIL", 3)
FORGOT_WINDOW = 60 * 60
RESEND_MAX_PER_USER = _env_int("RESEND_VERIFICATION_MAX", 3)
USERNAME_CHECK_MAX_PER_IP = _env_int("USERNAME_CHECK_MAX", 120)  # por 10 minutos
EMAIL_TAKEN_NOTICE_PER_EMAIL = 1  # por hora

MAX_KEYS = 100_000  # tope de memoria: si se supera se limpia lo vencido


class SlidingWindow:
    """Cuenta eventos por clave dentro de una ventana de tiempo."""

    def __init__(self, window: float) -> None:
        self.window = window
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float] | None:
        q = self._events.get(key)
        if q is None:
            return None
        while q and now - q[0] >= self.window:
            q.popleft()
        if not q:
            del self._events[key]
            return None
        return q

    def count(self, key: str, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._prune(key, now)
            return len(q) if q else 0

    def retry_after(self, key: str, limit: int, now: float | None = None) -> int:
        """Segundos hasta que la cantidad baje de limit (0 si ya esta por debajo)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._prune(key, now)
            if not q or len(q) < limit:
                return 0
            oldest_relevant = q[len(q) - limit]
            return max(1, math.ceil(self.window - (now - oldest_relevant)))

    def add(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if len(self._events) > MAX_KEYS:
                for k in list(self._events):
                    self._prune(k, now)
            self._events.setdefault(key, deque()).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


_pair_fails = SlidingWindow(LOGIN_WINDOW)
_ip_fails = SlidingWindow(LOGIN_WINDOW)
_user_fails = SlidingWindow(USER_WINDOW)
_registrations = SlidingWindow(REGISTER_WINDOW)
_forgot_ip = SlidingWindow(FORGOT_WINDOW)
_forgot_email = SlidingWindow(FORGOT_WINDOW)
_resend = SlidingWindow(60 * 60)
_username_check = SlidingWindow(10 * 60)
_email_taken = SlidingWindow(60 * 60)
_locks: dict[str, float] = {}  # par ip|usuario -> hasta cuando esta bloqueado
_locks_mutex = threading.Lock()


def client_ip(request: Request) -> str:
    # uvicorn --proxy-headers ya pone aca la IP real (el proxy de borde
    # pisa X-Forwarded-For con la IP de quien se conecta, no se puede falsear).
    return request.client.host if request.client else "unknown"


def _too_many(seconds: int) -> HTTPException:
    minutes = max(1, math.ceil(seconds / 60))
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        f"Demasiados intentos. Prob\u00e1 de nuevo en {minutes} minuto{'s' if minutes != 1 else ''}.",
        headers={"Retry-After": str(seconds)},
    )


def check_login_allowed(ip: str, username: str) -> None:
    """Se llama antes de verificar la clave. Lanza 429 si corresponde."""
    now = time.monotonic()
    pair = f"{ip}|{username}"
    with _locks_mutex:
        until = _locks.get(pair)
        if until is not None:
            if until > now:
                raise _too_many(math.ceil(until - now))
            del _locks[pair]
    wait = max(
        _ip_fails.retry_after(ip, LOGIN_MAX_FAILS_IP, now),
        _user_fails.retry_after(username, LOGIN_MAX_FAILS_USER, now),
    )
    if wait:
        raise _too_many(wait)


def record_login_failure(ip: str, username: str) -> None:
    now = time.monotonic()
    pair = f"{ip}|{username}"
    _pair_fails.add(pair, now)
    _ip_fails.add(ip, now)
    _user_fails.add(username, now)
    if _pair_fails.count(pair, now) >= LOGIN_MAX_FAILS_PAIR:
        with _locks_mutex:
            _locks[pair] = now + LOGIN_LOCK
        _pair_fails.reset(pair)


def record_login_success(ip: str, username: str) -> None:
    _pair_fails.reset(f"{ip}|{username}")


def check_and_record_registration(ip: str) -> None:
    now = time.monotonic()
    wait = _registrations.retry_after(ip, REGISTER_MAX_PER_IP, now)
    if wait:
        raise _too_many(wait)
    _registrations.add(ip, now)


def check_forgot(ip: str, email: str) -> bool:
    """429 si la IP pide demasiados mails. Devuelve False si ese mail ya recibio
    demasiados en la ultima hora (se responde igual, pero no se manda otro)."""
    now = time.monotonic()
    wait = _forgot_ip.retry_after(ip, FORGOT_MAX_PER_IP, now)
    if wait:
        raise _too_many(wait)
    _forgot_ip.add(ip, now)
    if _forgot_email.count(email, now) >= FORGOT_MAX_PER_EMAIL:
        return False
    _forgot_email.add(email, now)
    return True


def check_resend_verification(user_id: int) -> None:
    now = time.monotonic()
    key = str(user_id)
    wait = _resend.retry_after(key, RESEND_MAX_PER_USER, now)
    if wait:
        raise _too_many(wait)
    _resend.add(key, now)


def check_username_lookup(ip: str) -> None:
    now = time.monotonic()
    wait = _username_check.retry_after(ip, USERNAME_CHECK_MAX_PER_IP, now)
    if wait:
        raise _too_many(wait)
    _username_check.add(ip, now)


def allow_email_taken_notice(email: str) -> bool:
    """Como mucho un aviso por hora por mail (alguien intento registrarse con el)."""
    now = time.monotonic()
    if _email_taken.retry_after(email, EMAIL_TAKEN_NOTICE_PER_EMAIL, now):
        return False
    _email_taken.add(email, now)
    return True


ADMIN_CODE_MAX_FAILS = 5  # por 15 minutos
_admin_code = SlidingWindow(15 * 60)


def check_admin_code(user_id: int) -> None:
    wait = _admin_code.retry_after(user_id, ADMIN_CODE_MAX_FAILS, time.monotonic())
    if wait:
        raise _too_many(wait)


def record_admin_code_failure(user_id: int) -> None:
    _admin_code.add(user_id, time.monotonic())


def reset_admin_code(user_id: int) -> None:
    _admin_code.reset(user_id)


def reset_all() -> None:
    """Para tests."""
    for w in (_pair_fails, _ip_fails, _user_fails, _registrations, _forgot_ip, _forgot_email, _resend,
              _username_check, _email_taken, _admin_code):
        w.clear()
    with _locks_mutex:
        _locks.clear()
