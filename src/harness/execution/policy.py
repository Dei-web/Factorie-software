"""Permisos de los contenedores de proyecto. Los edita el usuario, nunca el agente: viven en
``data/factorie_config.json`` (sección ``sandbox``), que no se monta en ningún contenedor."""

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator


DEFAULT_DOMAINS = (
    # Python, Node y GitHub
    "pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "nodejs.org",
    "github.com", "codeload.github.com", "*.githubusercontent.com",
    # Fuentes y librerías que las páginas suelen cargar por CDN (si no, las capturas salen rotas)
    "fonts.googleapis.com", "fonts.gstatic.com", "cdn.jsdelivr.net", "cdnjs.cloudflare.com",
    "unpkg.com", "cdn.tailwindcss.com",
)

_DOMAIN = re.compile(r"(\*\.)?([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")


class RuntimePolicy(BaseModel):
    # "docker": todo se ejecuta en el contenedor del proyecto · "local": en tu máquina, SIN aislamiento.
    mode: Literal["docker", "local"] = "docker"
    # "controlled": solo HTTPS a `allowed_domains`, a través de un proxy · "open": Internet sin
    # filtro (también alcanza tu red local y los puertos del host abiertos en 0.0.0.0) · "none": sin red.
    network: Literal["controlled", "open", "none"] = "controlled"
    # Dominio exacto, o "*.ejemplo.com" para sus subdominios.
    allowed_domains: list[str] = Field(default_factory=lambda: list(DEFAULT_DOMAINS))
    memory: str = "4g"
    cpus: float = Field(default=2.0, gt=0)
    pids: int = Field(default=512, ge=64)
    # Variables del entorno del harness que el contenedor puede ver. Ninguna por defecto.
    env_passthrough: list[str] = Field(default_factory=list)

    @field_validator("memory")
    @classmethod
    def _valid_memory(cls, value: str) -> str:
        if not re.fullmatch(r"[1-9][0-9]*[mg]", value):
            raise ValueError("Usa un número y m o g, p. ej. 512m o 4g")
        return value

    @field_validator("allowed_domains")
    @classmethod
    def _valid_domains(cls, value: list[str]) -> list[str]:
        domains = sorted({domain.strip().lower() for domain in value})
        for domain in domains:
            if not _DOMAIN.fullmatch(domain):
                raise ValueError(f"Dominio inválido: {domain!r} (usa ejemplo.com o *.ejemplo.com)")
        return domains

    @field_validator("env_passthrough")
    @classmethod
    def _valid_names(cls, value: list[str]) -> list[str]:
        for name in value:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise ValueError(f"Nombre de variable inválido: {name!r}")
        return value
