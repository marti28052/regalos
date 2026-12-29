import os
import tempfile

# Se define antes de importar la app (los modulos leen el entorno al importarse)
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_regalos.db")
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("REGISTER_MAX_PER_IP", "100000")
os.environ.setdefault("LOGIN_MAX_FAILS_IP", "100000")
os.environ.setdefault("MAIL_BACKEND", "memory")
os.environ.setdefault("DISABLE_SCHEDULER", "1")
os.environ.setdefault("UPLOAD_DIR", tempfile.mkdtemp(prefix="regalos-uploads-"))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from app import mailer, ratelimit
    ratelimit.reset_all()
    mailer.OUTBOX.clear()
    yield
    ratelimit.reset_all()
    mailer.OUTBOX.clear()
