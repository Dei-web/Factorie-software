import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[3]

GENERATED_PROJECTS_DIR = PROJECT_ROOT / "generated_projects"
GENERATED_PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(PROJECT_ROOT / ".env")

# Nombre propio (no DATABASE_URL) para no usar por error la base de otro proyecto.
# El valor por defecto es el servicio `db` de docker-compose.yml.
DATABASE_URL = os.environ.get("HARNESS_DATABASE_URL") or (
    "postgresql://factorie:factorie@127.0.0.1:5437/factorie"
)
