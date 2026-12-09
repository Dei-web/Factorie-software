"""Lectura de los archivos de un proyecto desde el host.

El proyecto lo escribe un agente: no se siguen enlaces simbólicos, que podrían apuntar a archivos
privados del host y acabar en el informe que lee el modelo.
"""

import hashlib
import os
from pathlib import Path

SKIP_DIRS = {"node_modules", "__pycache__", "venv", "env", "dist", "build", "target", "coverage", "htmlcov"}
_DOCS = {".md", ".rst", ".pdf", ".png", ".jpg", ".log"}
MAX_FILE = 1_000_000


def walk(root: Path) -> list[Path]:
    found = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(
            d for d in dirs
            if d not in SKIP_DIRS and not d.startswith(".") and not d.endswith(".egg-info")
            and not os.path.islink(os.path.join(folder, d))
        )
        found += [path for name in sorted(files) if not (path := Path(folder, name)).is_symlink()]
    return found


def read(path: Path) -> str:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def fingerprint(root: Path) -> str:
    """Cambia cuando cambia el código o la configuración; la documentación no cuenta."""
    digest = hashlib.sha256()
    for path in walk(root):
        if path.suffix.lower() in _DOCS or path.name == "uv.lock":
            continue
        try:
            content = path.read_bytes() if path.stat().st_size <= MAX_FILE else str(path.stat().st_mtime_ns).encode()
        except OSError:
            continue
        digest.update(f"{path.relative_to(root)}\0".encode())
        digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest()


