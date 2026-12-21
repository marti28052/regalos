import os
import tempfile

# Se define antes de importar la app (los modulos leen el entorno al importarse)
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_regalos.db")
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("UPLOAD_DIR", tempfile.mkdtemp(prefix="regalos-uploads-"))
